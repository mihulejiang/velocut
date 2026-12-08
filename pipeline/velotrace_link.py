"""与 VeloTrace 互通：按活动读取骑行数据包，转成 GPX 交给现有遥测 / HUD 流程。

两个项目是独立仓库，只通过 HTTP 通信：
- VeloTrace 地址依次取 ``VELOTRACE_URL``、桌面版实例登记（``desktop_registry``），都没有时默认 ``http://localhost:8080``。
- 鉴权：配置了 ``VELOTRACE_API_KEY`` 就用 Key；没配时走 VeloTrace 的本地免登录（``/auth/local-sign-in``），
  令牌缓存到过期前，本地使用无需任何配置。凭据只在服务端使用，不下发浏览器。
- 数据契约见 VeloTrace 仓库 ``docs/integrate/ride-package.md``（``velotrace.ride-package`` 第 1 版）。
- 导入结果写入 ``episodes/<期次>/01_analysis/velotrace/``，不碰 ``00_raw``，同名文件不覆盖、递增 ``-v2``。
"""

from __future__ import annotations

import bisect
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from pipeline import desktop_registry
from pipeline.config import assert_not_raw_write, now_iso
from pipeline.episode_store import (
    append_production_log,
    get_episode_dir,
    get_episode_state,
    update_episode_state,
)

PACKAGE_FORMAT = "velotrace.ride-package"
SUPPORTED_FORMAT_VERSIONS = {1}
#: 非 GPS 点（心率、功率等）并入最近 GPS 点时允许的最大时间差（秒）。
MERGE_TOLERANCE_SEC = 1.0
REQUEST_TIMEOUT_SEC = 30.0
DEFAULT_VELOTRACE_URL = "http://localhost:8080"

#: 本地免登录拿到的访问令牌（按 base_url 隔离缓存，过期前复用，避免不同端口/实例混用令牌）。
_LOCAL_TOKEN: dict[str, Any] = {"base_url": None, "token": None, "expires_at": 0.0}
_LOCAL_TOKEN_LOCK = threading.Lock()

_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


class VeloTraceError(RuntimeError):
    """调用 VeloTrace 失败（未配置、鉴权失败、找不到活动或数据格式不支持）。"""


def get_config() -> dict[str, Any]:
    """读取互通配置；地址规范化为不带结尾斜杠的 http(s) 源。"""
    base = (os.environ.get("VELOTRACE_URL") or "").strip().rstrip("/")
    if not base:
        instance = desktop_registry.read_instance("velotrace")
        base = str(instance["url"]) if instance else DEFAULT_VELOTRACE_URL
    key = (os.environ.get("VELOTRACE_API_KEY") or "").strip()
    if base and not re.match(r"^https?://[^\s\"'<>]+$", base):
        base = ""
    return {"base_url": base or None, "api_key": key or None}


def status() -> dict[str, Any]:
    """给前端看的互通状态，不含 API Key。"""
    cfg = get_config()
    return {
        "base_url": cfg["base_url"],
        "link_configured": bool(cfg["base_url"]),
        "import_configured": bool(cfg["base_url"]),
        "auth": "api_key" if cfg["api_key"] else "local_sign_in",
    }


def parse_activity_ref(text: Any) -> str:
    """从活动 ID、VeloTrace 活动链接或带 ``velotrace_activity`` 参数的链接中取出活动 ID。"""
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("请填写 VeloTrace 活动 ID 或活动链接")
    if raw.startswith(("http://", "https://")):
        parsed = urllib.parse.urlparse(raw)
        query_id = urllib.parse.parse_qs(parsed.query).get("velotrace_activity", [""])[0]
        path_match = re.search(r"/activity/(" + _UUID_RE.pattern + r")(?:/|$)", parsed.path)
        candidate = query_id or (path_match.group(1) if path_match else "")
    else:
        candidate = raw
    if not _UUID_RE.fullmatch(candidate):
        raise ValueError(f"无法识别的 VeloTrace 活动：{raw}")
    return candidate.lower()


def _local_access_token(base_url: str, *, timeout: float, refresh: bool = False) -> str:
    """用 VeloTrace 本地免登录取访问令牌；按 base_url 隔离缓存到过期前 30 秒。"""
    with _LOCAL_TOKEN_LOCK:
        if (
            not refresh
            and _LOCAL_TOKEN.get("base_url") == base_url
            and _LOCAL_TOKEN.get("token")
            and time.time() < float(_LOCAL_TOKEN.get("expires_at") or 0.0)
        ):
            return str(_LOCAL_TOKEN["token"])
        req = urllib.request.Request(
            f"{base_url}/api/v1/auth/local-sign-in",
            data=b"",
            method="POST",
            headers={"Accept": "application/json", "User-Agent": "VeloCut"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise VeloTraceError(
                    "VeloTrace 没有开启本地免登录模式（LOCAL_AUTO_SIGN_IN_USERNAME），请改配 VELOTRACE_API_KEY"
                ) from exc
            raise VeloTraceError(f"VeloTrace 本地免登录失败：HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise VeloTraceError(f"无法连接 VeloTrace（{base_url}）：{exc.reason}") from exc
        token = body.get("access_token") if isinstance(body, dict) else None
        if not token:
            raise VeloTraceError("VeloTrace 本地免登录没有返回访问令牌")
        ttl = float(body.get("expires_in") or 300)
        _LOCAL_TOKEN.update(base_url=base_url, token=token, expires_at=time.time() + max(0.0, ttl - 30))
        return str(token)


def _get_json(url: str, headers: dict[str, str], timeout: float) -> Any:
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "VeloCut", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_ride_package(activity_id: str, *, timeout: float = REQUEST_TIMEOUT_SEC) -> dict[str, Any]:
    """读取一次骑行的数据包（有 Key 用 Key，否则本地免登录），并检查格式版本。"""
    cfg = get_config()
    if not cfg["base_url"]:
        raise VeloTraceError("VELOTRACE_URL 不是有效的 http(s) 地址，无法从 VeloTrace 导入")
    activity_id = parse_activity_ref(activity_id)
    url = f"{cfg['base_url']}/api/v1/activities/{activity_id}/ride-package"
    try:
        try:
            if cfg["api_key"]:
                payload = _get_json(url, {"X-API-Key": cfg["api_key"]}, timeout)
            else:
                token = _local_access_token(cfg["base_url"], timeout=timeout)
                try:
                    payload = _get_json(url, {"Authorization": f"Bearer {token}"}, timeout)
                except urllib.error.HTTPError as exc:
                    if exc.code != 401:
                        raise
                    token = _local_access_token(cfg["base_url"], timeout=timeout, refresh=True)
                    payload = _get_json(url, {"Authorization": f"Bearer {token}"}, timeout)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise VeloTraceError(
                    "VeloTrace 拒绝了 API Key（需要该活动所有者的 Key，且包含 activities:read）"
                    if cfg["api_key"]
                    else "VeloTrace 拒绝了本地免登录令牌"
                ) from exc
            if exc.code == 404:
                raise VeloTraceError(f"VeloTrace 中找不到该活动，或它不属于当前账号：{activity_id}") from exc
            if exc.code == 429:
                raise VeloTraceError("VeloTrace 请求过于频繁，请稍后再试") from exc
            raise VeloTraceError(f"VeloTrace 返回 HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise VeloTraceError(f"无法连接 VeloTrace（{cfg['base_url']}）：{exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise VeloTraceError("VeloTrace 返回的不是 JSON") from exc
    validate_package(payload)
    return payload


def validate_package(payload: Any) -> None:
    """拒绝不认识的格式或版本，避免按错误口径叠加 HUD。"""
    if not isinstance(payload, dict) or payload.get("format") != PACKAGE_FORMAT:
        raise VeloTraceError("不是 VeloTrace 骑行数据包（format 不匹配）")
    if payload.get("format_version") not in SUPPORTED_FORMAT_VERSIONS:
        raise VeloTraceError(f"不支持的骑行数据包版本：{payload.get('format_version')}")
    if not isinstance(payload.get("activity"), dict) or not isinstance(payload.get("points"), list):
        raise VeloTraceError("骑行数据包缺少 activity 或 points")


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment.astimezone(timezone.utc)


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if math.isfinite(val) else None


def _is_local_url(url: str | None) -> bool:
    raw = str(url or "").strip()
    if not raw:
        return False
    try:
        parsed = urllib.parse.urlparse(raw)
        return parsed.scheme in ("http", "https") and (parsed.hostname or "").lower() in ("127.0.0.1", "localhost", "::1")
    except ValueError:
        return False


def resolve_live_web_url(link: dict[str, Any] | None) -> str | None:
    """动态构造 VeloTrace 活动链接：本地动态端口实例重启后始终使用当前实时 base_url，不依赖陈旧端口。"""
    if not isinstance(link, dict):
        return None
    activity_id = str(link.get("activity_id") or "").strip()
    saved = str(link.get("web_url") or "").strip() or None
    if saved and not _is_local_url(saved):
        return saved
    cfg = get_config()
    base = cfg.get("base_url")
    if base and activity_id:
        return f"{base}/activity/{activity_id}"
    return saved


def _extract_athlete(package: dict[str, Any]) -> dict[str, Any] | None:
    """从 VeloTrace ride-package 提取骑手生理画像（FTP / 最大心率 / 体重），字段缺失或非法时置 None。"""
    raw = package.get("athlete")
    if not isinstance(raw, dict):
        return None
    ftp_v = _num(raw.get("ftp"))
    max_hr_v = _num(raw.get("max_heart_rate"))
    weight_v = _num(raw.get("weight_kg"))
    ftp = int(round(ftp_v)) if ftp_v is not None and 50.0 <= ftp_v <= 1000.0 else None
    max_hr = int(round(max_hr_v)) if max_hr_v is not None and 100.0 <= max_hr_v <= 250.0 else None
    weight_kg = round(weight_v, 2) if weight_v is not None and 25.0 <= weight_v <= 250.0 else None
    if ftp is None and max_hr is None and weight_kg is None:
        return None
    return {
        "ftp": ftp,
        "max_heart_rate": max_hr,
        "weight_kg": weight_kg,
    }


_SENSOR_FIELDS = ("elevation_m", "speed_mps", "heart_rate_bpm", "power_w", "cadence_rpm")


def build_track(package: dict[str, Any]) -> list[dict[str, Any]]:
    """取出有位置的点；只有心率 / 功率等的点并入 ±1 秒内最近的 GPS 点（不插值、不覆盖已有值）。"""
    gps: list[dict[str, Any]] = []
    others: list[dict[str, Any]] = []
    for point in package.get("points", []):
        if not isinstance(point, dict):
            continue
        moment = _parse_time(point.get("time"))
        if moment is None:
            continue
        values = {field: _num(point.get(field)) for field in _SENSOR_FIELDS}
        lat, lon = _num(point.get("lat")), _num(point.get("lon"))
        if lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180:
            gps.append({"time": moment, "lat": lat, "lon": lon, **values})
        elif any(v is not None for v in values.values()):
            others.append({"time": moment, **values})
    gps.sort(key=lambda p: p["time"])
    if not gps:
        return []
    times = [p["time"].timestamp() for p in gps]
    for extra in others:
        t = extra["time"].timestamp()
        i = bisect.bisect_left(times, t)
        best = min(
            (j for j in (i - 1, i) if 0 <= j < len(gps)),
            key=lambda j: abs(times[j] - t),
        )
        if abs(times[best] - t) > MERGE_TOLERANCE_SEC:
            continue
        target = gps[best]
        for field in _SENSOR_FIELDS:
            if target[field] is None and extra[field] is not None:
                target[field] = extra[field]
    return gps


def _fmt(value: float, digits: int) -> str:
    return f"{value:.{digits}f}".rstrip("0").rstrip(".") if digits else str(int(round(value)))


def package_to_gpx(package: dict[str, Any]) -> str:
    """生成带 Garmin TrackPointExtension 的 GPX 1.1，字段与 ``telemetry._parse_gpx_builtin`` 对齐。"""
    validate_package(package)
    track = build_track(package)
    if not track:
        raise VeloTraceError("该活动没有 GPS 轨迹，无法生成 HUD 遥测文件")
    activity = package["activity"]
    name = escape(str(activity.get("name") or "VeloTrace ride"))
    raw_link = str(package.get("web_url") or "").strip()
    link_xml = f"<link href={quoteattr(raw_link)}/>" if raw_link else ""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="VeloCut (from VeloTrace ride package)"'
        ' xmlns="http://www.topografix.com/GPX/1/1"'
        ' xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v2">',
        f"  <metadata><name>{name}</name>{link_xml}</metadata>",
        f"  <trk><name>{name}</name><trkseg>",
    ]
    for p in track:
        parts = [f'    <trkpt lat="{p["lat"]:.7f}" lon="{p["lon"]:.7f}">']
        if p["elevation_m"] is not None:
            parts.append(f"<ele>{_fmt(p['elevation_m'], 2)}</ele>")
        parts.append(f"<time>{p['time'].strftime('%Y-%m-%dT%H:%M:%S')}{_frac(p['time'])}Z</time>")
        ext = []
        if p["heart_rate_bpm"] is not None:
            ext.append(f"<gpxtpx:hr>{_fmt(p['heart_rate_bpm'], 0)}</gpxtpx:hr>")
        if p["cadence_rpm"] is not None:
            ext.append(f"<gpxtpx:cad>{_fmt(p['cadence_rpm'], 0)}</gpxtpx:cad>")
        if p["speed_mps"] is not None:
            ext.append(f"<gpxtpx:speed>{_fmt(p['speed_mps'], 3)}</gpxtpx:speed>")
        if ext or p["power_w"] is not None:
            parts.append("<extensions>")
            if p["power_w"] is not None:
                parts.append(f"<power>{_fmt(p['power_w'], 0)}</power>")
            if ext:
                parts.append("<gpxtpx:TrackPointExtension>" + "".join(ext) + "</gpxtpx:TrackPointExtension>")
            parts.append("</extensions>")
        parts.append("</trkpt>")
        lines.append("".join(parts))
    lines += ["  </trkseg></trk>", "</gpx>", ""]
    return "\n".join(lines)


def _frac(moment: datetime) -> str:
    return f".{moment.microsecond // 1000:03d}" if moment.microsecond else ""


def summarize_package(package: dict[str, Any]) -> dict[str, Any]:
    """给前端预填期次用的活动摘要（不含轨迹点）。"""
    activity = package.get("activity") or {}
    points = [p for p in package.get("points", []) if isinstance(p, dict)]
    sensors = [
        label
        for field, label in (
            ("heart_rate_bpm", "hr"),
            ("power_w", "power"),
            ("cadence_rpm", "cadence"),
            ("speed_mps", "speed"),
            ("elevation_m", "elevation"),
        )
        if any(_num(p.get(field)) is not None for p in points)
    ]
    start = _parse_time(activity.get("start_time"))
    athlete = _extract_athlete(package)
    activity_id = str(activity.get("id") or "")
    raw_web_url = package.get("web_url")
    live_web_url = resolve_live_web_url({"activity_id": activity_id, "web_url": raw_web_url})
    return {
        "activity_id": activity_id,
        "name": activity.get("name") or "",
        "start_time": activity.get("start_time"),
        "timezone": activity.get("timezone"),
        "start_date": start.date().isoformat() if start else None,
        "distance_km": round(float(activity.get("distance_m") or 0) / 1000.0, 2),
        "elevation_gain_m": activity.get("elevation_gain_m"),
        "web_url": live_web_url,
        "athlete": athlete,
        "point_count": len(points),
        "gps_point_count": sum(1 for p in points if _num(p.get("lat")) is not None and _num(p.get("lon")) is not None),
        "sensors": sensors,
        "format_version": package.get("format_version"),
    }


def _next_free_stem(out_dir: Path, base: str, suffix: str, content: str) -> tuple[Path, bool]:
    """返回可写路径；内容相同则复用已有文件，否则按 ``-v2``、``-v3`` 递增，不覆盖。"""
    version = 1
    while True:
        stem = base if version == 1 else f"{base}-v{version}"
        path = out_dir / f"{stem}{suffix}"
        if not path.exists():
            return path, False
        if path.read_text(encoding="utf-8") == content:
            return path, True
        version += 1


def import_into_episode(episode_name: str, activity_ref: Any) -> dict[str, Any]:
    """把 VeloTrace 活动导入期次：保存数据包与 GPX，把 GPX 设为期次遥测文件并记录关联。"""
    activity_id = parse_activity_ref(activity_ref)
    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")
    package = fetch_ride_package(activity_id)
    gpx_text = package_to_gpx(package)
    package_text = json.dumps(package, ensure_ascii=False, indent=2) + "\n"

    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    out_dir = ep_dir / "01_analysis" / "velotrace"
    assert_not_raw_write(out_dir, raw_dirs=raw_dirs)
    out_dir.mkdir(parents=True, exist_ok=True)

    base = f"ride-{activity_id[:8]}"
    gpx_path, gpx_reused = _next_free_stem(out_dir, base, ".gpx", gpx_text)
    pkg_path = gpx_path.with_suffix(".json")
    pkg_same = pkg_path.is_file() and pkg_path.read_text(encoding="utf-8") == package_text
    for path, text, reused in ((gpx_path, gpx_text, gpx_reused), (pkg_path, package_text, pkg_same)):
        assert_not_raw_write(path, raw_dirs=raw_dirs)
        if not reused:
            tmp_p = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
            assert_not_raw_write(tmp_p, raw_dirs=raw_dirs)
            try:
                tmp_p.write_text(text, encoding="utf-8")
                os.replace(tmp_p, path)
            except Exception:
                tmp_p.unlink(missing_ok=True)
                raise

    summary = summarize_package(package)
    link: dict[str, Any] = {
        "activity_id": activity_id,
        "name": summary["name"],
        "start_time": summary["start_time"],
        "web_url": summary["web_url"],
        "format_version": summary["format_version"],
        "gpx_file": str(gpx_path),
        "package_file": str(pkg_path),
        "imported_at": now_iso(),
    }
    if summary.get("athlete"):
        link["athlete"] = summary["athlete"]
    prev_holder: dict[str, Any] = {}

    def _link(latest: dict[str, Any]) -> None:
        prev_holder["telemetry_file"] = latest.get("telemetry_file")
        latest["telemetry_file"] = str(gpx_path)
        latest["velotrace"] = link

    update_episode_state(episode_name, _link)
    prev_tel = prev_holder.get("telemetry_file")
    append_production_log(
        episode_name,
        "关联 VeloTrace 活动",
        "\n".join(
            [
                f"- **VeloTrace 活动**：{summary['name']}（`{activity_id}`）",
                f"- **VeloTrace 链接**：{summary['web_url'] or '无'}",
                f"- **里程 / 轨迹点**：{summary['distance_km']} km / {summary['gps_point_count']} 个 GPS 点",
                f"- **传感器**：{', '.join(summary['sensors']) or '无'}",
                f"- **遥测文件**：`{prev_tel or '无'}` -> `{gpx_path}`" + ("（内容未变，复用）" if gpx_reused else ""),
                "- **说明**：HUD 叠加前仍须按红线完成 ≥2 个视觉事件点校时。",
            ]
        ),
    )
    return {"velotrace": link, "summary": summary, "reused": gpx_reused}
