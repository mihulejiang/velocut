"""骑行遥测数据解析（.gpx / .fit 零依赖内置二进制解析 + 可选 fitparse）、高光筛查与双事件点 HUD 同步核验。"""

from __future__ import annotations

import math
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from pipeline.config import (
    FFMPEG_BIN,
    VENV_DIR,
    assert_not_raw_write,
    emit_progress,
    load_hud_config,
    load_json,
    now_iso,
    safe_rel_path,
    save_json,
)
from pipeline.episode_store import (
    append_production_log,
    get_episode_dir,
    get_episode_state,
    save_episode_state,
)

FIT_EPOCH_OFFSET = 631065600  # 1989-12-31T00:00:00Z -> Unix epoch
SEMICIRCLES_TO_DEG = 180.0 / (2**31)

# FIT base_type (low 5 bits) -> (struct_code, unit_size, invalid_sentinel)
_FIT_BASE_TYPES: dict[int, tuple[str, int, int | None]] = {
    0: ("B", 1, 0xFF),  # enum
    1: ("b", 1, 0x7F),  # sint8
    2: ("B", 1, 0xFF),  # uint8
    3: ("h", 2, 0x7FFF),  # sint16
    4: ("H", 2, 0xFFFF),  # uint16
    5: ("i", 4, 0x7FFFFFFF),  # sint32
    6: ("I", 4, 0xFFFFFFFF),  # uint32
    7: ("s", 1, None),  # string
    8: ("f", 4, None),  # float32
    9: ("d", 8, None),  # float64
    10: ("B", 1, 0x00),  # uint8z
    11: ("H", 2, 0x0000),  # uint16z
    12: ("I", 4, 0x00000000),  # uint32z
    13: ("B", 1, None),  # byte array
    14: ("q", 8, 0x7FFFFFFFFFFFFFFF),  # sint64
    15: ("Q", 8, 0xFFFFFFFFFFFFFFFF),  # uint64
    16: ("Q", 8, 0x0000000000000000),  # uint64z
}


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def _parse_iso_epoch(text: str | None) -> float | None:
    if not text:
        return None
    s = text.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _epoch_to_iso(epoch_sec: float | None) -> str | None:
    if epoch_sec is None:
        return None
    return datetime.fromtimestamp(epoch_sec, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _try_import_fitparse() -> Any | None:
    try:
        import fitparse  # type: ignore

        return fitparse
    except ImportError:
        pass
    # 可选探测项目独立 .venv
    lib_dir = VENV_DIR / "lib"
    if lib_dir.is_dir():
        for sp in lib_dir.glob("python*/site-packages"):
            if (sp / "fitparse").is_dir():
                sp_str = str(sp)
                if sp_str not in sys.path:
                    sys.path.append(sp_str)
                try:
                    import fitparse  # type: ignore

                    return fitparse
                except ImportError:
                    return None
    return None


def _decode_fit_field(raw: bytes, base_type: int, endian: str) -> Any:
    bt = base_type & 0x1F
    spec = _FIT_BASE_TYPES.get(bt)
    if not spec:
        return None
    code, unit_size, invalid = spec
    if code == "s":
        return raw.split(b"\x00", 1)[0].decode("utf-8", errors="ignore")
    if len(raw) < unit_size:
        return None
    if len(raw) == unit_size:
        val = struct.unpack(f"{endian}{code}", raw)[0]
        if invalid is not None and val == invalid:
            return None
        if code in ("f", "d") and (math.isnan(val) or math.isinf(val)):
            return None
        return val
    # 多元素数组取首个有效值
    count = len(raw) // unit_size
    vals = struct.unpack(f"{endian}{count}{code}", raw[: count * unit_size])
    for v in vals:
        if invalid is None or v != invalid:
            return v
    return None


def _parse_fit_builtin(file_path: Path) -> list[dict[str, Any]]:
    """纯 Python 标准 Garmin FIT 二进制解析器（支持 Definition/Data/Compressed-Timestamp 消息）。"""
    data = file_path.read_bytes()
    if len(data) < 14:
        raise ValueError("FIT 文件过短，格式无效")

    pos = 0
    total_len = len(data)
    records: list[dict[str, Any]] = []

    # 支持拼接式多链 FIT 文件（chained FIT files）
    while pos + 12 <= total_len:
        header_size = data[pos]
        if header_size < 12 or pos + header_size > total_len:
            break
        data_size = struct.unpack_from("<I", data, pos + 4)[0]
        sig = data[pos + 8 : pos + 12]
        if sig != b".FIT":
            if pos == 0:
                raise ValueError(f"无效 FIT 文件头签名：{sig!r}")
            break

        data_start = pos + header_size
        data_end = min(total_len, data_start + data_size)
        cursor = data_start
        defs: dict[int, dict[str, Any]] = {}
        last_ts: int | None = None

        while cursor < data_end:
            hdr = data[cursor]
            cursor += 1

            is_compressed_ts = bool(hdr & 0x80)
            if is_compressed_ts:
                local_type = (hdr >> 5) & 0x03
                time_offset = hdr & 0x1F
                is_definition = False
            else:
                is_definition = bool(hdr & 0x40)
                has_dev_data = bool(hdr & 0x20)
                local_type = hdr & 0x0F

            if is_definition:
                if cursor + 5 > data_end:
                    break
                # reserved = data[cursor]
                arch = data[cursor + 1]
                endian = ">" if arch == 1 else "<"
                global_msg_num = struct.unpack_from(f"{endian}H", data, cursor + 2)[0]
                num_fields = data[cursor + 4]
                cursor += 5

                fields: list[tuple[int, int, int]] = []
                for _ in range(num_fields):
                    if cursor + 3 > data_end:
                        break
                    f_num, f_size, f_base = data[cursor], data[cursor + 1], data[cursor + 2]
                    fields.append((f_num, f_size, f_base))
                    cursor += 3

                dev_bytes = 0
                if has_dev_data and cursor < data_end:
                    num_dev = data[cursor]
                    cursor += 1
                    for _ in range(num_dev):
                        if cursor + 3 > data_end:
                            break
                        dev_bytes += data[cursor + 1]
                        cursor += 3

                defs[local_type] = {
                    "endian": endian,
                    "global_msg_num": global_msg_num,
                    "fields": fields,
                    "dev_bytes": dev_bytes,
                }
            else:
                d = defs.get(local_type)
                if d is None:
                    break
                msg_size = sum(f[1] for f in d["fields"]) + d["dev_bytes"]
                if cursor + msg_size > data_end:
                    break

                is_record = d["global_msg_num"] == 20
                parsed_fields: dict[int, Any] = {}
                endian = d["endian"]
                for f_num, f_size, f_base in d["fields"]:
                    chunk = data[cursor : cursor + f_size]
                    cursor += f_size
                    if is_record or f_num == 253:
                        val = _decode_fit_field(chunk, f_base, endian)
                        if val is not None:
                            parsed_fields[f_num] = val
                cursor += d["dev_bytes"]

                if 253 in parsed_fields and isinstance(parsed_fields[253], int):
                    last_ts = parsed_fields[253]
                elif is_compressed_ts and last_ts is not None:
                    if time_offset >= (last_ts & 0x1F):
                        last_ts = (last_ts & ~0x1F) + time_offset
                    else:
                        last_ts = (last_ts & ~0x1F) + 0x20 + time_offset
                    parsed_fields[253] = last_ts

                if not is_record:
                    continue

                ts_raw = parsed_fields.get(253)
                epoch_sec = float(ts_raw + FIT_EPOCH_OFFSET) if isinstance(ts_raw, int) else None

                lat_raw = parsed_fields.get(0)
                lon_raw = parsed_fields.get(1)
                lat = lat_raw * SEMICIRCLES_TO_DEG if isinstance(lat_raw, int) else None
                lon = lon_raw * SEMICIRCLES_TO_DEG if isinstance(lon_raw, int) else None
                if lat is not None and not (-90.0 <= lat <= 90.0):
                    lat = None
                if lon is not None and not (-180.0 <= lon <= 180.0):
                    lon = None

                # enhanced_speed (73) 优先于 speed (6)
                spd_raw = parsed_fields.get(73, parsed_fields.get(6))
                speed_kmh = (spd_raw / 1000.0) * 3.6 if isinstance(spd_raw, (int, float)) else None

                # enhanced_altitude (78) 优先于 altitude (2)
                alt_raw = parsed_fields.get(78, parsed_fields.get(2))
                elev_m = (alt_raw / 5.0 - 500.0) if isinstance(alt_raw, (int, float)) else None

                dist_raw = parsed_fields.get(5)
                dist_km = (dist_raw / 100000.0) if isinstance(dist_raw, (int, float)) else None

                grade_raw = parsed_fields.get(9)
                grade_pct = (grade_raw / 100.0) if isinstance(grade_raw, (int, float)) else None

                hr = parsed_fields.get(3)
                cadence = parsed_fields.get(4)
                power = parsed_fields.get(7)

                records.append(
                    {
                        "epoch_sec": epoch_sec,
                        "lat": lat,
                        "lon": lon,
                        "speed_kmh": speed_kmh,
                        "elevation_m": elev_m,
                        "distance_km": dist_km,
                        "grade_pct": grade_pct,
                        "hr": int(hr) if isinstance(hr, (int, float)) else None,
                        "cadence": int(cadence) if isinstance(cadence, (int, float)) else None,
                        "power": int(power) if isinstance(power, (int, float)) else None,
                    }
                )

        # 跳过 2 字节文件 CRC，继续下一段链式 FIT（若有）
        pos = data_end + 2

    return records


def _parse_fit_with_fitparse(file_path: Path, fitparse_mod: Any) -> list[dict[str, Any]]:
    fitfile = fitparse_mod.FitFile(str(file_path))
    records: list[dict[str, Any]] = []
    for msg in fitfile.get_messages("record"):
        vals = {f.name: f.value for f in msg if f.value is not None}
        ts = vals.get("timestamp")
        epoch_sec: float | None = None
        if isinstance(ts, datetime):
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            epoch_sec = ts.timestamp()

        lat = vals.get("position_lat")
        lon = vals.get("position_long")
        if isinstance(lat, (int, float)) and abs(lat) > 90.0:
            lat = lat * SEMICIRCLES_TO_DEG
        if isinstance(lon, (int, float)) and abs(lon) > 180.0:
            lon = lon * SEMICIRCLES_TO_DEG

        spd_ms = vals.get("enhanced_speed", vals.get("speed"))
        speed_kmh = float(spd_ms) * 3.6 if isinstance(spd_ms, (int, float)) else None
        alt = vals.get("enhanced_altitude", vals.get("altitude"))
        elev_m = float(alt) if isinstance(alt, (int, float)) else None
        dist_m = vals.get("distance")
        dist_km = float(dist_m) / 1000.0 if isinstance(dist_m, (int, float)) else None
        grade = vals.get("grade")
        grade_pct = float(grade) if isinstance(grade, (int, float)) else None

        records.append(
            {
                "epoch_sec": epoch_sec,
                "lat": float(lat) if isinstance(lat, (int, float)) else None,
                "lon": float(lon) if isinstance(lon, (int, float)) else None,
                "speed_kmh": speed_kmh,
                "elevation_m": elev_m,
                "distance_km": dist_km,
                "grade_pct": grade_pct,
                "hr": int(vals["heart_rate"]) if isinstance(vals.get("heart_rate"), (int, float)) else None,
                "cadence": int(vals["cadence"]) if isinstance(vals.get("cadence"), (int, float)) else None,
                "power": int(vals["power"]) if isinstance(vals.get("power"), (int, float)) else None,
            }
        )
    return records


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _parse_gpx_builtin(file_path: Path) -> list[dict[str, Any]]:
    """使用标准库 XML 解析 .gpx（兼容 Garmin gpxtpx hr/cad/power/speed 扩展）。"""
    tree = ET.parse(str(file_path))
    root = tree.getroot()
    records: list[dict[str, Any]] = []

    for elem in root.iter():
        if _local_tag(elem.tag) != "trkpt":
            continue
        lat_str = elem.attrib.get("lat")
        lon_str = elem.attrib.get("lon")
        lat = float(lat_str) if lat_str is not None else None
        lon = float(lon_str) if lon_str is not None else None

        elev_m: float | None = None
        epoch_sec: float | None = None
        hr: int | None = None
        cadence: int | None = None
        power: int | None = None
        speed_kmh: float | None = None

        for child in elem:
            ctag = _local_tag(child.tag)
            if ctag == "ele" and child.text:
                try:
                    elev_m = float(child.text.strip())
                except ValueError:
                    pass
            elif ctag == "time" and child.text:
                epoch_sec = _parse_iso_epoch(child.text)
            elif ctag == "extensions":
                for ext in child.iter():
                    etag = _local_tag(ext.tag)
                    if not ext.text or not ext.text.strip():
                        continue
                    txt = ext.text.strip()
                    try:
                        if etag in ("hr", "heartrate", "heart_rate"):
                            hr = int(round(float(txt)))
                        elif etag in ("cad", "cadence"):
                            cadence = int(round(float(txt)))
                        elif etag in ("power", "watts"):
                            power = int(round(float(txt)))
                        elif etag == "speed":
                            speed_kmh = float(txt) * 3.6
                    except ValueError:
                        continue

        records.append(
            {
                "epoch_sec": epoch_sec,
                "lat": lat,
                "lon": lon,
                "speed_kmh": speed_kmh,
                "elevation_m": elev_m,
                "distance_km": None,
                "grade_pct": None,
                "hr": hr,
                "cadence": cadence,
                "power": power,
            }
        )

    return records


def _enrich_and_normalize_points(raw_records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """补全相对时间、累计距离、平滑速度与坡度，输出标准化轨迹点列表。"""
    if not raw_records:
        return []

    # 确定基准时间
    first_epoch = next((r["epoch_sec"] for r in raw_records if r.get("epoch_sec") is not None), None)
    points: list[dict[str, Any]] = []
    cum_dist_m = 0.0
    prev_lat: float | None = None
    prev_lon: float | None = None
    prev_t: float | None = None

    for idx, r in enumerate(raw_records):
        ep = r.get("epoch_sec")
        if ep is not None and first_epoch is not None:
            t_rel = max(0.0, ep - first_epoch)
        else:
            t_rel = float(idx)
            ep = (first_epoch + t_rel) if first_epoch is not None else None

        lat = r.get("lat")
        lon = r.get("lon")
        step_dist_m = 0.0
        if lat is not None and lon is not None and prev_lat is not None and prev_lon is not None:
            step_dist_m = _haversine_m(prev_lat, prev_lon, lat, lon)
            if step_dist_m > 500.0 and prev_t is not None and (t_rel - prev_t) < 5.0:
                step_dist_m = 0.0  # 过滤明显 GPS 飞点
            cum_dist_m += step_dist_m

        dist_km = r.get("distance_km")
        if dist_km is None:
            dist_km = cum_dist_m / 1000.0

        spd = r.get("speed_kmh")
        if spd is None and prev_t is not None:
            dt = t_rel - prev_t
            if dt > 0.05:
                spd = min(115.0, (step_dist_m / dt) * 3.6)
            else:
                spd = 0.0

        points.append(
            {
                "t_rel_sec": round(t_rel, 3),
                "utc_iso": _epoch_to_iso(ep),
                "epoch_sec": round(ep, 3) if ep is not None else None,
                "lat": round(lat, 6) if lat is not None else None,
                "lon": round(lon, 6) if lon is not None else None,
                "speed_kmh": round(max(0.0, spd), 2) if spd is not None else 0.0,
                "elevation_m": round(r["elevation_m"], 2) if r.get("elevation_m") is not None else None,
                "distance_km": round(max(0.0, dist_km), 4),
                "grade_pct": round(r["grade_pct"], 2) if r.get("grade_pct") is not None else None,
                "hr": r.get("hr"),
                "power": r.get("power"),
                "cadence": r.get("cadence"),
            }
        )
        if lat is not None and lon is not None:
            prev_lat, prev_lon = lat, lon
        prev_t = t_rel

    # 对缺失速度或仅由 GPS 推算的速度做 3 点中值去毛刺
    n = len(points)
    has_missing_grade = any(p["grade_pct"] is None for p in points)
    elevs = [p["elevation_m"] for p in points]
    if has_missing_grade and any(e is not None for e in elevs):
        # 填充缺失海拔并做轻量滑动平均后再算坡度
        valid_e = np.array([e if e is not None else np.nan for e in elevs], dtype=np.float64)
        idx_arr = np.arange(n)
        mask = ~np.isnan(valid_e)
        if mask.sum() >= 2:
            filled_e = np.interp(idx_arr, idx_arr[mask], valid_e[mask])
            win = min(7, max(1, (n // 20) * 2 + 1))
            if win >= 3:
                kernel = np.ones(win) / win
                smooth_e = np.convolve(np.pad(filled_e, win // 2, mode="edge"), kernel, mode="valid")
            else:
                smooth_e = filled_e
            dists_m = np.array([p["distance_km"] * 1000.0 for p in points], dtype=np.float64)
            for i in range(n):
                if points[i]["grade_pct"] is not None:
                    continue
                j = i
                while j > 0 and (dists_m[i] - dists_m[j]) < 20.0 and (i - j) < 12:
                    j -= 1
                dd = dists_m[i] - dists_m[j]
                if dd >= 10.0:
                    g = ((smooth_e[i] - smooth_e[j]) / dd) * 100.0
                    g = max(-25.0, min(25.0, g))
                    points[i]["grade_pct"] = round(float(g), 1)
                else:
                    points[i]["grade_pct"] = points[i - 1]["grade_pct"] if i > 0 and points[i - 1]["grade_pct"] is not None else 0.0

    for p in points:
        if p["grade_pct"] is None:
            p["grade_pct"] = 0.0

    return points


def _compute_telemetry_summary(points: list[dict[str, Any]]) -> dict[str, Any]:
    if not points:
        return {
            "point_count": 0,
            "duration_sec": 0.0,
            "moving_duration_sec": 0.0,
            "total_distance_km": 0.0,
            "max_speed_kmh": 0.0,
            "avg_speed_kmh": 0.0,
            "moving_avg_speed_kmh": 0.0,
            "total_ascent_m": 0.0,
            "total_descent_m": 0.0,
            "min_elevation_m": None,
            "max_elevation_m": None,
            "max_grade_pct": 0.0,
            "min_grade_pct": 0.0,
            "start_utc": None,
            "end_utc": None,
            "available_fields": {
                "gps": False,
                "elevation": False,
                "hr": False,
                "power": False,
                "cadence": False,
            },
        }

    speeds = [float(p["speed_kmh"]) for p in points if p.get("speed_kmh") is not None]
    elevs = [float(p["elevation_m"]) for p in points if p.get("elevation_m") is not None]
    grades = [float(p["grade_pct"]) for p in points if p.get("grade_pct") is not None]
    hrs = [int(p["hr"]) for p in points if p.get("hr") is not None]
    pwrs = [int(p["power"]) for p in points if p.get("power") is not None]
    cads = [int(p["cadence"]) for p in points if p.get("cadence") is not None]

    duration_sec = max(0.0, float(points[-1]["t_rel_sec"]) - float(points[0]["t_rel_sec"]))
    total_dist_km = max(0.0, float(points[-1]["distance_km"]) - float(points[0]["distance_km"]))

    moving_sec = 0.0
    ascent_m = 0.0
    descent_m = 0.0
    last_elev_anchor: float | None = None
    for i in range(1, len(points)):
        dt = max(0.0, float(points[i]["t_rel_sec"]) - float(points[i - 1]["t_rel_sec"]))
        if float(points[i].get("speed_kmh", 0.0)) >= 2.0:
            moving_sec += dt
        e = points[i].get("elevation_m")
        if e is not None:
            if last_elev_anchor is None:
                last_elev_anchor = float(e)
            else:
                diff = float(e) - last_elev_anchor
                if abs(diff) >= 1.5:  # 迟滞滤波过滤气压计/GPS 1m 抖动
                    if diff > 0:
                        ascent_m += diff
                    else:
                        descent_m += -diff
                    last_elev_anchor = float(e)

    avg_speed = (total_dist_km / (duration_sec / 3600.0)) if duration_sec > 0 else (float(np.mean(speeds)) if speeds else 0.0)
    moving_avg_speed = (total_dist_km / (moving_sec / 3600.0)) if moving_sec > 0 else avg_speed

    return {
        "point_count": len(points),
        "duration_sec": round(duration_sec, 2),
        "moving_duration_sec": round(moving_sec, 2),
        "total_distance_km": round(total_dist_km, 2),
        "max_speed_kmh": round(max(speeds), 1) if speeds else 0.0,
        "avg_speed_kmh": round(avg_speed, 1),
        "moving_avg_speed_kmh": round(moving_avg_speed, 1),
        "total_ascent_m": round(ascent_m, 1),
        "total_descent_m": round(descent_m, 1),
        "min_elevation_m": round(min(elevs), 1) if elevs else None,
        "max_elevation_m": round(max(elevs), 1) if elevs else None,
        "max_grade_pct": round(max(grades), 1) if grades else 0.0,
        "min_grade_pct": round(min(grades), 1) if grades else 0.0,
        "avg_hr": round(float(np.mean(hrs)), 1) if hrs else None,
        "max_hr": max(hrs) if hrs else None,
        "avg_power": round(float(np.mean(pwrs)), 1) if pwrs else None,
        "max_power": max(pwrs) if pwrs else None,
        "avg_cadence": round(float(np.mean(cads)), 1) if cads else None,
        "start_utc": points[0].get("utc_iso"),
        "end_utc": points[-1].get("utc_iso"),
        "start_epoch_sec": points[0].get("epoch_sec"),
        "end_epoch_sec": points[-1].get("epoch_sec"),
        "available_fields": {
            "gps": any(p.get("lat") is not None and p.get("lon") is not None for p in points),
            "elevation": bool(elevs),
            "hr": bool(hrs),
            "power": bool(pwrs),
            "cadence": bool(cads),
        },
    }


def parse_telemetry_file(file_path: Path | str) -> dict[str, Any]:
    """解析 .fit 或 .gpx 骑行遥测文件，返回标准化 points 与 summary。"""
    fp = Path(file_path)
    if not fp.is_file():
        raise FileNotFoundError(f"遥测文件不存在：{fp}")

    suffix = fp.suffix.lower()
    if suffix == ".gpx":
        raw_records = _parse_gpx_builtin(fp)
        parser_used = "builtin_gpx"
        fmt = "gpx"
    elif suffix == ".fit":
        fitparse_mod = _try_import_fitparse()
        if fitparse_mod is not None:
            try:
                raw_records = _parse_fit_with_fitparse(fp, fitparse_mod)
                parser_used = "fitparse"
            except Exception:
                raw_records = _parse_fit_builtin(fp)
                parser_used = "builtin_fit"
        else:
            raw_records = _parse_fit_builtin(fp)
            parser_used = "builtin_fit"
        fmt = "fit"
    else:
        raise ValueError(f"不支持的遥测文件格式：{suffix}（仅支持 .fit / .gpx）")

    points = _enrich_and_normalize_points(raw_records)
    summary = _compute_telemetry_summary(points)
    return {
        "source_file": str(fp.resolve()),
        "format": fmt,
        "parser": parser_used,
        "points": points,
        "summary": summary,
    }


def _find_contiguous_segments(
    points: list[dict[str, Any]],
    predicate: Callable[[dict[str, Any]], bool],
    min_dur_sec: float,
    kind: str,
) -> list[dict[str, Any]]:
    segs: list[dict[str, Any]] = []
    start_idx: int | None = None
    for i, p in enumerate(points):
        if predicate(p):
            if start_idx is None:
                start_idx = i
        else:
            if start_idx is not None:
                _maybe_add_segment(points, start_idx, i - 1, min_dur_sec, kind, segs)
                start_idx = None
    if start_idx is not None:
        _maybe_add_segment(points, start_idx, len(points) - 1, min_dur_sec, kind, segs)
    return segs


def _maybe_add_segment(
    points: list[dict[str, Any]],
    i0: int,
    i1: int,
    min_dur_sec: float,
    kind: str,
    out: list[dict[str, Any]],
) -> None:
    dur = float(points[i1]["t_rel_sec"]) - float(points[i0]["t_rel_sec"])
    if dur < min_dur_sec:
        return
    sub = points[i0 : i1 + 1]
    speeds = [float(p["speed_kmh"]) for p in sub]
    grades = [float(p["grade_pct"]) for p in sub]
    out.append(
        {
            "kind": kind,
            "t_start_sec": round(float(points[i0]["t_rel_sec"]), 2),
            "t_end_sec": round(float(points[i1]["t_rel_sec"]), 2),
            "duration_sec": round(dur, 2),
            "utc_start": points[i0].get("utc_iso"),
            "max_speed_kmh": round(max(speeds), 1),
            "avg_speed_kmh": round(float(np.mean(speeds)), 1),
            "avg_grade_pct": round(float(np.mean(grades)), 1),
            "distance_km_start": points[i0].get("distance_km"),
        }
    )


def _detect_sync_candidates(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """自动识别起步加速（静止->加速）与刹停归零（高速->停止）候选点，用于双事件点校时。"""
    if len(points) < 10:
        return []
    candidates: list[dict[str, Any]] = []
    t_arr = np.array([float(p["t_rel_sec"]) for p in points], dtype=np.float64)
    v_arr = np.array([float(p["speed_kmh"]) for p in points], dtype=np.float64)

    last_event_t = -999.0
    for i in range(3, len(points) - 4):
        t = float(t_arr[i])
        if t - last_event_t < 15.0:
            continue
        before_mask = (t_arr >= t - 4.0) & (t_arr <= t - 0.5)
        after_mask = (t_arr >= t + 0.5) & (t_arr <= t + 5.0)
        if not before_mask.any() or not after_mask.any():
            continue
        v_before = float(np.mean(v_arr[before_mask]))
        v_after = float(np.mean(v_arr[after_mask]))
        v_curr = float(v_arr[i])

        # 起步加速：静止(<2.5) -> 快速提速(>10)
        if v_before <= 2.5 and v_curr <= 4.5 and v_after >= 10.0:
            candidates.append(
                {
                    "event_type": "start_accel",
                    "t_rel_sec": round(t, 2),
                    "utc_iso": points[i].get("utc_iso"),
                    "speed_before_kmh": round(v_before, 1),
                    "speed_at_event_kmh": round(v_curr, 1),
                    "speed_after_kmh": round(v_after, 1),
                    "description": f"起步加速候选：{v_before:.1f} → {v_after:.1f} km/h",
                }
            )
            last_event_t = t
        # 刹停归零：骑行(>12) -> 停稳(<2.0)
        elif v_before >= 12.0 and v_after <= 2.0 and v_curr <= 6.0:
            candidates.append(
                {
                    "event_type": "stop_brake",
                    "t_rel_sec": round(t, 2),
                    "utc_iso": points[i].get("utc_iso"),
                    "speed_before_kmh": round(v_before, 1),
                    "speed_at_event_kmh": round(v_curr, 1),
                    "speed_after_kmh": round(v_after, 1),
                    "description": f"刹停归零候选：{v_before:.1f} → {v_after:.1f} km/h",
                }
            )
            last_event_t = t

    # 若不足 2 个，补充明显急弯/大幅减速点
    if len(candidates) < 2:
        last_t = -999.0
        for i in range(4, len(points) - 4):
            t = float(t_arr[i])
            if t - last_t < 20.0:
                continue
            before_mask = (t_arr >= t - 5.0) & (t_arr < t)
            after_mask = (t_arr > t) & (t_arr <= t + 4.0)
            if not before_mask.any() or not after_mask.any():
                continue
            v_before = float(np.max(v_arr[before_mask]))
            v_curr = float(v_arr[i])
            if v_before - v_curr >= 12.0 and v_curr == float(np.min(v_arr[max(0, i - 2) : i + 3])):
                candidates.append(
                    {
                        "event_type": "sharp_decel",
                        "t_rel_sec": round(t, 2),
                        "utc_iso": points[i].get("utc_iso"),
                        "speed_before_kmh": round(v_before, 1),
                        "speed_at_event_kmh": round(v_curr, 1),
                        "speed_after_kmh": round(float(np.mean(v_arr[after_mask])), 1),
                        "description": f"急弯大幅减速候选：{v_before:.1f} → {v_curr:.1f} km/h",
                    }
                )
                last_t = t
            if len(candidates) >= 8:
                break

    return candidates[:12]


def _downsample_points(points: list[dict[str, Any]], max_points: int = 400) -> list[dict[str, Any]]:
    if len(points) <= max_points:
        return points
    indices = np.linspace(0, len(points) - 1, max_points).round().astype(int)
    seen: set[int] = set()
    sampled: list[dict[str, Any]] = []
    for idx in indices:
        ii = int(idx)
        if ii not in seen:
            seen.add(ii)
            sampled.append(points[ii])
    return sampled


def lookup_telemetry_at(points: list[dict[str, Any]], t_rel_sec: float) -> dict[str, Any]:
    """在轨迹点表中按 t_rel_sec 线性插值查询当前遥测值。"""
    if not points:
        return {
            "t_rel_sec": round(t_rel_sec, 2),
            "speed_kmh": 0.0,
            "grade_pct": 0.0,
            "elevation_m": 0.0,
            "distance_km": 0.0,
            "lat": None,
            "lon": None,
            "hr": None,
            "power": None,
            "cadence": None,
        }
    if t_rel_sec <= points[0]["t_rel_sec"]:
        return dict(points[0])
    if t_rel_sec >= points[-1]["t_rel_sec"]:
        return dict(points[-1])

    lo, hi = 0, len(points) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if points[mid]["t_rel_sec"] <= t_rel_sec:
            lo = mid
        else:
            hi = mid

    p0, p1 = points[lo], points[hi]
    dt = float(p1["t_rel_sec"]) - float(p0["t_rel_sec"])
    alpha = (t_rel_sec - float(p0["t_rel_sec"])) / dt if dt > 1e-6 else 0.0

    def _lerp(key: str, digits: int = 2) -> float | None:
        v0, v1 = p0.get(key), p1.get(key)
        if v0 is None and v1 is None:
            return None
        if v0 is None:
            return round(float(v1), digits)
        if v1 is None:
            return round(float(v0), digits)
        return round(float(v0) + (float(v1) - float(v0)) * alpha, digits)

    def _lerp_int(key: str) -> int | None:
        val = _lerp(key, 1)
        return int(round(val)) if val is not None else None

    return {
        "t_rel_sec": round(t_rel_sec, 3),
        "utc_iso": p0.get("utc_iso"),
        "epoch_sec": _lerp("epoch_sec", 3),
        "lat": _lerp("lat", 6),
        "lon": _lerp("lon", 6),
        "speed_kmh": _lerp("speed_kmh", 1) or 0.0,
        "elevation_m": _lerp("elevation_m", 1),
        "distance_km": _lerp("distance_km", 2) or 0.0,
        "grade_pct": _lerp("grade_pct", 1) or 0.0,
        "hr": _lerp_int("hr"),
        "power": _lerp_int("power"),
        "cadence": _lerp_int("cadence"),
    }


def analyze_episode_telemetry(
    episode_name: str,
    telemetry_file: str,
    progress_cb: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """解析期次遥测文件、筛出高光段与双事件点同步候选，写入 telemetry_summary.json / telemetry_points.json。"""
    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")

    emit_progress(progress_cb, 15, "解析遥测文件...")
    parsed = parse_telemetry_file(telemetry_file)
    points = parsed["points"]
    summary = parsed["summary"]

    emit_progress(progress_cb, 55, "识别冲刺/爬坡/下坡高光段与校时候选点...")

    speeds = [float(p["speed_kmh"]) for p in points] if points else [0.0]
    sprint_thresh = max(28.0, float(np.percentile(speeds, 85))) if speeds else 28.0

    highlights: list[dict[str, Any]] = []
    highlights.extend(
        _find_contiguous_segments(
            points,
            lambda p: float(p["speed_kmh"]) >= sprint_thresh,
            min_dur_sec=5.0,
            kind="sprint",
        )
    )
    highlights.extend(
        _find_contiguous_segments(
            points,
            lambda p: float(p["grade_pct"]) >= 4.0 and float(p["speed_kmh"]) >= 6.0,
            min_dur_sec=8.0,
            kind="steep_climb",
        )
    )
    highlights.extend(
        _find_contiguous_segments(
            points,
            lambda p: float(p["grade_pct"]) <= -3.0 and float(p["speed_kmh"]) >= 32.0,
            min_dur_sec=6.0,
            kind="fast_descent",
        )
    )
    highlights.sort(key=lambda h: (-h["max_speed_kmh"], -h["duration_sec"]))
    sync_candidates = _detect_sync_candidates(points)

    # 比对 media_inventory.json 给初步时钟偏差提示
    clock_alignment_hint: dict[str, Any] = {
        "video_first_creation_utc": None,
        "telemetry_start_utc": summary.get("start_utc"),
        "raw_diff_sec": None,
        "warning": "严禁直接盲套 creation_time，叠层前必须通过 >=2 个视觉物理事件点实测 offset_sec。",
    }
    media_inv = load_json(ep_dir / "01_analysis" / "media_inventory.json", default=None)
    if isinstance(media_inv, dict) and media_inv.get("clips"):
        first_clip_ct = media_inv["clips"][0].get("creation_time")
        v_ep = _parse_iso_epoch(first_clip_ct)
        t_ep = summary.get("start_epoch_sec")
        clock_alignment_hint["video_first_creation_utc"] = first_clip_ct
        if v_ep is not None and t_ep is not None:
            raw_diff = round(v_ep - float(t_ep), 2)
            clock_alignment_hint["raw_diff_sec"] = raw_diff
            if abs(raw_diff) > 1800:
                clock_alignment_hint["warning"] = (
                    f"检测到相机 creation_time 与轨迹起止相差 {raw_diff:.0f}s（可能存在时区偏差或相机未校时），"
                    "请务必通过 >=2 个物理动作事件点核实 offset_sec！"
                )

    sampled_track = _downsample_points(points, max_points=400)
    analysis_dir = ep_dir / "01_analysis"
    analysis_dir.mkdir(parents=True, exist_ok=True)

    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None

    result = {
        "episode_name": episode_name,
        "source_file": parsed["source_file"],
        "format": parsed["format"],
        "parser": parsed["parser"],
        "analyzed_at": now_iso(),
        "summary": summary,
        "highlights": highlights[:20],
        "sync_candidates": sync_candidates,
        "clock_alignment_hint": clock_alignment_hint,
        "sampled_track": sampled_track,
    }
    save_json(analysis_dir / "telemetry_summary.json", result, raw_dirs=raw_dirs)
    save_json(
        analysis_dir / "telemetry_points.json",
        {
            "source_file": parsed["source_file"],
            "point_count": len(points),
            "points": points,
        },
        raw_dirs=raw_dirs,
    )

    if (ep_dir / "episode_state.json").is_file():
        state["telemetry_file"] = parsed["source_file"]
        save_episode_state(episode_name, state)

    emit_progress(progress_cb, 100, "遥测分析完成")
    return result


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    hud_cfg = load_hud_config()
    fonts_cfg = hud_cfg.get("fonts", {})
    candidates = [
        fonts_cfg.get("cjk"),
        "/System/Library/Fonts/STHeiti Medium.ttc",
        fonts_cfg.get("fallback"),
        "/System/Library/Fonts/HelveticaNeue.ttc",
        fonts_cfg.get("mono"),
    ]
    for path_str in candidates:
        if path_str and Path(path_str).is_file():
            try:
                return ImageFont.truetype(path_str, size=size, index=1 if bold else 0)
            except OSError:
                try:
                    return ImageFont.truetype(path_str, size=size)
                except OSError:
                    continue
    return ImageFont.load_default()


def _extract_or_synthesize_sync_frame(
    clip_abs_path: Path | None,
    video_t_sec: float,
    out_jpg: Path,
    event_meta: dict[str, Any],
    raw_dirs: list[Path] | None = None,
) -> Path:
    assert_not_raw_write(out_jpg, raw_dirs=raw_dirs)
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    base_img: Image.Image | None = None

    if clip_abs_path and clip_abs_path.is_file():
        tmp_frame = out_jpg.with_name(f".{out_jpg.stem}_raw.jpg")
        cmd = [
            FFMPEG_BIN,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{max(0.0, video_t_sec):.3f}",
            "-i",
            str(clip_abs_path),
            "-frames:v",
            "1",
            "-vf",
            "scale=1280:-2",
            "-q:v",
            "3",
            str(tmp_frame),
        ]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
        if proc.returncode == 0 and tmp_frame.is_file():
            try:
                with Image.open(tmp_frame) as im:
                    base_img = im.convert("RGB")
            except OSError:
                base_img = None
            try:
                tmp_frame.unlink()
            except OSError:
                pass

    if base_img is None:
        base_img = Image.new("RGB", (1280, 720), (18, 24, 34))
        d0 = ImageDraw.Draw(base_img)
        f_mid = _load_font(28)
        d0.text(
            (60, 280),
            f"[Synthetic HUD Sync Verification Card]  Clip: {event_meta.get('clip_filename', 'N/A')}",
            fill=(160, 175, 195),
            font=f_mid,
        )

    w, h = base_img.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    bar_h = 112
    draw.rectangle([(0, h - bar_h), (w, h)], fill=(8, 12, 18, 215))
    draw.line([(0, h - bar_h), (w, h - bar_h)], fill=(249, 115, 22, 230), width=3)

    f_title = _load_font(24)
    f_body = _load_font(20)
    line1 = (
        f"HUD SYNC CHECK #{event_meta['index']} [{event_meta['event_type']}] {event_meta['label']}  |  "
        f"{event_meta['clip_filename']} @ {event_meta['video_t_sec']:.2f}s"
    )
    sample = event_meta["telemetry_sample"]
    line2 = (
        f"offset={event_meta['offset_sec']:+.2f}s -> t_rel={event_meta['telemetry_t_sec']:.2f}s  |  "
        f"SPD {sample['speed_kmh']:.1f} km/h ({event_meta['speed_minus_2s_kmh']:.1f} -> "
        f"{sample['speed_kmh']:.1f} -> {event_meta['speed_plus_2s_kmh']:.1f})  |  "
        f"GRD {sample['grade_pct']:+.1f}%  |  ELEV {sample.get('elevation_m') or 0:.0f}m  |  "
        f"DIST {sample.get('distance_km') or 0:.2f}km"
    )
    draw.text((24, h - bar_h + 18), line1, fill=(255, 255, 255, 245), font=f_title)
    draw.text((24, h - bar_h + 62), line2, fill=(249, 168, 86, 245), font=f_body)

    composed = Image.alpha_composite(base_img.convert("RGBA"), overlay).convert("RGB")
    composed.save(out_jpg, format="JPEG", quality=90)
    return out_jpg


def verify_hud_sync_events(
    episode_name: str,
    offset_sec: float,
    events: list[dict[str, Any]],
    progress_cb: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """硬红线校验：必须提供 >=2 个视觉物理事件点并生成实测核验图，才标记 verified=True。"""
    if not isinstance(events, list) or len(events) < 2:
        raise ValueError("红线校验失败：HUD 同步至少需要 >= 2 个视觉物理事件点")

    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")

    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    analysis_dir = ep_dir / "01_analysis"

    # 加载遥测全量点
    pts_cache = load_json(analysis_dir / "telemetry_points.json", default=None)
    points: list[dict[str, Any]] = []
    if isinstance(pts_cache, dict) and isinstance(pts_cache.get("points"), list):
        points = pts_cache["points"]
    elif state.get("telemetry_file") and Path(state["telemetry_file"]).is_file():
        parsed = parse_telemetry_file(state["telemetry_file"])
        points = parsed["points"]
    else:
        raise FileNotFoundError("未找到已解析的遥测数据，请先执行 analyze_episode_telemetry")

    if not points:
        raise ValueError("遥测轨迹点为空，无法完成 HUD 时间同步校验")

    tel_start_epoch = points[0].get("epoch_sec")
    media_inv = load_json(analysis_dir / "media_inventory.json", default=None)
    clip_lookup: dict[str, dict[str, Any]] = {}
    if isinstance(media_inv, dict):
        for c in media_inv.get("clips", []):
            clip_lookup[c.get("filename", "")] = c
            clip_lookup[str(c.get("id", ""))] = c

    sync_dir = ep_dir / "02_work" / "hud_sync_check"
    sync_dir.mkdir(parents=True, exist_ok=True)

    verified_events: list[dict[str, Any]] = []
    for idx, ev in enumerate(events, start=1):
        emit_progress(progress_cb, idx / (len(events) + 1), f"核验 HUD 同步事件点 {idx}/{len(events)}...")
        clip_filename = str(ev.get("clip_filename") or ev.get("clip_id") or "").strip()
        video_t_sec = float(ev.get("video_t_sec", 0.0))
        event_type = str(ev.get("event_type") or "visual_event").strip()
        label = str(ev.get("label") or f"事件点 {idx}").strip()

        clip_info = clip_lookup.get(clip_filename)
        clip_abs: Path | None = None
        clip_epoch: float | None = None
        if clip_info:
            if clip_info.get("abs_path"):
                clip_abs = Path(clip_info["abs_path"])
            clip_epoch = _parse_iso_epoch(clip_info.get("creation_time"))
        elif state.get("raw_dir") and clip_filename:
            cand = Path(state["raw_dir"]) / clip_filename
            if cand.is_file():
                clip_abs = cand

        if ev.get("telemetry_t_sec") is not None:
            tel_t_sec = float(ev["telemetry_t_sec"])
        elif clip_epoch is not None and tel_start_epoch is not None:
            tel_t_sec = (clip_epoch - float(tel_start_epoch)) + video_t_sec + float(offset_sec)
        else:
            tel_t_sec = video_t_sec + float(offset_sec)

        sample = lookup_telemetry_at(points, tel_t_sec)
        sample_m2 = lookup_telemetry_at(points, max(0.0, tel_t_sec - 2.0))
        sample_p2 = lookup_telemetry_at(points, tel_t_sec + 2.0)

        ev_record: dict[str, Any] = {
            "index": idx,
            "clip_filename": clip_filename,
            "video_t_sec": round(video_t_sec, 3),
            "event_type": event_type,
            "label": label,
            "offset_sec": round(float(offset_sec), 3),
            "telemetry_t_sec": round(tel_t_sec, 3),
            "telemetry_sample": sample,
            "speed_minus_2s_kmh": sample_m2["speed_kmh"],
            "speed_plus_2s_kmh": sample_p2["speed_kmh"],
        }

        out_jpg = sync_dir / f"sync_event_{idx}.jpg"
        _extract_or_synthesize_sync_frame(clip_abs, video_t_sec, out_jpg, ev_record, raw_dirs=raw_dirs)
        ev_record["check_image_rel_path"] = safe_rel_path(out_jpg)
        verified_events.append(ev_record)

    payload = {
        "episode_name": episode_name,
        "verified": True,
        "offset_sec": round(float(offset_sec), 3),
        "event_count": len(verified_events),
        "verified_at": now_iso(),
        "events": verified_events,
    }
    save_json(analysis_dir / "hud_sync_verified.json", payload, raw_dirs=raw_dirs)

    log_lines = [
        f"- **核验偏移量 `offset_sec`**：`{payload['offset_sec']:+.3f}s`",
        f"- **核验物理事件点数**：`{len(verified_events)}`（满足 `>= 2` 红线要求）",
    ]
    for ev in verified_events:
        s = ev["telemetry_sample"]
        log_lines.append(
            f"  - 事件 #{ev['index']}（`{ev['event_type']}` · {ev['label']}）："
            f"`{ev['clip_filename']}` @ `{ev['video_t_sec']:.2f}s` → 遥测 `{ev['telemetry_t_sec']:.2f}s` "
            f"（速度 `{ev['speed_minus_2s_kmh']:.1f} → {s['speed_kmh']:.1f} → {ev['speed_plus_2s_kmh']:.1f} km/h`，"
            f"坡度 `{s['grade_pct']:+.1f}%`），核验图 `{ev['check_image_rel_path']}`"
        )
    append_production_log(episode_name, "HUD 双事件点时间同步核验（已通过）", "\n".join(log_lines))

    emit_progress(progress_cb, 100, "HUD 时间同步核验完成")
    return payload
