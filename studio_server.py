#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import queue
import re
import sys
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

WORKSPACE_ROOT = Path(__file__).resolve().parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from pipeline import beat_sync, config, episode_store, hud_renderer, multicam, qa_publish, route_intro, telemetry, voiceover
from pipeline.orchestrator import ORCHESTRATOR


def _build_ai_handoff_prompt(ep_name: str) -> str:
    """生成可直接粘贴进任意 AI 对话（Antigravity / Claude / ChatGPT / Cursor）的编导交接包。"""
    detail = episode_store.get_episode_detail(ep_name)
    mode_meta = detail.get("video_mode_meta") or config.get_video_mode(detail.get("video_mode"))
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
            "",
            "## 4. 本次请帮我完成",
            "- 查看上述接触表与当前分镜单，指出需要删减的平淡/遮挡/卡顿镜头，并给出优化后的起止秒数与高潮撞 Drop 方案；",
            "- 如需直接落盘，请更新 `episodes/" + ep_name + "/01_analysis/shotlist_active.json` 并提示我在 SAFA Studio 前端刷新审片或一键渲染。",
        ]
    )
    return "\n".join(lines)

WEB_DIR = WORKSPACE_ROOT / "web"

mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("video/quicktime", ".mov")
mimetypes.add_type("audio/mpeg", ".mp3")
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


class StudioRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        # 保持控制台简洁，仅记录关键错误或 API 请求
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(format, *args)

    def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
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
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        q = ORCHESTRATOR.bus.subscribe()
        try:
            # 发送初始握手快照
            hello = json.dumps({"status": "connected", "ts": config.WORKSPACE_ROOT.name}, ensure_ascii=False)
            self.wfile.write(f"event: snapshot\ndata: {hello}\n\n".encode("utf-8"))
            self.wfile.flush()
            while True:
                try:
                    msg = q.get(timeout=15.0)
                    ev = msg["event"]
                    data = json.dumps(msg["data"], ensure_ascii=False)
                    self.wfile.write(f"event: {ev}\ndata: {data}\n\n".encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            ORCHESTRATOR.bus.unsubscribe(q)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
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
                target = _resolve_safe_path(WORKSPACE_ROOT, rel)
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
                    snap = ORCHESTRATOR.get_agents_snapshot(ep_name)
                    detail["agents"] = snap["agents"]
                    detail["active_run_id"] = snap["active_run_id"]
                    detail["recent_logs"] = snap["logs"]
                    ep_st = episode_store.get_episode_state(ep_name)
                    if ep_st.get("last_render_cache_stats"):
                        detail["last_render_cache_stats"] = ep_st["last_render_cache_stats"]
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
                if sub == "/shotlist":
                    sl, fn = episode_store.load_shotlist(ep_name)
                    self._send_json({"shotlist": sl, "filename": fn})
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

            self._send_json({"error": f"Unknown GET endpoint: {path}"}, HTTPStatus.NOT_FOUND)
        except FileNotFoundError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()

            if path == "/api/episodes":
                raw_use_hud = body.get("use_hud", None)
                ep = episode_store.create_episode(
                    name=str(body.get("name", "")).strip(),
                    raw_dir=str(body.get("raw_dir", "")).strip(),
                    telemetry_file=(str(body.get("telemetry_file", "")).strip() or None),
                    use_hud=(bool(raw_use_hud) if raw_use_hud is not None else None),
                    style_note=str(body.get("style_note", "")).strip(),
                    video_mode=str(body.get("video_mode", "safa_cinema")).strip() or "safa_cinema",
                )
                self._send_json({"ok": True, "episode": ep}, HTTPStatus.CREATED)
                return

            if path == "/api/bgm/analyze":
                filename = str(body.get("filename", "")).strip()
                if not filename:
                    raise ValueError("缺少 filename")
                bgm_path = (config.BGM_DIR / filename).resolve()
                if not bgm_path.exists():
                    raise FileNotFoundError(f"BGM 不存在: {filename}")
                ep_name = body.get("episode_name")
                ep_dir = episode_store.get_episode_dir(ep_name) if ep_name else None
                target_dur = float(body.get("target_duration_sec", 92.0))
                beats = beat_sync.analyze_bgm_beats(bgm_path, target_duration_sec=target_dur, episode_dir=ep_dir)
                self._send_json({"ok": True, "beats": beats})
                return

            m_ep = re.match(r"^/api/episodes/([^/]+)(/.*)$", path)
            if m_ep:
                ep_name = urllib.parse.unquote(m_ep.group(1))
                sub = m_ep.group(2)

                if sub == "/shotlist/align-beats":
                    bgm_filename = str(body.get("bgm_filename", "")).strip()
                    sl, _ = episode_store.load_shotlist(ep_name)
                    if not sl:
                        raise ValueError("当前期次尚无分镜单，请先运行视觉编导或手动添加镜头")
                    if not bgm_filename:
                        bgm_filename = Path(sl.get("bgm", {}).get("file", "")).name
                    if not bgm_filename:
                        raise ValueError("请指定 BGM 曲目")
                    bgm_path = config.BGM_DIR / bgm_filename
                    ep_dir = episode_store.get_episode_dir(ep_name)
                    target_dur = float(body.get("target_duration_sec", sl.get("actual_total_sec") or 92.0))
                    lock_drop = bool(body.get("lock_climax_to_drop", True))
                    climax_id = body.get("climax_shot_id") or None
                    media_inv = config.load_json(ep_dir / "01_analysis" / "media_inventory.json", default=None)
                    beats = beat_sync.analyze_bgm_beats(bgm_path, target_duration_sec=target_dur, episode_dir=ep_dir)
                    aligned = beat_sync.align_shotlist_to_beats(
                        sl,
                        beats,
                        lock_climax_to_drop=lock_drop,
                        climax_shot_id=climax_id,
                        media_inventory=media_inv,
                    )
                    saved = episode_store.save_shotlist(ep_name, aligned)
                    self._send_json(
                        {
                            "ok": True,
                            "shotlist": aligned,
                            "beats": beats,
                            "drop_lock_report": aligned.get("drop_lock_report"),
                            "saved": saved,
                        }
                    )
                    return

                if sub == "/export/vertical":
                    res = ORCHESTRATOR.start_run(
                        ep_name,
                        mode="vertical",
                        options=body or {},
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
                    tele_file = str(body.get("telemetry_file", "")).strip()
                    if not tele_file:
                        detail = episode_store.get_episode_detail(ep_name)
                        tele_file = detail.get("telemetry_file") or str(config.PRESETS_DIR / "sample_telemetry.gpx")
                    summary = telemetry.analyze_episode_telemetry(ep_name, tele_file)
                    if isinstance(summary, dict):
                        st_s = summary.get("summary") or summary
                        if isinstance(st_s, dict) and "available_fields" in st_s and "sensors" not in st_s:
                            st_s["sensors"] = st_s["available_fields"]
                    # 记录到期次状态
                    st = episode_store.get_episode_state(ep_name)
                    st["telemetry_file"] = tele_file
                    episode_store.save_episode_state(ep_name, st)
                    self._send_json({"ok": True, "telemetry_summary": summary, "telemetry_file": tele_file})
                    return

                if sub == "/hud/verify-sync":
                    offset_sec = float(body.get("offset_sec", 0.0))
                    events = body.get("events", [])
                    res = telemetry.verify_hud_sync_events(ep_name, offset_sec=offset_sec, events=events)
                    self._send_json({"ok": True, "hud_sync": res})
                    return

                if sub == "/hud/preview":
                    tele_file = body.get("telemetry_file")
                    sample_t = body.get("sample_t_sec")
                    bg_frame = body.get("bg_frame_path")
                    hud_style = body.get("hud_style") or None
                    res = hud_renderer.render_hud_preview_png(
                        ep_name,
                        telemetry_file=tele_file,
                        sample_t_sec=(float(sample_t) if sample_t is not None and sample_t != "" else None),
                        bg_frame_path=bg_frame,
                        hud_style=hud_style,
                    )
                    self._send_json({"ok": True, "preview": res})
                    return

                if sub == "/hud/gallery":
                    tele_file = body.get("telemetry_file")
                    sample_t = body.get("sample_t_sec")
                    bg_frame = body.get("bg_frame_path")
                    res = hud_renderer.render_hud_theme_gallery(
                        ep_name,
                        telemetry_file=tele_file,
                        sample_t_sec=(float(sample_t) if sample_t is not None and sample_t != "" else None),
                        bg_frame_path=bg_frame,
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
                    ep_dir = episode_store.get_episode_dir(ep_name)
                    ri_dir = ep_dir / "02_work" / "route_intro"
                    intro_res = route_intro.render_route_intro_clip(
                        episode_name=ep_name,
                        width=1280,
                        height=720,
                        fps=24,
                        out_mp4=ri_dir / "intro_preview.mp4",
                        duration_sec=float(body.get("duration_sec", 4.0)),
                        title=body.get("title"),
                        subtitle=body.get("subtitle"),
                    )
                    outro_res = route_intro.render_summary_outro_clip(
                        episode_name=ep_name,
                        width=1280,
                        height=720,
                        fps=24,
                        out_mp4=ri_dir / "outro_preview.mp4",
                        duration_sec=3.2,
                    )
                    ORCHESTRATOR.bus.publish("episode_updated", {"episode": ep_name, "action": "route_intro_preview"})
                    self._send_json({"ok": True, "intro": intro_res, "outro": outro_res})
                    return

                if sub == "/agents/run":
                    res = ORCHESTRATOR.start_run(
                        ep_name,
                        mode=str(body.get("mode", "auto_next_gate")),
                        agent_id=body.get("agent_id"),
                        options=body.get("options") or {},
                    )
                    self._send_json(res, HTTPStatus.ACCEPTED)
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

                if sub == "/cleanup":
                    targets = body.get("target_names", [])
                    res = qa_publish.execute_work_cleanup(ep_name, target_names=targets)
                    self._send_json({"ok": True, **res})
                    return

            self._send_json({"error": f"Unknown POST endpoint: {path}"}, HTTPStatus.NOT_FOUND)
        except FileNotFoundError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except RuntimeError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.CONFLICT)
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_PUT(self) -> None:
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
                shotlist = body.get("shotlist", body)
                saved = episode_store.save_shotlist(ep_name, shotlist)
                self._send_json({"ok": True, "shotlist": shotlist, **saved})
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

            self._send_json({"error": f"Unknown PUT endpoint: {path}"}, HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)


def main() -> None:
    parser = argparse.ArgumentParser(description="SAFA Cycling Vlog Studio Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), StudioRequestHandler)
    print(f"SAFA Cycling Vlog Studio listening on http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down SAFA Studio server...", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
