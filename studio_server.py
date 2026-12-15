#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import mimetypes
import os
import queue
import re
import subprocess
import sys
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

APP_ROOT = Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from pipeline import (
    beat_sync,
    config,
    episode_store,
    hud_renderer,
    inspector,
    multicam,
    qa_publish,
    raw_preview,
    renderer,
    route_intro,
    segment,
    telemetry,
    velotrace_bridge,
    velotrace_film,
    velotrace_link,
    voiceover,
    workflows,
)
from pipeline.orchestrator import ORCHESTRATOR

# 用户数据目录（源码运行时等于 APP_ROOT；桌面版为 VELOCUT_DATA_DIR）
WORKSPACE_ROOT = config.WORKSPACE_ROOT


def _build_ai_handoff_prompt(ep_name: str) -> str:
    """生成可直接粘贴进任意 AI 对话（Antigravity / Claude / ChatGPT / Cursor）的编导交接包。"""
    detail = episode_store.get_episode_detail(ep_name)
    mode_meta = detail.get("video_mode_meta") or config.get_video_mode(detail.get("video_mode"))
    climb = detail.get("workflow") == "climb"
    if climb:
        mode_meta = {"name": "爬坡挑战", "id": "climb", "badge": "16:9", "hud_style": "climb",
                     "description": "按赛段时间组片，原速硬切，空档跳进，保留原声并展示赛段成绩卡。"}
    inv = detail.get("media_inventory") or {}
    clips = inv.get("clips") or []
    cs_list = detail.get("contact_sheets") or []
    sl = detail.get("shotlist") or {}
    shots = sl.get("shots") or []
    beats = detail.get("beats_summary") or {}
    tel = detail.get("telemetry_summary") or {}
    vo = detail.get("voiceover_analysis") or {}
    mc = detail.get("multicam_sync") or {}

    lines = [
        f"请作为我的骑行 Vlog AI 编导，基于本工作区已有分析产物，协助我审看和优化期次 `{ep_name}` 的剪辑方案：",
        "",
        "## 1. 期次与视频模式",
        f"- 工作区路径：`{WORKSPACE_ROOT}`",
        f"- 期次目录：`episodes/{ep_name}`",
        f"- 原始素材目录（绝对只读）：`{detail.get('raw_dir', '')}`（共 `{len(clips)}` 段原片）",
        f"- 当前模式：**{mode_meta.get('name')}**（`{mode_meta.get('id')}` · `{mode_meta.get('badge')}`）",
        f"- 模式核心策略：{mode_meta.get('description', '')}",
        f"- 启用 HUD：`{detail.get('use_hud')}`（样式 `{mode_meta.get('hud_style', 'safa_minimal')}`）",
        "",
        "## 2. 必看分析产物（请优先读取）",
        f"- 媒体体检与声画窗口：`episodes/{ep_name}/01_analysis/media_inventory.json`、`activity_metrics.json`",
        f"- 接触表图片（共 {len(cs_list)} 张，核对拍摄范围和校时事件点）：" if climb else
        f"- 接触表图片（共 {len(cs_list)} 张，用于肉眼挑最帅机位与排除低头/停顿帧）：",
    ]
    for cs in cs_list[:8]:
        lines.append(f"  - `{cs['rel_path']}`")
    if len(cs_list) > 8:
        lines.append(f"  - … 其余 {len(cs_list) - 8} 张位于 `episodes/{ep_name}/01_analysis/contact_sheets/`")
    if detail.get("shotlist_filename"):
        lines.append(f"- 当前分镜单：`episodes/{ep_name}/01_analysis/{detail['shotlist_filename']}`（共 `{len(shots)}` 镜，总时长 `{sl.get('actual_total_sec', '-')}s`）")
    if beats:
        lines.append(
            f"- 配乐节拍：`{beats.get('track', '-')}` · `{beats.get('bpm', '-')} BPM` · 主 Drop：`{beats.get('drop_points', [])[:3]}`"
        )
    if tel:
        st = tel.get("summary") or tel
        lines.append(
            f"- 遥测摘要：总里程 `{st.get('total_distance_km', '-')} km`，总爬升 `+{st.get('total_ascent_m', '-')} m`，极速 `{st.get('max_speed_kmh', '-')} km/h`"
        )
    if vo:
        lines.append(
            f"- 口播 VAD：`{vo.get('speech_clip_count', 0)}/{vo.get('clip_count', 0)}` 段含清晰人声（共 `{vo.get('total_speech_sec', 0)}s`），SRT：`{detail.get('subtitles_rel_path') or '待生成'}`"
        )
    if mc:
        lines.append(f"- 多机位同步：{mc.get('summary', '')}")

    lines.extend(
        [
            "",
            "## 3. 不可违背的硬性红线",
            "1. 原始素材绝对只读，严禁移动/改名/覆盖/删除；严禁使用后期假 ND 模糊（tmix/tblend/minterpolate）或阶跃变速，全片锁死 `1.0x` 原速。",
            "2. 所有渲染输出必须版本递增（`preview-vN` / `final-vN` / `vertical-vN`），绝不覆盖历史成片。",
            "3. 叠加速度 HUD 前须完成 >=2 个视觉物理事件点的时间同步核验，且必须在 HDR 调色之后叠加。",
        ]
    )
    # Suggestions submitted from VeloCut's single edit-suggestion box (sent back at a gate).
    gates = detail.get("gates") or {}
    review_blocks = []
    for gate_key, gate_name in (("gate_1_shotlist", "闸门 1 · 分镜单"), ("gate_2_preview", "闸门 2 · 预览")):
        g = gates.get(gate_key) or {}
        if g.get("status") == "revision_requested" and (g.get("comment") or "").strip():
            version = f"（针对 `{g['version']}`）" if g.get("version") else ""
            review_blocks.append(f"### {gate_name}{version}\n{g['comment'].strip()}")
    if review_blocks:
        lines.extend(["", "## 4. 待处理的剪辑建议（用户在 VeloCut 中提交，请逐条落实）", *review_blocks])
    if climb:
        selected = detail.get("segment") or {}
        if selected:
            lines.extend(["", f"遥测 {selected['start_t']:g}–{selected['end_t']:g} 秒 · 覆盖 {selected['coverage_ratio']:.2%}",
                          f"配乐 {selected.get('bgm_filename') or '仅原声'}"])
        lines.extend(["", "## 爬坡挑战", f"赛段 {selected.get('name') or '待选'}",
                      "检查遥测与两个视觉事件点，核对赛段范围、覆盖率和硬切片段。按时间原速组片，不进行挑片或卡点。",
                      "通过选赛段更新分镜，先审赛段与分镜，再生成预览。预览获批后方可渲染终版。"])
        return "\n".join(lines)
    lines.extend(
        [
            "",
            "## 5. 本次请帮我完成" if review_blocks else "## 4. 本次请帮我完成",
            *(["- 先逐条落实第 4 节的剪辑建议，改完后递增渲染新的预览版供我审看。"] if review_blocks else []),
            "- 查看上述接触表与当前分镜单，指出需要删减的平淡/遮挡/卡顿镜头，并给出优化后的起止秒数与高潮撞 Drop 方案；",
            "- 如需直接落盘，请更新 `episodes/" + ep_name + "/01_analysis/shotlist_active.json` 并提示我在 VeloCut 前端刷新审片或一键渲染。",
        ]
    )
    return "\n".join(lines)

WEB_DIR = APP_ROOT / "web"

mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("video/quicktime", ".mov")
mimetypes.add_type("audio/mpeg", ".mp3")
mimetypes.add_type("audio/wav", ".wav")
mimetypes.add_type("audio/mp4", ".m4a")
mimetypes.add_type("audio/flac", ".flac")
mimetypes.add_type("audio/aac", ".aac")
mimetypes.add_type("audio/ogg", ".ogg")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/xml", ".fcpxml")
mimetypes.add_type("application/xml", ".xml")


def _parse_range_header(range_header: str, file_size: int) -> Optional[Tuple[int, int]]:
    m = re.match(r"bytes=(\d*)-(\d*)", range_header.strip())
    if not m:
        return None
    start_s, end_s = m.group(1), m.group(2)
    if start_s == "" and end_s == "":
        return None
    if start_s == "":
        length = int(end_s)
        start = max(0, file_size - length)
        end = file_size - 1
    else:
        start = int(start_s)
        end = int(end_s) if end_s else file_size - 1
    if start >= file_size or start > end:
        return None
    return start, min(end, file_size - 1)


def _resolve_safe_path(base_dir: Path, rel_parts: str) -> Optional[Path]:
    decoded = urllib.parse.unquote(rel_parts).lstrip("/")
    candidate = (base_dir / decoded).resolve()
    base_resolved = base_dir.resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError:
        return None
    return candidate


_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})
_ALLOWED_MEDIA_PREFIXES = ("episodes/", "assets/bgm/", "presets/")
_ALLOWED_MEDIA_EXTENSIONS = frozenset(
    {
        ".mp4",
        ".mov",
        ".webm",
        ".mp3",
        ".wav",
        ".m4a",
        ".flac",
        ".aac",
        ".ogg",
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
        ".svg",
        ".fcpxml",
        ".srt",
        ".md",
        ".json",
        ".gpx",
        ".fit",
    }
)
_BLOCKED_MEDIA_FILENAMES = frozenset({"episode_state.json"})


def _extract_host_name(host_value: str) -> Optional[str]:
    raw = (host_value or "").strip()
    if not raw or any(ch in raw for ch in ("/", "\\", "@", " ", "\t", "?", "#")):
        return None
    try:
        parsed = urllib.parse.urlparse(f"http://{raw}")
        return (parsed.hostname or "").lower() or None
    except ValueError:
        return None


def _resolve_allowed_workspace_media(rel_parts: str) -> Optional[Path]:
    """严格白名单校验 /media/workspace/ 静态媒体访问：限制前缀、禁止隐藏段与敏感文件、校验扩展名。"""
    decoded = urllib.parse.unquote(rel_parts).lstrip("/")
    if not decoded or "\x00" in decoded:
        return None
    raw_segments = [seg for seg in decoded.replace("\\", "/").split("/") if seg]
    if any(seg.startswith(".") for seg in raw_segments):
        return None

    candidate = _resolve_safe_path(WORKSPACE_ROOT, decoded)
    if candidate is None:
        return None

    ws_root = WORKSPACE_ROOT.resolve()
    try:
        rel_path = candidate.relative_to(ws_root)
    except ValueError:
        return None

    rel_posix = rel_path.as_posix()
    if not rel_posix.startswith(_ALLOWED_MEDIA_PREFIXES):
        return None
    if any(part.startswith(".") for part in rel_path.parts):
        return None
    if candidate.name.lower() in _BLOCKED_MEDIA_FILENAMES:
        return None
    if candidate.suffix.lower() not in _ALLOWED_MEDIA_EXTENSIONS:
        return None
    return candidate


def _validate_telemetry_file(path_val: Any) -> Optional[str]:
    if path_val is None:
        return None
    cleaned = str(path_val).strip()
    if not cleaned:
        return None
    if "\x00" in cleaned:
        raise ValueError("telemetry_file 包含非法字符")
    if Path(cleaned).suffix.lower() not in (".fit", ".gpx"):
        raise ValueError(f"telemetry_file 必须以 .fit 或 .gpx 结尾：{cleaned}")
    return cleaned


def _validate_bg_frame_path(ep_name: str, path_val: Any) -> Optional[str]:
    if path_val is None:
        return None
    cleaned = str(path_val).strip()
    if not cleaned:
        return None
    if "\x00" in cleaned:
        raise ValueError("bg_frame_path 包含非法字符")
    raw_p = Path(cleaned)
    cand = raw_p.resolve() if raw_p.is_absolute() else (WORKSPACE_ROOT / raw_p).resolve()
    if cand.suffix.lower() not in (".jpg", ".jpeg", ".png"):
        raise ValueError(f"bg_frame_path 必须为图片文件（.jpg/.jpeg/.png）：{cleaned}")

    ep_state = episode_store.get_episode_state(ep_name)
    allowed_roots = [WORKSPACE_ROOT.resolve()]
    raw_dir_str = str(ep_state.get("raw_dir") or "").strip()
    if raw_dir_str:
        allowed_roots.append(Path(raw_dir_str).resolve())

    for root in allowed_roots:
        try:
            cand.relative_to(root)
            return str(cand)
        except ValueError:
            continue
    raise ValueError("bg_frame_path 必须位于工作区或当前期次 raw_dir 内")


def _validate_custom_hud_mov(path_val: Any) -> Optional[str]:
    if path_val is None:
        return None
    cleaned = str(path_val).strip()
    if not cleaned:
        return ""
    if "\x00" in cleaned:
        raise ValueError("custom_hud_mov 包含非法字符")
    if Path(cleaned).suffix.lower() not in (".mov", ".webm", ".mp4"):
        raise ValueError(f"custom_hud_mov 必须为视频文件（.mov/.webm/.mp4）：{cleaned}")
    return cleaned


def _validate_bgm_filename(bgm_val: Any) -> Optional[str]:
    """严格校验 BGM 文件名位于 config.BGM_DIR 内，拒绝绝对路径与目录穿越。"""
    if bgm_val is None:
        return None
    cleaned = str(bgm_val).strip()
    if not cleaned:
        return None
    if "\x00" in cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned or Path(cleaned).is_absolute():
        raise ValueError(f"非法 BGM 路径（禁止路径穿越或绝对路径）：{cleaned}")
    safe_bgm = _resolve_safe_path(config.BGM_DIR, cleaned)
    if safe_bgm is None or safe_bgm.parent != config.BGM_DIR.resolve():
        raise ValueError(f"非法 BGM 路径（越出曲库目录）：{cleaned}")
    return safe_bgm.name


MAX_JSON_BODY_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_SRT_BYTES = 2 * 1024 * 1024  # 2 MB


def _open_in_file_manager(target: Path) -> None:
    """用系统文件管理器打开目录：macOS 访达、Windows 资源管理器、其它系统 xdg-open。"""
    if sys.platform == "darwin":
        subprocess.run(["open", str(target)], check=False)
    elif os.name == "nt":
        os.startfile(str(target))  # type: ignore[attr-defined]
    else:
        subprocess.run(["xdg-open", str(target)], check=False)


_BRIDGE_PREFIX = "/api/bridge/"
_BRIDGE_UPLOAD_CTYPES = ("application/octet-stream", "video/")


class StudioRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    #: 当前请求通过桥接来源校验时的 Origin（keep-alive 下同一实例会处理多个请求，每次解析请求时重置）
    _bridge_origin: Optional[str] = None

    def parse_request(self) -> bool:
        self._bridge_origin = None
        return super().parse_request()

    def end_headers(self) -> None:
        # 桥接接口统一在这里补跨域头，_send_json / _serve_file 无需感知
        if self._bridge_origin:
            self.send_header("Access-Control-Allow-Origin", self._bridge_origin)
            self.send_header("Access-Control-Expose-Headers", "Content-Length, Content-Range, Accept-Ranges")
            self.send_header("Vary", "Origin")
        super().end_headers()

    def _check_bridge_origin(self, path: str) -> bool:
        """桥接路径：Host 必须为本机；带 Origin 时必须通过桥接来源校验（本机或 VELOTRACE_URL 的源）。"""
        if not path.startswith(_BRIDGE_PREFIX):
            return False
        if not self._is_allowed_origin(check_origin=False):
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        if not velotrace_bridge.is_allowed_bridge_origin(origin, _LOCAL_HOSTS):
            return False
        self._bridge_origin = origin
        return True

    def do_OPTIONS(self) -> None:
        path = urllib.parse.urlparse(self.path).path
        if not path.startswith(_BRIDGE_PREFIX):
            self._send_json({"error": f"Unknown OPTIONS endpoint: {path}"}, HTTPStatus.NOT_FOUND)
            return
        origin = (self.headers.get("Origin") or "").strip()
        if not origin or not self._check_bridge_origin(path):
            self._bridge_origin = None
            self._send_json({"error": "Forbidden origin or host"}, HTTPStatus.FORBIDDEN)
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Range")
        self.send_header("Access-Control-Max-Age", "600")
        if (self.headers.get("Access-Control-Request-Private-Network") or "").strip().lower() == "true":
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _handle_bridge_get(self, path: str, query: str) -> None:
        if path == "/api/bridge/status":
            self._send_json(velotrace_bridge.status())
            return
        if path == "/api/bridge/episodes":
            self._send_json(velotrace_bridge.list_episodes())
            return
        if path == "/api/bridge/highlights":
            qs = urllib.parse.parse_qs(query)
            self._send_json(velotrace_bridge.list_highlight_exports(qs.get("activity_id", [""])[0] or None))
            return
        m_file = re.match(r"^/api/bridge/highlights/([^/]+)/([^/]+)/([^/]+)$", path)
        if m_file:
            ep, name, filename = (urllib.parse.unquote(g) for g in m_file.groups())
            self._serve_file(velotrace_bridge.resolve_highlight_file(ep, name, filename))
            return
        self._send_json({"error": f"Unknown bridge endpoint: {path}"}, HTTPStatus.NOT_FOUND)

    def _handle_bridge_post(self, path: str, query: str) -> None:
        m_film = re.match(r"^/api/bridge/episodes/([^/]+)/velotrace-film$", path)
        if not m_film:
            self._send_json({"error": f"Unknown bridge endpoint: {path}"}, HTTPStatus.NOT_FOUND)
            return
        try:
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype and not ctype.startswith(_BRIDGE_UPLOAD_CTYPES):
                raise ValueError("请以原始视频流上传（Content-Type: application/octet-stream 或 video/*）")
            film_ep = urllib.parse.unquote(m_film.group(1))
            qs = urllib.parse.parse_qs(query)
            # 原始视频流上传（不经 JSON），边读边写盘
            film = velotrace_film.import_film(
                film_ep,
                qs.get("filename", [""])[0] or self.headers.get("X-Filename") or "",
                self.rfile,
                int(self.headers.get("Content-Length", "0") or "0"),
            )
        except Exception:
            # 请求体可能没读完，回错误后关闭连接，避免残留字节被当成下一个请求
            self.close_connection = True
            raise
        ORCHESTRATOR.bus.publish("episode_updated", {"episode": film_ep, "action": "velotrace_film"})
        self._send_json({"ok": True, "episode": film_ep, "film": film})

    def log_message(self, format: str, *args: Any) -> None:
        # 保持控制台简洁，仅记录关键错误或 API 请求
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(format, *args)

    def _is_allowed_origin(self, check_origin: Optional[bool] = None) -> bool:
        """校验本地 Host 并在写请求（POST/PUT）存在 Origin 时校验其主机名仍为 localhost，防 CSRF/DNS 重绑定。"""
        host_name = _extract_host_name(self.headers.get("Host", ""))
        if host_name not in _LOCAL_HOSTS:
            return False
        if check_origin is None:
            check_origin = self.command in ("POST", "PUT", "DELETE", "PATCH")
        if check_origin:
            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                try:
                    parsed_origin = urllib.parse.urlparse(origin)
                except ValueError:
                    return False
                if parsed_origin.scheme not in ("http", "https"):
                    return False
                origin_host = (parsed_origin.hostname or "").lower()
                if origin_host not in _LOCAL_HOSTS:
                    return False
        return True

    def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> Dict[str, Any]:
        raw_len = (self.headers.get("Content-Length") or "0").strip()
        try:
            length = int(raw_len)
        except ValueError as exc:
            self.close_connection = True
            raise ValueError(f"非法 Content-Length: {raw_len!r}") from exc
        if length < 0:
            self.close_connection = True
            raise ValueError("Content-Length 不能为负数")
        if length == 0:
            return {}
        if length > MAX_JSON_BODY_BYTES:
            self.close_connection = True
            raise ValueError(f"JSON 请求体超过大小上限（最大 {MAX_JSON_BODY_BYTES // (1024 * 1024)} MB）")
        raw = self.rfile.read(length)
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def _serve_file(self, file_path: Path, allow_range: bool = True) -> None:
        if not file_path.exists() or not file_path.is_file():
            self._send_json({"error": f"File not found: {file_path.name}"}, HTTPStatus.NOT_FOUND)
            return

        file_size = file_path.stat().st_size
        ctype, _ = mimetypes.guess_type(str(file_path))
        if not ctype:
            ctype = "application/octet-stream"
        if ctype.startswith(("text/", "application/javascript")):
            ctype = f"{ctype}; charset=utf-8"

        range_hdr = self.headers.get("Range") if allow_range else None
        if range_hdr:
            parsed = _parse_range_header(range_hdr, file_size)
            if parsed is None:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            start, end = parsed
            chunk_len = end - start + 1
            self.send_response(HTTPStatus.PARTIAL_CONTENT)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
            self.send_header("Content-Length", str(chunk_len))
            self.end_headers()
            try:
                with file_path.open("rb") as f:
                    f.seek(start)
                    remaining = chunk_len
                    while remaining > 0:
                        buf = f.read(min(262144, remaining))
                        if not buf:
                            break
                        self.wfile.write(buf)
                        remaining -= len(buf)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(file_size))
        if file_path.suffix.lower() in (".html", ".js", ".css"):
            self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            with file_path.open("rb") as f:
                while True:
                    buf = f.read(262144)
                    if not buf:
                        break
                    self.wfile.write(buf)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _handle_sse(self) -> None:
        self.close_connection = True
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        q = ORCHESTRATOR.bus.subscribe()
        server_shutdown = getattr(self.server, "shutdown_event", None)
        try:
            # 发送初始握手快照
            hello = json.dumps({"status": "connected", "ts": config.WORKSPACE_ROOT.name}, ensure_ascii=False)
            self.wfile.write(f"event: snapshot\ndata: {hello}\n\n".encode("utf-8"))
            self.wfile.flush()
            while not ORCHESTRATOR.bus.closed and not (server_shutdown is not None and server_shutdown.is_set()):
                try:
                    msg = q.get(timeout=15.0)
                    if msg is ORCHESTRATOR.bus._SHUTDOWN or msg is ORCHESTRATOR.bus._WAKE:
                        if ORCHESTRATOR.bus.closed or (server_shutdown is not None and server_shutdown.is_set()):
                            break
                        continue
                    ev = msg["event"]
                    data = json.dumps(msg["data"], ensure_ascii=False)
                    self.wfile.write(f"event: {ev}\ndata: {data}\n\n".encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    if ORCHESTRATOR.bus.closed or (server_shutdown is not None and server_shutdown.is_set()):
                        break
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            ORCHESTRATOR.bus.unsubscribe(q)

    def do_GET(self) -> None:
        if not self._is_allowed_origin(check_origin=False):
            self._send_json({"error": "Forbidden host"}, HTTPStatus.FORBIDDEN)
            return

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            if path.startswith(_BRIDGE_PREFIX):
                # 来源不在白名单时不加跨域头（浏览器读不到响应），与其它 GET 一致不额外拦截
                self._check_bridge_origin(path)
                self._handle_bridge_get(path, parsed.query)
                return

            if path == "/" or path == "/index.html":
                self._serve_file(WEB_DIR / "index.html", allow_range=False)
                return

            if path == "/favicon.ico":
                target = _resolve_safe_path(WEB_DIR, "favicon.ico")
                if target and target.exists():
                    self._serve_file(target, allow_range=False)
                else:
                    self.send_response(HTTPStatus.NO_CONTENT)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                return

            if path.startswith("/assets/") or path in ("/styles.css", "/app.js"):
                target = _resolve_safe_path(WEB_DIR, path.lstrip("/"))
                if target and target.exists():
                    self._serve_file(target, allow_range=False)
                    return

            if path.startswith("/web/"):
                target = _resolve_safe_path(WEB_DIR, path[len("/web/") :])
                if target and target.exists():
                    self._serve_file(target, allow_range=False)
                else:
                    self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
                return

            if path.startswith("/media/workspace/"):
                rel = path[len("/media/workspace/") :]
                target = _resolve_allowed_workspace_media(rel)
                if not target:
                    self._send_json({"error": "Forbidden path"}, HTTPStatus.FORBIDDEN)
                    return
                self._serve_file(target, allow_range=True)
                return

            if path == "/api/events":
                self._handle_sse()
                return

            if path == "/api/health":
                raw_env = config.detect_environment()
                ff_raw = str(raw_env.get("ffmpeg", {}).get("version") or "")
                m_ver = re.search(r"version\s+([^\s]+)", ff_raw)
                ff_ver = m_ver.group(1) if m_ver else (ff_raw.split()[0] if ff_raw else "")
                opt_tools = raw_env.get("optional_tools", {})
                compat_env = {
                    **raw_env,
                    "ffmpeg_version": ff_ver,
                    "python_version": raw_env.get("python", {}).get("version", ""),
                    "node_version": raw_env.get("node", {}).get("version", ""),
                    "venv_exists": bool(raw_env.get("venv", {}).get("exists", False)),
                    "encoders": raw_env.get("ffmpeg", {}).get("hw_encoders", []),
                    "optional_packages": {k: bool(v.get("installed")) for k, v in opt_tools.items()},
                }
                self._send_json(
                    {
                        "status": "ok",
                        "workspace_root": str(WORKSPACE_ROOT),
                        "environment": compat_env,
                    }
                )
                return

            if path == "/api/velotrace/status":
                self._send_json(velotrace_link.status())
                return

            if path == "/api/velotrace/activities":
                qs = urllib.parse.parse_qs(parsed.query)
                raw_limit = (qs.get("limit", ["25"])[0] or "25").strip()
                try:
                    limit_val = max(1, min(100, int(raw_limit)))
                except ValueError as exc:
                    raise ValueError(f"非法 limit 参数：{raw_limit!r}") from exc
                try:
                    activities = velotrace_link.list_recent_activities(limit=limit_val)
                except velotrace_link.VeloTraceError as exc:
                    self._send_json({"ok": False, "error": str(exc), "activities": []}, HTTPStatus.BAD_GATEWAY)
                    return
                self._send_json(
                    {
                        "ok": True,
                        "activities": activities,
                        "total": len(activities),
                        "base_url": velotrace_link.get_config().get("base_url"),
                    }
                )
                return

            m_vt = re.match(r"^/api/velotrace/activities/([^/]+)$", path)
            if m_vt:
                try:
                    pkg = velotrace_link.fetch_ride_package(urllib.parse.unquote(m_vt.group(1)))
                except velotrace_link.VeloTraceError as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_GATEWAY)
                    return
                self._send_json({"ok": True, "activity": velotrace_link.summarize_package(pkg)})
                return

            if path == "/api/episodes":
                eps = episode_store.list_episodes()
                for ep in eps:
                    gates = ep.get("gates") or {}
                    ep.setdefault("gate_1", gates.get("gate_1_shotlist", {}).get("status", "pending"))
                    ep.setdefault("gate_2", gates.get("gate_2_preview", {}).get("status", "pending"))
                self._send_json({"episodes": eps})
                return

            if path == "/api/presets":
                self._send_json(
                    {
                        "color": config.load_color_presets(),
                        "audio": config.load_audio_profiles(),
                        "hud": config.load_hud_config(),
                        "hud_themes": hud_renderer.list_hud_themes(),
                        "modes": config.load_video_modes(),
                    }
                )
                return

            if path == "/api/hud/themes":
                self._send_json({"themes": hud_renderer.list_hud_themes()})
                return

            if path == "/api/workflows":
                self._send_json({"workflows": list(workflows.TEMPLATES.values())})
                return

            if path == "/api/modes":
                self._send_json(config.load_video_modes())
                return

            if path == "/api/bgm":
                self._send_json(beat_sync.list_bgm_catalog())
                return

            # /api/episodes/<name>...
            m_ep = re.match(r"^/api/episodes/([^/]+)(/.*)?$", path)
            if m_ep:
                ep_name = urllib.parse.unquote(m_ep.group(1))
                sub = m_ep.group(2) or ""
                if sub in ("", "/"):
                    detail = episode_store.get_episode_detail(ep_name)
                    snap = ORCHESTRATOR.get_agents_snapshot(ep_name, detail=detail)
                    detail["agents"] = snap["agents"]
                    detail["active_run_id"] = snap["active_run_id"]
                    detail["recent_logs"] = snap["logs"]
                    # 兼容补齐遥测 sensors 展示字段与发布包 markdown_rel_path
                    ts = detail.get("telemetry_summary")
                    if isinstance(ts, dict):
                        st = ts.get("summary") or ts
                        if isinstance(st, dict) and "available_fields" in st and "sensors" not in st:
                            st["sensors"] = st["available_fields"]
                    pk = detail.get("publish_kit")
                    if isinstance(pk, dict) and "md_rel_path" in pk and "markdown_rel_path" not in pk:
                        pk["markdown_rel_path"] = pk["md_rel_path"]
                    self._send_json(detail)
                    return
                if sub == "/segment/candidates":
                    self._send_json(segment.get_candidates(ep_name))
                    return
                if sub == "/raw-clip":
                    fname = urllib.parse.parse_qs(parsed.query).get("file", [""])[0]
                    self._serve_file(raw_preview.resolve_raw_clip(ep_name, fname), allow_range=True)
                    return
                if sub == "/telemetry/speed-series":
                    qs = urllib.parse.parse_qs(parsed.query)
                    raw_max = (qs.get("max_points", ["360"])[0] or "360").strip()
                    try:
                        max_pts = max(30, min(1200, int(raw_max)))
                    except ValueError as exc:
                        raise ValueError(f"非法 max_points 参数：{raw_max!r}") from exc
                    series = telemetry.get_telemetry_speed_series(ep_name, max_points=max_pts)
                    self._send_json({"ok": True, **series})
                    return
                if sub == "/shotlist":
                    sl, fn = episode_store.load_shotlist(ep_name)
                    self._send_json({"shotlist": sl, "filename": fn})
                    return
                if sub == "/exports/cleanup-plan":
                    self._send_json(qa_publish.plan_export_cleanup(ep_name))
                    return
                if sub == "/cleanup-plan":
                    plan = qa_publish.plan_work_cleanup(ep_name)
                    for it in plan.get("items", []):
                        it.setdefault("safe", bool(it.get("recommended_safe", True)))
                    plan.setdefault("total_mb", plan.get("reclaimable_mb", 0.0))
                    self._send_json(plan)
                    return
                if sub == "/handoff-prompt":
                    prompt_text = _build_ai_handoff_prompt(ep_name)
                    self._send_json({"ok": True, "episode": ep_name, "prompt": prompt_text})
                    return
                if sub == "/subtitles":
                    ep_dir = episode_store.get_episode_dir(ep_name)
                    if not ep_dir.is_dir():
                        raise FileNotFoundError(f"期次目录不存在：{ep_name}")
                    analysis_dir = ep_dir / "01_analysis"
                    chosen_srt: Optional[Path] = None
                    for cand_name in ("subtitles.srt", "subtitles_timeline.srt", "subtitles_draft.srt"):
                        cand = analysis_dir / cand_name
                        if cand.is_file():
                            chosen_srt = cand
                            break
                    if chosen_srt is not None:
                        content = chosen_srt.read_text(encoding="utf-8-sig", errors="replace")
                        cues = voiceover.parse_srt_file(chosen_srt)
                        self._send_json(
                            {
                                "ok": True,
                                "exists": True,
                                "source": chosen_srt.name,
                                "rel_path": config.safe_rel_path(chosen_srt),
                                "content": content,
                                "cue_count": len(cues),
                            }
                        )
                    else:
                        self._send_json(
                            {
                                "ok": True,
                                "exists": False,
                                "source": None,
                                "rel_path": None,
                                "content": "",
                                "cue_count": 0,
                            }
                        )
                    return

            self._send_json({"error": f"Unknown GET endpoint: {path}"}, HTTPStatus.NOT_FOUND)
        except PermissionError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
        except FileExistsError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.CONFLICT)
        except FileNotFoundError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        is_bridge = path.startswith(_BRIDGE_PREFIX)
        # 桥接写接口另按桥接来源白名单校验（允许 VELOTRACE_URL 的源），其余写接口仍只认本机来源
        allowed = self._check_bridge_origin(path) if is_bridge else self._is_allowed_origin(check_origin=True)
        if not allowed:
            self._send_json({"error": "Forbidden origin or host"}, HTTPStatus.FORBIDDEN)
            return

        try:
            if is_bridge:
                self._handle_bridge_post(path, parsed.query)
                return

            if path == "/api/bgm/upload":
                try:
                    qs = urllib.parse.parse_qs(parsed.query)
                    ctype = (self.headers.get("Content-Type") or "").lower()
                    raw_len = (self.headers.get("Content-Length") or "0").strip()
                    try:
                        length = int(raw_len)
                    except ValueError as exc:
                        raise ValueError(f"非法 Content-Length: {raw_len!r}") from exc
                    if length <= 0:
                        raise ValueError("上传的音频内容为空")
                    max_body = beat_sync.MAX_BGM_UPLOAD_BYTES * (2 if "application/json" in ctype else 1)
                    if length > max_body:
                        raise ValueError(f"音频文件超过大小上限（最大 {beat_sync.MAX_BGM_UPLOAD_BYTES // (1024 * 1024)} MB）")
                    raw_payload = self.rfile.read(length)
                    if "application/json" in ctype:
                        import base64 as _b64

                        jbody = json.loads(raw_payload.decode("utf-8"))
                        up_filename = str(jbody.get("filename") or "").strip()
                        up_title = jbody.get("title")
                        up_artist = jbody.get("artist")
                        up_license = jbody.get("license")
                        b64_str = str(jbody.get("content_base64") or "").strip()
                        raw_bytes = _b64.b64decode(b64_str, validate=True)
                    else:
                        up_filename = (qs.get("filename", [""])[0] or self.headers.get("X-Filename") or "").strip()
                        up_title = (qs.get("title", [""])[0] or "").strip() or None
                        up_artist = (qs.get("artist", [""])[0] or "").strip() or None
                        up_license = (qs.get("license", [""])[0] or "").strip() or None
                        raw_bytes = raw_payload
                    track = beat_sync.import_local_bgm_file(
                        up_filename,
                        raw_bytes,
                        title=up_title,
                        artist=up_artist,
                        license_str=up_license,
                    )
                except Exception:
                    self.close_connection = True
                    raise
                self._send_json({"ok": True, "track": track, "catalog": beat_sync.list_bgm_catalog()}, HTTPStatus.CREATED)
                return

            m_film = re.match(r"^/api/episodes/([^/]+)/velotrace-film$", path)
            if m_film:
                try:
                    # 原始视频流上传（不经 JSON），边读边写盘
                    film_ep = urllib.parse.unquote(m_film.group(1))
                    qs = urllib.parse.parse_qs(parsed.query)
                    raw_len = (self.headers.get("Content-Length") or "0").strip()
                    try:
                        length = int(raw_len)
                    except ValueError as exc:
                        raise ValueError(f"非法 Content-Length: {raw_len!r}") from exc
                    film = velotrace_film.import_film(
                        film_ep,
                        qs.get("filename", [""])[0] or self.headers.get("X-Filename") or "",
                        self.rfile,
                        length,
                    )
                except Exception:
                    self.close_connection = True
                    raise
                ORCHESTRATOR.bus.publish("episode_updated", {"episode": film_ep, "action": "velotrace_film"})
                self._send_json({"ok": True, "velotrace_film": film}, HTTPStatus.CREATED)
                return

            body = self._read_json_body()

            if path == "/api/episodes":
                raw_use_hud = body.get("use_hud", None)
                validated_tel = _validate_telemetry_file(body.get("telemetry_file"))
                ep = episode_store.create_episode(
                    name=str(body.get("name", "")).strip(),
                    workflow=body.get("workflow", "montage"),
                    raw_dir=str(body.get("raw_dir", "")).strip(),
                    telemetry_file=validated_tel,
                    use_hud=(bool(raw_use_hud) if raw_use_hud is not None else None),
                    style_note=str(body.get("style_note", "")).strip(),
                    video_mode=str(body.get("video_mode", "safa_cinema")).strip() or "safa_cinema",
                )
                self._send_json({"ok": True, "episode": ep}, HTTPStatus.CREATED)
                return

            if path == "/api/bgm/analyze":
                safe_name = _validate_bgm_filename(body.get("filename"))
                if not safe_name:
                    raise ValueError("缺少 filename")
                bgm_path = _resolve_safe_path(config.BGM_DIR, safe_name)
                if not bgm_path or not bgm_path.exists():
                    raise FileNotFoundError(f"BGM 不存在: {safe_name}")
                ep_name = body.get("episode_name")
                ep_dir = episode_store.get_episode_dir(ep_name) if ep_name else None
                target_dur = float(body.get("target_duration_sec", 92.0))
                beats = beat_sync.analyze_bgm_beats(
                    bgm_path, target_duration_sec=target_dur, episode_dir=ep_dir, restrict_to_bgm_dir=True
                )
                self._send_json({"ok": True, "beats": beats})
                return

            m_ep = re.match(r"^/api/episodes/([^/]+)(/.*)$", path)
            if m_ep:
                ep_name = urllib.parse.unquote(m_ep.group(1))
                sub = m_ep.group(2)

                if sub == "/segment/select":
                    preview = body.get("preview_only", False)
                    if not isinstance(preview, bool):
                        raise ValueError("preview_only 必须为布尔值")
                    if not preview and ORCHESTRATOR.is_episode_running(ep_name):
                        raise RuntimeError("请等待当前任务完成后再保存新赛段")
                    selection = segment.select_segment(ep_name, body)
                    if not preview:
                        selection = episode_store.get_episode_state(ep_name)["segment"]
                        ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "segment"})
                    self._send_json({"ok": True, "segment": selection})
                    return

                if sub in ("/shotlist/align-beats", "/audio/remux", "/hud/gallery", "/hud/preview") and (
                    episode_store.get_episode_state(ep_name).get("workflow") == "climb"
                ):
                    raise ValueError("请在选赛段时调整片段与配乐，批准后预览赛段 HUD")

                if sub == "/derive/run":
                    res = ORCHESTRATOR.start_run(ep_name, mode="derive", options=body)
                    self._send_json(res, HTTPStatus.ACCEPTED)
                    return

                if sub == "/derive/review":
                    from pipeline.derive import review_derivative

                    reviewed = review_derivative(ep_name, body)
                    ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "derive_review"})
                    self._send_json({"ok": True, "derivatives": reviewed})
                    return

                if sub == "/derive/reveal":
                    from pipeline.derive import package_path

                    target = package_path(ep_name)
                    _open_in_file_manager(target)
                    self._send_json({"ok": True, "abs_dir": str(target)})
                    return

                if sub == "/rename":
                    new_name = str(body.get("new_name") or body.get("name") or "").strip()
                    if not new_name:
                        raise ValueError("缺少新期次名称（new_name）")
                    if ORCHESTRATOR.is_episode_running(ep_name):
                        raise RuntimeError(f"期次 {ep_name} 有在途任务运行中，请先中止或等待完成后再重命名")
                    res = episode_store.rename_episode(ep_name, new_name)
                    ORCHESTRATOR.rename_episode_state(ep_name, res["new_name"])
                    ORCHESTRATOR.bus.publish(
                        "episode_updated",
                        {"episode": res["new_name"], "old_episode": ep_name, "action": "episode_renamed"},
                    )
                    self._send_json({"ok": True, **res})
                    return

                if sub == "/raw-clip/proxy":
                    proxy = raw_preview.ensure_preview_proxy(ep_name, body.get("file"))
                    self._send_json({"ok": True, "rel_path": config.safe_rel_path(proxy)})
                    return

                if sub == "/velotrace-import":
                    try:
                        result = velotrace_link.import_into_episode(ep_name, body.get("activity"))
                    except velotrace_link.VeloTraceError as exc:
                        self._send_json({"error": str(exc)}, HTTPStatus.BAD_GATEWAY)
                        return
                    self._send_json({"ok": True, **result})
                    return

                if sub == "/shotlist/align-beats":
                    bgm_filename = str(body.get("bgm_filename", "")).strip()
                    sl, _ = episode_store.load_shotlist(ep_name)
                    if not sl:
                        raise ValueError("当前期次尚无分镜单，请先运行视觉编导或手动添加镜头")
                    if not bgm_filename:
                        bgm_filename = Path(sl.get("bgm", {}).get("file", "")).name
                    if not bgm_filename:
                        raise ValueError("请指定 BGM 曲目")
                    safe_bgm_name = _validate_bgm_filename(bgm_filename)
                    bgm_path = _resolve_safe_path(config.BGM_DIR, safe_bgm_name or "")
                    if not bgm_path:
                        raise ValueError(f"非法 BGM 路径: {bgm_filename}")
                    ep_dir = episode_store.get_episode_dir(ep_name)
                    target_dur = float(body.get("target_duration_sec", sl.get("actual_total_sec") or 92.0))
                    lock_drop = bool(body.get("lock_climax_to_drop", True))
                    climax_id = body.get("climax_shot_id") or None
                    min_dur_raw = body.get("min_duration_sec")
                    max_dur_raw = body.get("max_duration_sec")
                    min_dur = float(min_dur_raw) if min_dur_raw not in (None, "") else None
                    max_dur = float(max_dur_raw) if max_dur_raw not in (None, "") else None
                    media_inv = config.load_json(ep_dir / "01_analysis" / "media_inventory.json", default=None)
                    beats = beat_sync.analyze_bgm_beats(
                        bgm_path, target_duration_sec=target_dur, episode_dir=ep_dir, restrict_to_bgm_dir=True
                    )
                    aligned = beat_sync.align_shotlist_to_beats(
                        sl,
                        beats,
                        lock_climax_to_drop=lock_drop,
                        climax_shot_id=climax_id,
                        media_inventory=media_inv,
                        min_duration_sec=min_dur,
                        max_duration_sec=max_dur,
                    )
                    saved = episode_store.save_shotlist(ep_name, aligned)
                    self._send_json(
                        {
                            "ok": True,
                            "shotlist": saved["shotlist"],
                            "beats": beats,
                            "drop_lock_report": aligned.get("drop_lock_report"),
                            "duration_bounds_report": aligned.get("duration_bounds_report"),
                            "saved": saved,
                        }
                    )
                    return

                if sub == "/media/curation-scores":
                    curation = inspector.build_clip_curation_scores(ep_name)
                    ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "clip_curation"})
                    self._send_json({"ok": True, "clip_curation": curation})
                    return

                if sub == "/audio/remux":
                    source_export = str(body.get("source_export") or "").strip()
                    if not source_export:
                        raise ValueError("请指定源成片文件名（source_export）")
                    disable_bgm = bool(body.get("disable_bgm", False))
                    bgm_filename_raw = str(body.get("bgm_filename") or "").strip()
                    bgm_filename: str | None = None
                    if not disable_bgm and bgm_filename_raw:
                        safe_name = _validate_bgm_filename(bgm_filename_raw)
                        safe_bgm = _resolve_safe_path(config.BGM_DIR, safe_name or "")
                        if not safe_bgm or not safe_bgm.is_file():
                            raise ValueError(f"非法或不存在的 BGM 曲目: {bgm_filename_raw}")
                        bgm_filename = safe_bgm.name
                    bgm_start_raw = body.get("bgm_start_sec")
                    bgm_start = float(bgm_start_raw) if bgm_start_raw not in (None, "") else None
                    bgm_base_raw = body.get("bgm_base_db")
                    bgm_base = float(bgm_base_raw) if bgm_base_raw not in (None, "") else None
                    bgm_auto_level = bool(body.get("bgm_auto_level", True))
                    remux_res = renderer.remux_episode_audio(
                        ep_name,
                        source_export=source_export,
                        bgm_filename=bgm_filename,
                        bgm_start_sec=bgm_start,
                        bgm_base_db=bgm_base,
                        disable_bgm=disable_bgm,
                        bgm_auto_level=bgm_auto_level,
                    )
                    ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "audio_remux"})
                    self._send_json({"ok": True, "remux": remux_res}, HTTPStatus.CREATED)
                    return

                if sub == "/export/highlights":
                    hl_opts: Dict[str, Any] = {}
                    if isinstance(body.get("shot_ids"), list):
                        hl_opts["shot_ids"] = [str(s) for s in body["shot_ids"]]
                    if body.get("resolution") in ("1920x1080", "1280x720", "2560x1440"):
                        hl_opts["resolution"] = body["resolution"]
                    if body.get("color_preset"):
                        hl_opts["color_preset"] = str(body["color_preset"])
                    res = ORCHESTRATOR.start_run(ep_name, mode="highlights", options=hl_opts)
                    self._send_json(res, HTTPStatus.ACCEPTED)
                    return

                if sub == "/highlights/reveal":
                    # 在访达中显示导出目录，方便在 VeloTrace 的文件选择框里选这些片段（仅限本期 03_export 下的 highlights-vN）
                    name = str(body.get("name") or "")
                    if not re.fullmatch(r"highlights-v\d+", name):
                        raise ValueError("非法高光目录名")
                    target = (episode_store.get_episode_dir(ep_name) / "03_export" / name).resolve()
                    if not target.is_dir():
                        raise FileNotFoundError(f"高光目录不存在：{name}")
                    _open_in_file_manager(target)
                    self._send_json({"ok": True, "abs_dir": str(target)})
                    return

                if sub == "/export/vertical":
                    opts = dict(body or {})
                    if opts.get("custom_hud_mov"):
                        opts["custom_hud_mov"] = _validate_custom_hud_mov(opts["custom_hud_mov"])
                    res = ORCHESTRATOR.start_run(
                        ep_name,
                        mode="vertical",
                        options=opts,
                    )
                    self._send_json(res, HTTPStatus.ACCEPTED)
                    return

                m_gate = re.match(r"^/gates/(gate_1_shotlist|gate_2_preview)$", sub)
                if m_gate:
                    gate_name = m_gate.group(1)
                    gates = episode_store.update_gate_status(
                        ep_name,
                        gate_name=gate_name,
                        status=str(body.get("status", "approved")),
                        comment=str(body.get("comment", "")),
                        version=str(body.get("version", "")),
                    )
                    ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "gate": gate_name})
                    self._send_json({"ok": True, "gates": gates})
                    return

                if sub == "/telemetry/analyze":
                    tele_file = _validate_telemetry_file(body.get("telemetry_file"))
                    if not tele_file:
                        detail = episode_store.get_episode_detail(ep_name)
                        tele_file = _validate_telemetry_file(detail.get("telemetry_file"))
                    if not tele_file:
                        # 不再退回示例 GPX：那会把假数据记成本期遥测并叠进 HUD。联调时可显式填示例路径。
                        raise ValueError(
                            "本期还没有遥测文件：请填写 .fit / .gpx 路径或从 VeloTrace 导入"
                            f"（联调可填 {config.PRESETS_DIR / 'sample_telemetry.gpx'}）"
                        )
                    summary = telemetry.analyze_episode_telemetry(ep_name, tele_file)
                    if isinstance(summary, dict):
                        st_s = summary.get("summary") or summary
                        if isinstance(st_s, dict) and "available_fields" in st_s and "sensors" not in st_s:
                            st_s["sensors"] = st_s["available_fields"]
                    # 记录到期次状态
                    episode_store.update_episode_state(ep_name, lambda st: st.update(telemetry_file=tele_file))
                    self._send_json({"ok": True, "telemetry_summary": summary, "telemetry_file": tele_file})
                    return

                if sub == "/hud/verify-sync":
                    offset_sec = float(body.get("offset_sec", 0.0))
                    events = body.get("events", [])
                    res = telemetry.verify_hud_sync_events(ep_name, offset_sec=offset_sec, events=events)
                    self._send_json({"ok": True, "hud_sync": res})
                    return

                if sub == "/hud/auto-sync-preview":
                    clip_fnames = body.get("clip_filenames")
                    if clip_fnames is not None and not isinstance(clip_fnames, list):
                        raise ValueError("clip_filenames 必须为文件名列表")
                    search_range = float(body.get("search_range_sec", 25.0))
                    max_clips = int(body.get("max_clips", 4))
                    res = telemetry.auto_estimate_hud_offset(
                        ep_name,
                        clip_filenames=clip_fnames,
                        search_range_sec=search_range,
                        max_clips=max_clips,
                    )
                    ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "hud_sync_assist"})
                    self._send_json({"ok": True, "hud_sync_assist": res})
                    return

                if sub == "/hud/preview":
                    st_ep = episode_store.get_episode_state(ep_name)
                    tele_file = _validate_telemetry_file(body.get("telemetry_file"))
                    sample_t = body.get("sample_t_sec")
                    bg_frame = _validate_bg_frame_path(ep_name, body.get("bg_frame_path"))
                    hud_style = body.get("hud_style") or st_ep.get("hud_style") or None
                    hud_scale = (
                        float(body["hud_scale"])
                        if body.get("hud_scale") is not None and body.get("hud_scale") != ""
                        else float(st_ep.get("hud_scale", 1.0) or 1.0)
                    )
                    hud_opacity = (
                        float(body["hud_opacity"])
                        if body.get("hud_opacity") is not None and body.get("hud_opacity") != ""
                        else float(st_ep.get("hud_opacity", 1.0) or 1.0)
                    )
                    res = hud_renderer.render_hud_preview_png(
                        ep_name,
                        telemetry_file=tele_file,
                        sample_t_sec=(float(sample_t) if sample_t is not None and sample_t != "" else None),
                        bg_frame_path=bg_frame,
                        hud_style=hud_style,
                        hud_scale=hud_scale,
                        hud_opacity=hud_opacity,
                    )
                    self._send_json({"ok": True, "preview": res})
                    return

                if sub == "/hud/gallery":
                    st_ep = episode_store.get_episode_state(ep_name)
                    tele_file = _validate_telemetry_file(body.get("telemetry_file"))
                    sample_t = body.get("sample_t_sec")
                    bg_frame = _validate_bg_frame_path(ep_name, body.get("bg_frame_path"))
                    hud_scale = (
                        float(body["hud_scale"])
                        if body.get("hud_scale") is not None and body.get("hud_scale") != ""
                        else float(st_ep.get("hud_scale", 1.0) or 1.0)
                    )
                    hud_opacity = (
                        float(body["hud_opacity"])
                        if body.get("hud_opacity") is not None and body.get("hud_opacity") != ""
                        else float(st_ep.get("hud_opacity", 1.0) or 1.0)
                    )
                    res = hud_renderer.render_hud_theme_gallery(
                        ep_name,
                        telemetry_file=tele_file,
                        sample_t_sec=(float(sample_t) if sample_t is not None and sample_t != "" else None),
                        bg_frame_path=bg_frame,
                        hud_scale=hud_scale,
                        hud_opacity=hud_opacity,
                    )
                    self._send_json({"ok": True, "gallery": res})
                    return

                if sub == "/voiceover/analyze":
                    run_whisper = bool(body.get("run_whisper", False))
                    vo_res = voiceover.analyze_episode_voiceover(ep_name, run_whisper=run_whisper)
                    ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "voiceover_analyze"})
                    self._send_json({"ok": True, "voiceover": vo_res})
                    return

                if sub == "/multicam/sync":
                    mc_res = multicam.analyze_episode_multicam(ep_name)
                    ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "multicam_sync"})
                    self._send_json({"ok": True, "multicam": mc_res})
                    return

                if sub == "/route-intro/preview":
                    st_ep = episode_store.get_episode_state(ep_name)
                    ep_dir = episode_store.get_episode_dir(ep_name)
                    ri_dir = ep_dir / "02_work" / "route_intro"
                    sum_pos = str(body.get("summary_position") or st_ep.get("summary_position") or "outro").strip().lower()
                    intro_dur = float(
                        body["duration_sec"]
                        if body.get("duration_sec") is not None and body.get("duration_sec") != ""
                        else float(st_ep.get("route_intro_sec", 6.5) or 6.5)
                    )
                    use_bm = bool(body.get("use_basemap", True))
                    intro_res = route_intro.render_route_intro_clip(
                        episode_name=ep_name,
                        width=1280,
                        height=720,
                        fps=24,
                        out_mp4=ri_dir / "intro_preview.mp4",
                        duration_sec=intro_dur,
                        title=body.get("title"),
                        subtitle=body.get("subtitle"),
                        use_basemap=use_bm,
                        show_metrics=(sum_pos != "after_intro"),
                    )
                    outro_res = route_intro.render_summary_outro_clip(
                        episode_name=ep_name,
                        width=1280,
                        height=720,
                        fps=24,
                        out_mp4=ri_dir / "outro_preview.mp4",
                        duration_sec=3.75 if sum_pos == "after_intro" else 3.2,
                        use_basemap=use_bm,
                        heading_suffix="RIDE OVERVIEW" if sum_pos == "after_intro" else "RIDE SUMMARY",
                    )
                    ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "route_intro_preview"})
                    self._send_json({"ok": True, "intro": intro_res, "outro": outro_res})
                    return

                if sub == "/agents/run":
                    run_opts = dict(body.get("options") or {})
                    if run_opts.get("telemetry_file"):
                        run_opts["telemetry_file"] = _validate_telemetry_file(run_opts["telemetry_file"])
                    if run_opts.get("custom_hud_mov"):
                        run_opts["custom_hud_mov"] = _validate_custom_hud_mov(run_opts["custom_hud_mov"])
                    if "bgm_filename" in run_opts and run_opts.get("bgm_filename") is not None:
                        validated_bgm = _validate_bgm_filename(run_opts.get("bgm_filename"))
                        if validated_bgm:
                            run_opts["bgm_filename"] = validated_bgm
                        else:
                            run_opts.pop("bgm_filename", None)
                    res = ORCHESTRATOR.start_run(
                        ep_name,
                        mode=str(body.get("mode", "auto_next_gate")),
                        agent_id=body.get("agent_id"),
                        options=run_opts,
                    )
                    self._send_json(res, HTTPStatus.ACCEPTED)
                    return

                if sub == "/agents/cancel":
                    episode_store.get_episode_dir(ep_name)
                    res = ORCHESTRATOR.cancel_run(ep_name)
                    self._send_json({"ok": True, **(res if isinstance(res, dict) else {})})
                    return

                if sub == "/publish-kit":
                    export_fn = body.get("export_filename")
                    kit = qa_publish.generate_publish_kit(ep_name, export_filename=export_fn)
                    if isinstance(kit, dict) and "md_rel_path" in kit and "markdown_rel_path" not in kit:
                        kit["markdown_rel_path"] = kit["md_rel_path"]
                    fcpxml_rel = None
                    if body.get("include_fcpxml", True):
                        fx = qa_publish.export_fcpxml(ep_name)
                        fcpxml_rel = fx.get("rel_path")
                    self._send_json({"ok": True, "publish_kit": kit, "fcpxml_rel_path": fcpxml_rel})
                    return

                if sub == "/covers/custom":
                    raw_ts = body.get("time_sec", 0.0)
                    if raw_ts is None or raw_ts == "":
                        ts_val = 0.0
                    elif isinstance(raw_ts, bool):
                        raise ValueError("time_sec 不能为布尔值")
                    else:
                        ts_val = float(raw_ts)
                        if not math.isfinite(ts_val) or ts_val < 0.0:
                            raise ValueError(f"time_sec 必须为非负有限数值：{raw_ts!r}")
                    cover_res = qa_publish.generate_custom_cover(
                        ep_name,
                        video_filename=body.get("video_filename"),
                        time_sec=ts_val,
                        title=str(body.get("title") or ""),
                        subtitle=str(body.get("subtitle") or ""),
                        show_metrics=bool(body.get("show_metrics", False)),
                    )
                    ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "custom_cover"})
                    self._send_json({"ok": True, "cover": cover_res}, HTTPStatus.CREATED)
                    return

                if sub == "/exports/select-final":
                    sel = qa_publish.select_final(ep_name, body.get("filename"), str(body.get("comment") or ""))
                    ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "select_final"})
                    self._send_json({"ok": True, "selected_final": sel})
                    return

                if sub == "/exports/trash":
                    if body.get("confirm") is not True:
                        raise ValueError("移到废纸篓需要确认（confirm=true）")
                    res = qa_publish.trash_exports(ep_name, body.get("filenames"))
                    ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "trash_exports"})
                    self._send_json({"ok": True, **res})
                    return

                if sub == "/cleanup":
                    targets = body.get("target_names", [])
                    res = qa_publish.execute_work_cleanup(ep_name, target_names=targets)
                    self._send_json({"ok": True, **res})
                    return

            self._send_json({"error": f"Unknown POST endpoint: {path}"}, HTTPStatus.NOT_FOUND)
        except PermissionError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
        except FileExistsError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.CONFLICT)
        except FileNotFoundError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except RuntimeError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.CONFLICT)
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_PUT(self) -> None:
        if not self._is_allowed_origin(check_origin=True):
            self._send_json({"error": "Forbidden origin or host"}, HTTPStatus.FORBIDDEN)
            return

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()

            m_preset = re.match(r"^/api/presets/(color|audio|hud)$", path)
            if m_preset:
                kind = m_preset.group(1)
                if kind == "color":
                    # 强制红线：无论前端传什么都锁定禁用假 ND 与阶跃突加速
                    body.setdefault("policy", {})
                    body["policy"]["digital_nd_allowed"] = False
                    body["policy"]["allow_step_speed_ramp"] = False
                    config.save_color_presets(body)
                elif kind == "audio":
                    config.save_audio_profiles(body)
                elif kind == "hud":
                    config.save_hud_config(body)
                self._send_json({"ok": True})
                return

            m_sl = re.match(r"^/api/episodes/([^/]+)/shotlist$", path)
            if m_sl:
                ep_name = urllib.parse.unquote(m_sl.group(1))
                if episode_store.get_episode_state(ep_name).get("workflow") == "climb":
                    raise ValueError("爬坡挑战的分镜由选段生成，请在选赛段中调整")
                shotlist = body.get("shotlist", body)
                reset_g1 = bool(body.get("reset_gate_1", False)) if isinstance(body, dict) else False
                saved = episode_store.save_shotlist(ep_name, shotlist, reset_gate_1=reset_g1)
                ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "shotlist_saved"})
                self._send_json({"ok": True, **saved, "shotlist": saved["shotlist"]})
                return

            m_mode = re.match(r"^/api/episodes/([^/]+)/mode$", path)
            if m_mode:
                ep_name = urllib.parse.unquote(m_mode.group(1))
                video_mode = str(body.get("video_mode", "")).strip()
                apply_hud = bool(body.get("apply_recommended_hud", False))
                res = episode_store.set_episode_mode(ep_name, video_mode, apply_recommended_hud=apply_hud)
                ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "video_mode": res["video_mode"]})
                self._send_json({"ok": True, **res})
                return

            m_srt = re.match(r"^/api/episodes/([^/]+)/subtitles$", path)
            if m_srt:
                ep_name = urllib.parse.unquote(m_srt.group(1))
                ep_dir = episode_store.get_episode_dir(ep_name)
                if not ep_dir.is_dir():
                    raise FileNotFoundError(f"期次目录不存在：{ep_name}")
                content = body.get("content")
                if not isinstance(content, str):
                    raise ValueError("subtitles content 必须为 UTF-8 字符串")
                normalized = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
                encoded = normalized.encode("utf-8")
                if len(encoded) > MAX_SRT_BYTES:
                    raise ValueError(f"SRT 字幕体积超过上限（最大 {MAX_SRT_BYTES // (1024 * 1024)} MB）")
                ep_state = episode_store.get_episode_state(ep_name)
                raw_dirs = [Path(ep_state["raw_dir"])] if ep_state.get("raw_dir") else None
                srt_path = ep_dir / "01_analysis" / "subtitles.srt"
                config.assert_not_raw_write(srt_path, raw_dirs=raw_dirs)
                srt_path.parent.mkdir(parents=True, exist_ok=True)
                tmp_srt = srt_path.with_name(f".subtitles.{os.getpid()}.{threading.get_ident()}.tmp")
                try:
                    tmp_srt.write_bytes(encoded)
                    os.replace(tmp_srt, srt_path)
                except Exception:
                    try:
                        tmp_srt.unlink(missing_ok=True)
                    except OSError:
                        pass
                    raise
                cues = voiceover.parse_srt_file(srt_path)
                ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "subtitles_saved"})
                self._send_json(
                    {
                        "ok": True,
                        "exists": True,
                        "source": srt_path.name,
                        "rel_path": config.safe_rel_path(srt_path),
                        "cue_count": len(cues),
                        "bytes": len(encoded),
                    }
                )
                return

            m_settings = re.match(r"^/api/episodes/([^/]+)/settings$", path)
            if m_settings:
                ep_name = urllib.parse.unquote(m_settings.group(1))
                kwargs: Dict[str, Any] = {}
                if "raw_dir" in body and body["raw_dir"] is not None:
                    kwargs["raw_dir"] = str(body["raw_dir"])
                if "use_hud" in body and body["use_hud"] is not None:
                    kwargs["use_hud"] = bool(body["use_hud"])
                if "hud_style" in body:
                    raw_style = body["hud_style"]
                    kwargs["hud_style"] = "" if raw_style is None else str(raw_style).strip()
                if "hud_scale" in body and body["hud_scale"] is not None and body["hud_scale"] != "":
                    kwargs["hud_scale"] = float(body["hud_scale"])
                if "hud_opacity" in body and body["hud_opacity"] is not None and body["hud_opacity"] != "":
                    kwargs["hud_opacity"] = float(body["hud_opacity"])
                if "route_intro_sec" in body and body["route_intro_sec"] is not None and body["route_intro_sec"] != "":
                    kwargs["route_intro_sec"] = float(body["route_intro_sec"])
                if "enable_route_intro" in body and body["enable_route_intro"] is not None:
                    kwargs["enable_route_intro"] = bool(body["enable_route_intro"])
                if "summary_position" in body and body["summary_position"] is not None:
                    kwargs["summary_position"] = str(body["summary_position"]).strip().lower()
                if "outro_fade_sec" in body and body["outro_fade_sec"] is not None and body["outro_fade_sec"] != "":
                    kwargs["outro_fade_sec"] = float(body["outro_fade_sec"])
                if "disable_bgm" in body and body["disable_bgm"] is not None:
                    kwargs["disable_bgm"] = bool(body["disable_bgm"])
                if "bgm_start_sec" in body:
                    raw_bs = body["bgm_start_sec"]
                    if raw_bs is None or str(raw_bs).strip() == "":
                        kwargs["bgm_start_sec"] = None
                    else:
                        kwargs["bgm_start_sec"] = float(raw_bs)
                if "freeframe_policy" in body:
                    raw_ff = body["freeframe_policy"]
                    kwargs["freeframe_policy"] = "" if raw_ff is None else str(raw_ff).strip()
                if "burn_subtitles" in body and body["burn_subtitles"] is not None:
                    kwargs["burn_subtitles"] = bool(body["burn_subtitles"])
                if "title_card" in body and body["title_card"] is not None:
                    kwargs["title_card"] = body["title_card"]
                if "intro_source" in body and body["intro_source"] is not None:
                    kwargs["intro_source"] = str(body["intro_source"])
                if "telemetry_file" in body:
                    raw_tel = body["telemetry_file"]
                    if raw_tel is None or str(raw_tel).strip() == "":
                        kwargs["telemetry_file"] = ""
                    else:
                        kwargs["telemetry_file"] = _validate_telemetry_file(raw_tel)
                if "style_note" in body and body["style_note"] is not None:
                    kwargs["style_note"] = str(body["style_note"])
                if "film_position" in body and body["film_position"] is not None:
                    kwargs["film_position"] = str(body["film_position"]).strip().lower()
                if "film_keep_audio" in body and body["film_keep_audio"] is not None:
                    kwargs["film_keep_audio"] = bool(body["film_keep_audio"])
                if "custom_hud_mov" in body:
                    raw_mov = body["custom_hud_mov"]
                    if raw_mov is None or str(raw_mov).strip() == "":
                        kwargs["custom_hud_mov"] = ""
                    else:
                        kwargs["custom_hud_mov"] = _validate_custom_hud_mov(raw_mov)
                if "excluded_clips" in body:
                    raw_excl = body["excluded_clips"]
                    if raw_excl is None:
                        kwargs["excluded_clips"] = []
                    elif isinstance(raw_excl, list):
                        kwargs["excluded_clips"] = [str(x) for x in raw_excl]
                    else:
                        raise ValueError("excluded_clips 必须为字符串列表")
                state = episode_store.update_episode_settings(ep_name, **kwargs)
                ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "settings_updated"})
                self._send_json({"ok": True, "state": state})
                return

            m_mc_ov = re.match(r"^/api/episodes/([^/]+)/multicam/overrides$", path)
            if m_mc_ov:
                ep_name = urllib.parse.unquote(m_mc_ov.group(1))
                overrides = body.get("overrides") if isinstance(body, dict) and "overrides" in body else (
                    body.get("clips") if isinstance(body, dict) and "clips" in body else body
                )
                mc_report = multicam.update_multicam_overrides(ep_name, overrides)
                ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "multicam_overrides"})
                self._send_json({"ok": True, "multicam": mc_report})
                return

            self._send_json({"error": f"Unknown PUT endpoint: {path}"}, HTTPStatus.NOT_FOUND)
        except PermissionError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
        except FileExistsError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.CONFLICT)
        except FileNotFoundError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_DELETE(self) -> None:
        if not self._is_allowed_origin(check_origin=True):
            self._send_json({"error": "Forbidden origin or host"}, HTTPStatus.FORBIDDEN)
            return

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            m_bgm = re.match(r"^/api/bgm/([^/]+)$", path)
            if m_bgm:
                raw_fn = urllib.parse.unquote(m_bgm.group(1))
                safe_fn = _validate_bgm_filename(raw_fn)
                if not safe_fn:
                    raise ValueError("缺少 BGM 文件名")
                res = beat_sync.delete_custom_bgm_file(safe_fn)
                self._send_json({"ok": True, **res, "catalog": beat_sync.list_bgm_catalog()})
                return

            m_ep = re.match(r"^/api/episodes/([^/]+)/?$", path)
            if m_ep:
                ep_name = urllib.parse.unquote(m_ep.group(1))
                if ORCHESTRATOR.is_episode_running(ep_name):
                    raise RuntimeError(f"期次 {ep_name} 有在途任务运行中，请先中止或等待完成后再删除")
                res = episode_store.delete_episode(ep_name)
                ORCHESTRATOR.clear_episode_state(ep_name)
                ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "episode_deleted"})
                self._send_json({"ok": True, **res})
                return

            self._send_json({"error": f"Unknown DELETE endpoint: {path}"}, HTTPStatus.NOT_FOUND)
        except PermissionError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
        except FileExistsError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.CONFLICT)
        except FileNotFoundError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except RuntimeError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.CONFLICT)
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)


def prepare_workspace() -> None:
    """加载数据目录下的 .env，并在数据目录与程序目录分离时补齐预设与曲库。"""
    config.load_env_file(WORKSPACE_ROOT / ".env")
    seeded = config.ensure_workspace()
    if seeded:
        print(f"VeloCut data dir initialised: {WORKSPACE_ROOT} ({len(seeded)} files seeded)", flush=True)


class StudioHTTPServer(ThreadingHTTPServer):
    """桌面版友好 HTTP 服务：后台守护线程 + 关停不阻塞等待长连 SSE，立即唤醒退出。"""

    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True

    def __init__(self, server_address: Tuple[str, int], RequestHandlerClass: Any) -> None:
        self.shutdown_event = threading.Event()
        super().__init__(server_address, RequestHandlerClass)

    def shutdown(self) -> None:
        self.shutdown_event.set()
        ORCHESTRATOR.bus.wake_all()
        super().shutdown()


def create_server(host: str, port: int) -> ThreadingHTTPServer:
    ORCHESTRATOR.bus.reopen()
    return StudioHTTPServer((host, port), StudioRequestHandler)


def main() -> None:
    parser = argparse.ArgumentParser(description="VeloCut Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    prepare_workspace()
    server = create_server(args.host, args.port)
    print(f"VeloCut listening on http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down VeloCut server...", flush=True)
    finally:
        ORCHESTRATOR.bus.close()
        server.server_close()


if __name__ == "__main__":
    main()
