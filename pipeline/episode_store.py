"""期次存储、状态推导（100% 向下兼容首期产物）、分镜读写与闸门审批记录。"""

from __future__ import annotations

import copy
import math
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from pipeline import config, workflows
from pipeline.config import (
    EPISODES_DIR,
    assert_not_raw_write,
    load_json,
    now_iso,
    safe_rel_path,
    save_json,
)

SHOTLIST_CANDIDATE_NAMES: list[str] = [
    "shotlist_active.json",
    "shotlist_compact_v3.json",
    "shotlist_compact_v2.json",
    "shotlist_compact.json",
    "shotlist_draft.json",
    "shotlist.json",
]

VALID_GATE_STATUSES: set[str] = {
    "not_started",
    "pending_review",
    "approved",
    "changes_requested",
    "revision_requested",
    "rejected",
    "pending_user_acceptance",
    "accepted",
}

_LOG_LOCK = threading.Lock()
#: 可重入：update_episode_state 持锁期间内部再调用 save_episode_state。
_STATE_LOCK = threading.RLock()
_UNSET: Any = object()


def get_episode_dir(episode_name: str) -> Path:
    """解析并校验期次目录，严格防止路径穿越。"""
    if not episode_name or not isinstance(episode_name, str):
        raise ValueError("期次名称不能为空")
    cleaned = episode_name.strip()
    if (
        not cleaned
        or cleaned in (".", "..")
        or "/" in cleaned
        or "\\" in cleaned
        or ".." in cleaned
        or "\x00" in cleaned
    ):
        raise ValueError(f"非法期次名称（禁止路径穿越字符）：{episode_name!r}")
    episodes_root = EPISODES_DIR.resolve()
    candidate = (episodes_root / cleaned).resolve()
    if candidate.parent != episodes_root:
        raise ValueError(f"非法期次路径越界：{episode_name!r}")
    return candidate


def _dir_size_mb(path: Path) -> float:
    if not path.is_dir():
        return 0.0
    total = 0
    for item in path.rglob("*"):
        if item.is_file() and not item.name.startswith("."):
            try:
                total += item.stat().st_size
            except OSError:
                continue
    return round(total / (1024 * 1024), 2)


def _file_mtime_iso(path: Path) -> str | None:
    if not path.exists():
        return None
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(
            timespec="seconds"
        )
    except OSError:
        return None


def _infer_legacy_qa_from_log(ep_dir: Path, filename: str, qa_frames: list[dict[str, str]]) -> dict[str, Any] | None:
    """当历史导出缺少 qa_report.json（如首期）时，只读从 PRODUCTION_LOG.md 推导已实测 QA 指标。"""
    log_path = ep_dir / "PRODUCTION_LOG.md"
    if not log_path.is_file() or not qa_frames:
        return None
    try:
        text = log_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    idx = text.find(filename)
    if idx < 0:
        return None
    snippet = text[idx : idx + 1300]
    m_res = re.search(r"(\d{3,4})\s*[x×]\s*(\d{3,4})", snippet)
    m_fps = re.search(r"(\d+(?:\.\d+)?)\s*fps", snippet)
    m_dur = re.search(r"视频(?:时长)?\s*`?(\d+(?:\.\d+)?)s`?", snippet)
    m_diff = re.search(r"偏差\s*`?(\d+(?:\.\d+)?)s`?", snippet)
    m_lufs = re.search(r"(?:综合响度|I:)\s*[\*`]*\s*(-?\d+(?:\.\d+)?)\s*LUFS", snippet)
    m_tp = re.search(r"真峰值\s*[\*`]*\s*(-?\d+(?:\.\d+)?)\s*dBFS", snippet)
    m_br = re.search(r"视频码率\s*`?(\d+(?:\.\d+)?)\s*kbps", snippet)
    if not (m_lufs or m_res):
        return None
    return {
        "inferred_from_log": True,
        "passed": True,
        "video": {
            "width": int(m_res.group(1)) if m_res else (2560 if filename.startswith("final-") else 1280),
            "height": int(m_res.group(2)) if m_res else (1440 if filename.startswith("final-") else 720),
            "fps": float(m_fps.group(1)) if m_fps else 24.0,
            "duration_sec": float(m_dur.group(1)) if m_dur else 92.0,
            "bit_rate_kbps": float(m_br.group(1)) if m_br else None,
        },
        "audio": {"sample_rate": 48000, "channels": 2},
        "av_diff_sec": float(m_diff.group(1)) if m_diff else None,
        "loudness": {
            "integrated_lufs": float(m_lufs.group(1)) if m_lufs else None,
            "true_peak_dbfs": float(m_tp.group(1)) if m_tp else None,
        },
        "qa_frames": qa_frames,
    }


def _list_export_files(ep_dir: Path) -> list[dict[str, Any]]:
    export_dir = ep_dir / "03_export"
    work_dir = ep_dir / "02_work"
    exports: list[dict[str, Any]] = []
    if not export_dir.is_dir():
        return exports

    mp4_files = sorted(
        (p for p in export_dir.iterdir() if p.is_file() and p.suffix.lower() == ".mp4" and not p.name.startswith(".")),
        key=lambda p: p.name,
    )
    for fp in mp4_files:
        stem = fp.stem
        kind = "other"
        version = 0
        m = re.match(r"^(preview|final|vertical)-v(\d+)$", stem)
        if m:
            kind = m.group(1)
            version = int(m.group(2))

        qa_dir_candidates = [
            work_dir / f"qa_{stem.replace('-', '_')}",
            work_dir / f"qa_{stem}",
        ]
        qa_frames: list[dict[str, str]] = []
        qa_report: dict[str, Any] | None = None
        for qa_dir in qa_dir_candidates:
            if qa_dir.is_dir():
                for img in sorted(qa_dir.iterdir(), key=lambda x: x.name):
                    if img.is_file() and img.suffix.lower() in (".jpg", ".jpeg", ".png") and not img.name.startswith("."):
                        qa_frames.append({"name": img.name, "rel_path": safe_rel_path(img)})
                report_path = qa_dir / "qa_report.json"
                if report_path.is_file():
                    qa_report = load_json(report_path, default=None)
                break

        if qa_report is None and qa_frames:
            qa_report = _infer_legacy_qa_from_log(ep_dir, fp.name, qa_frames)

        try:
            size_mb = round(fp.stat().st_size / (1024 * 1024), 2)
        except OSError:
            size_mb = 0.0

        exports.append(
            {
                "filename": fp.name,
                "kind": kind,
                "version": version,
                "size_mb": size_mb,
                "rel_path": safe_rel_path(fp),
                "mtime": _file_mtime_iso(fp),
                "qa_frames": qa_frames,
                "qa_report": qa_report,
            }
        )

    # 按时间演进正序排列（preview-v1..vN -> vertical-v1..vN -> final-v1..vN），确保 final 保持主交付位
    kind_order = {"preview": 0, "vertical": 1, "final": 2, "other": 3}
    exports.sort(key=lambda item: (kind_order.get(item["kind"], 9), item["version"], item["filename"]))
    return exports


def _logged_preview_reviews(text: str) -> dict[str, str]:
    """Read only decisions tied to a named preview, including original hand-written production notes."""
    reviews = {}
    for section in re.split(r"^## ", text, flags=re.M):
        header, _, body = section.partition("\n")
        decision = re.match(r"强制闸门 2（预览验收） — (approved|revision_requested|changes_requested|rejected)（", header)
        if decision:
            match = re.search(r"^- \*\*关联版本\*\*：`((?:preview|vertical)-v\d+\.mp4)`$", body, re.M)
            if match:
                reviews[match.group(1)] = decision.group(1)
            continue
        # In the original log each preview is a bullet, followed by its own indented review.
        for bullet in re.split(r"^- ", body, flags=re.M):
            version = re.match(r"\*\*预览版 v(\d+)\b", bullet)
            if version and re.search(r"^\s+- \*\*用户验收结论\*\*：\*\*已通过\*\*", bullet, re.M):
                reviews[f"preview-v{version.group(1)}.mp4"] = "approved"
    return reviews


def _infer_legacy_episode_state(ep_dir: Path) -> dict[str, Any]:
    """当 episode_state.json 不存在时（如首期 2026-11-21_骑行Vlog），纯只读在内存中推导完整状态。"""
    episode_name = ep_dir.name
    analysis_dir = ep_dir / "01_analysis"
    media_inv = load_json(analysis_dir / "media_inventory.json", default=None)
    telemetry_sum = load_json(analysis_dir / "telemetry_summary.json", default=None)
    shotlist, shotlist_name = load_shotlist(episode_name)
    exports = _list_export_files(ep_dir)

    ep_cfg = (media_inv or {}).get("episode_config", {}) if isinstance(media_inv, dict) else {}
    raw_dir = ep_cfg.get("raw_dir") or (shotlist or {}).get("raw_dir") or str(ep_dir / "00_raw" / "video")
    use_hud = bool(ep_cfg.get("use_hud", (shotlist or {}).get("use_hud", False)))
    style_note = str(ep_cfg.get("style") or (shotlist or {}).get("style") or "")

    telemetry_file: str | None = None
    if isinstance(telemetry_sum, dict) and telemetry_sum.get("source_file"):
        telemetry_file = str(telemetry_sum["source_file"])
    else:
        tel_dir = ep_dir / "00_raw" / "telemetry"
        if tel_dir.is_dir():
            for cand in sorted(tel_dir.iterdir()):
                if cand.is_file() and cand.suffix.lower() in (".fit", ".gpx") and not cand.name.startswith("."):
                    telemetry_file = str(cand)
                    break

    log_path = ep_dir / "PRODUCTION_LOG.md"
    log_text = ""
    if log_path.is_file():
        try:
            log_text = log_path.read_text(encoding="utf-8")
        except OSError:
            log_text = ""

    previews = [e for e in exports if e["kind"] == "preview"]
    finals = [e for e in exports if e["kind"] == "final"]
    latest_preview = previews[-1]["filename"] if previews else ""
    latest_final = finals[-1]["filename"] if finals else ""

    # 推导闸门 1（分镜单）状态
    gate1_status = "not_started"
    gate1_comment = ""
    if re.search(r"闸门\s*1[^\n]*已通过", log_text) or bool(previews):
        gate1_status = "approved"
        gate1_comment = "从既有 PRODUCTION_LOG.md 推导：分镜单已通过审批"
    elif shotlist is not None:
        gate1_status = "pending_review"

    reviews = _logged_preview_reviews(log_text)
    if not latest_preview:
        # A recorded vertical review establishes this workflow. Later versions need their own review.
        verticals = [e["filename"] for e in exports if e["kind"] == "vertical"]
        if any(name in reviews for name in verticals):
            latest_preview = verticals[-1]
    gate2_status = reviews.get(latest_preview, "pending_review" if latest_preview else "not_started")
    gate2_comment = f"制作记录中的预览验收决定：{latest_preview}" if latest_preview in reviews else ""

    # 推导终版状态
    final_status = "not_started"
    if finals:
        if re.search(r"待用户.*?(确认|审看|验收)", log_text):
            final_status = "pending_user_acceptance"
        elif re.search(r"终版.*?已通过|最终验收.*?已通过", log_text):
            final_status = "accepted"
        else:
            final_status = "pending_user_acceptance"

    created_at = (
        _file_mtime_iso(analysis_dir / "media_inventory.json")
        or _file_mtime_iso(log_path)
        or _file_mtime_iso(ep_dir)
        or now_iso()
    )
    updated_at = _file_mtime_iso(log_path) or created_at

    return {
        "schema_version": 1,
        "legacy_inferred": True,
        "name": episode_name,
        "video_mode": "safa_cinema",
        "raw_dir": raw_dir,
        "telemetry_file": telemetry_file,
        "use_hud": use_hud,
        "custom_hud_mov": None,
        "freeframe_policy": None,
        "bgm_start_sec": None,
        "excluded_clips": [],
        "style_note": style_note,
        "created_at": created_at,
        "final_status": final_status,
        "latest_final": latest_final,
        "shotlist_filename": shotlist_name,
        "gates": {
            "gate_1_shotlist": {
                "status": gate1_status,
                "updated_at": updated_at if gate1_status != "not_started" else None,
                "comment": gate1_comment,
            },
            "gate_2_preview": {
                "status": gate2_status,
                "approved_versions": [name for name, status in reviews.items() if status == "approved"],
                "vertical_preview_versions": [name for name in reviews if name.startswith("vertical-")],
                "updated_at": updated_at if gate2_status != "not_started" else None,
                "comment": gate2_comment,
                "version": latest_preview,
            },
        },
        "workflow_runs": [],
    }


_RETURNED_REVIEW = {"changes_requested", "revision_requested", "rejected"}
_PREVIEW_NAME = re.compile(r"(preview|vertical)-v(\d+)\.mp4")


def _latest_review_file(ep_dir: Path, kind: str) -> str:
    candidates = []
    for path in (ep_dir / "03_export").glob(f"{kind}-v*.mp4"):
        match = _PREVIEW_NAME.fullmatch(path.name)
        if match and path.is_file():
            candidates.append((int(match.group(2)), path.name))
    return max(candidates)[1] if candidates else ""


def _restore_preview_approvals(ep_dir: Path, gate: dict[str, Any], video_mode: str) -> None:
    """Recover the reviewed file, never a final or a missing export carried by an old UI."""
    version = gate.get("version") or ""
    usable = bool(_PREVIEW_NAME.fullmatch(version) and (ep_dir / "03_export" / version).is_file())
    history = gate.get("approved_versions")
    if gate.get("review_history_version") == 2 and isinstance(history, list) and (
        usable or (not version and gate.get("status") == "not_started")
    ):
        return
    log_path = ep_dir / "PRODUCTION_LOG.md"
    reviews = _logged_preview_reviews(log_path.read_text(encoding="utf-8", errors="replace")) if log_path.is_file() else {}
    approved = [name for name in history or [] if _PREVIEW_NAME.fullmatch(name) and reviews.get(name) not in _RETURNED_REVIEW]
    approved.extend(name for name, status in reviews.items() if status == "approved")
    verticals = [name for name in reviews if name.startswith("vertical-")]
    if verticals:
        gate["vertical_preview_versions"] = list(dict.fromkeys([*gate.get("vertical_preview_versions", []), *verticals]))
    if not usable:
        kind = "vertical" if video_mode == "vertical_sprint" else "preview"
        version = _latest_review_file(ep_dir, kind)
        status = reviews.get(version, "pending_review" if version else "not_started")
        gate.update(version=version, status=status, comment="", updated_at=None)
    elif gate.get("status") == "approved":
        if reviews and reviews.get(version) != "approved":
            gate.update(status=reviews.get(version, "pending_review"), comment="", updated_at=None)
        else:
            approved.append(version)
    if gate.get("status") in _RETURNED_REVIEW:
        approved = [name for name in approved if name != version]
    gate["approved_versions"] = list(dict.fromkeys(approved))
    gate["review_history_version"] = 2


def get_episode_state(episode_name: str) -> dict[str, Any]:
    """读取期次状态；若尚无 episode_state.json，则只读推导并不写入磁盘。"""
    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")

    state_path = ep_dir / "episode_state.json"
    if state_path.is_file():
        data = load_json(state_path, default={})
        if isinstance(data, dict) and data:
            data.setdefault("workflow", "montage")
            data.setdefault("segment", None)
            data.setdefault("derivatives", {"source_final": "", "items": []})
            data.setdefault("name", episode_name)
            data.setdefault("video_mode", "safa_cinema")
            data.setdefault("raw_dir", str(ep_dir / "00_raw" / "video"))
            data.setdefault("telemetry_file", None)
            data.setdefault("use_hud", False)
            data.setdefault("hud_style", None)
            data.setdefault("hud_scale", 1.0)
            data.setdefault("hud_opacity", 1.0)
            data.setdefault("route_intro_sec", 6.5)
            data.setdefault("enable_route_intro", None)
            data.setdefault("summary_position", "outro")
            data.setdefault("outro_fade_sec", 2.0)
            data.setdefault("disable_bgm", False)
            data.setdefault("bgm_start_sec", None)
            data.setdefault("freeframe_policy", None)
            data.setdefault("burn_subtitles", None)
            data.setdefault("title_card", None)
            data.setdefault("custom_hud_mov", None)
            data.setdefault("excluded_clips", [])
            data.setdefault("style_note", "")
            data.setdefault("created_at", _file_mtime_iso(ep_dir) or now_iso())
            data.setdefault("final_status", "not_started")
            gates = data.setdefault("gates", {})
            gates.setdefault(
                "gate_1_shotlist", {"status": "not_started", "updated_at": None, "comment": ""}
            )
            gates.setdefault(
                "gate_2_preview",
                {"status": "not_started", "updated_at": None, "comment": "", "version": ""},
            )
            _restore_preview_approvals(ep_dir, gates["gate_2_preview"], data["video_mode"])
            data.setdefault("workflow_runs", [])
            return data

    return {"workflow": "montage", "segment": None, "derivatives": {"source_final": "", "items": []}, **_infer_legacy_episode_state(ep_dir)}


def save_episode_state(episode_name: str, state: dict[str, Any]) -> dict[str, Any]:
    """保存 episode_state.json（线程安全）。"""
    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")
    to_save = copy.deepcopy(state)
    to_save["name"] = episode_name
    to_save.pop("legacy_inferred", None)
    to_save["updated_at"] = now_iso()
    raw_dirs = [Path(to_save["raw_dir"])] if to_save.get("raw_dir") else None
    with _STATE_LOCK:
        save_json(ep_dir / "episode_state.json", to_save, raw_dirs=raw_dirs)
    return to_save


def update_episode_state(episode_name: str, mutate: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    """持锁读取最新状态、就地修改并保存，避免长任务用旧快照覆盖期间其它写入。"""
    with _STATE_LOCK:
        state = get_episode_state(episode_name)
        mutate(state)
        return save_episode_state(episode_name, state)


def create_episode(
    name: str,
    raw_dir: str,
    telemetry_file: str | None = None,
    use_hud: bool | None = None,
    style_note: str = "",
    video_mode: str = "safa_cinema",
    workflow: str = "montage",
) -> dict[str, Any]:
    """创建新期次目录、初始化 episode_state.json 与 PRODUCTION_LOG.md（支持 6 大骑行视频模式）。"""
    from pipeline.config import get_video_mode

    template = workflows.get_template(workflow)
    ep_dir = get_episode_dir(name)
    if ep_dir.exists():
        raise FileExistsError(f"期次已存在：{name}")

    for sub in (
        "00_raw/video",
        "00_raw/telemetry",
        "00_raw/audio",
        "01_analysis/contact_sheets",
        "01_analysis/nd_check",
        "02_work/hud_overlay",
        "02_work/hud_sync_check",
        "03_export",
    ):
        (ep_dir / sub).mkdir(parents=True, exist_ok=True)

    if workflow == "climb":
        video_mode, use_hud = "safa_cinema", True
        style_note = style_note or "爬坡挑战 · 全程原速、赛段进度 HUD 与成绩卡"
    mode_meta = get_video_mode(video_mode)
    eff_mode = mode_meta["id"]
    eff_hud = bool(mode_meta.get("default_use_hud", False)) if use_hud is None else bool(use_hud)
    resolved_raw = str(raw_dir).strip() if raw_dir else str(ep_dir / "00_raw" / "video")
    resolved_tel = str(telemetry_file).strip() if telemetry_file else None
    created_ts = now_iso()

    state: dict[str, Any] = {
        "schema_version": 1,
        "name": name,
        "workflow": workflow,
        "segment": None,
        "derivatives": {"source_final": "", "items": []},
        "disable_bgm": workflow == "climb",
        "video_mode": eff_mode,
        "raw_dir": resolved_raw,
        "telemetry_file": resolved_tel,
        "use_hud": eff_hud,
        "custom_hud_mov": None,
        "freeframe_policy": None,
        "bgm_start_sec": None,
        "excluded_clips": [],
        "style_note": style_note.strip() or mode_meta.get("description") or "SAFA Brian 电影速度感（全片 1.0x 原速 + 通透 HDR + 零假 ND）",
        "created_at": created_ts,
        "final_status": "not_started",
        "gates": {
            "gate_1_shotlist": {"status": "not_started", "updated_at": None, "comment": ""},
            "gate_2_preview": {
                "approved_versions": [],
                "review_history_version": 2,
                "status": "not_started",
                "updated_at": None,
                "comment": "",
                "version": "",
            },
        },
        "workflow_runs": [],
    }
    save_episode_state(name, state)

    log_header = (
        f"# {name} 制作记录（PRODUCTION_LOG）\n\n"
        f"- **工作流**：{template['title']}\n"
        f"- **期数**：`{name}`\n"
        f"- **视频模式**：`{mode_meta['id']}`（{mode_meta['name']}）\n"
        f"- **创建时间**：`{created_ts}`\n"
        f"- **原始素材路径（绝对只读）**：`{resolved_raw}`\n"
        f"- **遥测文件**：`{resolved_tel or '无'}`\n"
        f"- **启用 HUD**：`{eff_hud}`\n"
        f"- **风格口径**：{state['style_note']}\n\n"
        "---\n"
    )
    log_path = ep_dir / "PRODUCTION_LOG.md"
    assert_not_raw_write(log_path, raw_dirs=[Path(resolved_raw)])
    log_path.write_text(log_header, encoding="utf-8")
    return state


def set_episode_mode(episode_name: str, video_mode: str, apply_recommended_hud: bool = False) -> dict[str, Any]:
    """切换期次的骑行视频模式（6 大模式自由切换，保留原有分镜与成片版本）。"""
    from pipeline.config import get_video_mode, load_video_modes

    valid_ids = {m["id"] for m in load_video_modes().get("modes", [])}
    if video_mode not in valid_ids:
        raise ValueError(f"不支持的视频模式：{video_mode}（可选：{', '.join(sorted(valid_ids))}）")

    with _STATE_LOCK:  # 读-改-写期间持锁，防止并发写入互相覆盖
        state = get_episode_state(episode_name)
        if state.get("workflow") == "climb":
            raise ValueError("爬坡挑战使用赛段分镜，不支持切换混剪模式")
        prev_mode = state.get("video_mode", "safa_cinema")
        mode_meta = get_video_mode(video_mode)
        state["video_mode"] = mode_meta["id"]
        if apply_recommended_hud:
            state["use_hud"] = bool(mode_meta.get("default_use_hud", False))
        save_episode_state(episode_name, state)
    if prev_mode != mode_meta["id"]:
        append_production_log(
            episode_name,
            f"切换视频模式：`{prev_mode}` -> `{mode_meta['id']}`",
            f"- **新模式**：`{mode_meta['name']}`（`{mode_meta['badge']}`）\n"
            f"- **模式说明**：{mode_meta.get('description', '')}",
        )
    return {
        "video_mode": mode_meta["id"],
        "video_mode_meta": mode_meta,
        "use_hud": bool(state.get("use_hud", False)),
    }


def update_episode_settings(
    episode_name: str,
    *,
    raw_dir: str | None = None,
    use_hud: bool | None = None,
    telemetry_file: str | None = None,
    style_note: str | None = None,
    custom_hud_mov: str | None = None,
    hud_style: str | None = None,
    hud_scale: float | None = None,
    hud_opacity: float | None = None,
    route_intro_sec: float | None = None,
    enable_route_intro: bool | None = None,
    summary_position: str | None = None,
    outro_fade_sec: float | None = None,
    disable_bgm: bool | None = None,
    bgm_start_sec: Any = _UNSET,
    freeframe_policy: Any = _UNSET,
    burn_subtitles: bool | None = None,
    title_card: dict[str, Any] | None = None,
    intro_source: str | None = None,
    film_position: str | None = None,
    film_keep_audio: bool | None = None,
    excluded_clips: list[str] | None = None,
) -> dict[str, Any]:
    """更新期次运行设置（原片目录/风格口径/FreeFrame 策略/BGM 起播点/HUD/开场与收尾/VeloTrace 实况/无 BGM 开关）并落盘。"""
    with _STATE_LOCK:  # 读-改-写期间持锁，防止并发写入互相覆盖
        state = get_episode_state(episode_name)
        if state.get("workflow") == "climb" and (
            use_hud is False or custom_hud_mov or disable_bgm is not None or bgm_start_sec is not _UNSET
        ):
            raise ValueError("爬坡挑战固定启用赛段 HUD，请在选赛段时设置配乐并重新审批")
        prev_hud = bool(state.get("use_hud", False))
        prev_mov = state.get("custom_hud_mov") or None
        log_changes: list[str] = []

        if raw_dir is not None:
            cleaned_raw = str(raw_dir).strip()
            if not cleaned_raw or "\x00" in cleaned_raw:
                raise ValueError("raw_dir 不能为空或包含非法字符")
            new_raw_path = Path(cleaned_raw).expanduser().resolve()
            if not new_raw_path.is_dir():
                raise ValueError(f"原片目录不存在或不是目录：{cleaned_raw}")
            ep_dir_resolved = get_episode_dir(episode_name).resolve()
            if new_raw_path == ep_dir_resolved or (
                ep_dir_resolved in new_raw_path.parents
                and "00_raw" not in new_raw_path.relative_to(ep_dir_resolved).parts
            ):
                raise ValueError(f"原片目录不能指向期次自身目录或分析/导出目录：{cleaned_raw}")
            if new_raw_path in ep_dir_resolved.parents:
                raise ValueError(f"原片目录不能是期次目录的父级目录：{cleaned_raw}")
            prev_raw = str(state.get("raw_dir") or "")
            new_raw_str = str(new_raw_path)
            if new_raw_str != prev_raw:
                log_changes.append(f"- **原始素材目录（只读）**：`{prev_raw or '无'}` -> `{new_raw_str}`")
            state["raw_dir"] = new_raw_str

        if use_hud is not None:
            new_hud = bool(use_hud)
            state["use_hud"] = new_hud
            if new_hud != prev_hud:
                log_changes.append(f"- **启用 HUD**：`{prev_hud}` -> `{new_hud}`")

        if hud_style is not None:
            cleaned_style = str(hud_style).strip() or None
            if cleaned_style != state.get("hud_style"):
                log_changes.append(f"- **HUD 皮肤**：`{state.get('hud_style') or '默认'}` -> `{cleaned_style or '默认'}`")
            state["hud_style"] = cleaned_style

        if hud_scale is not None:
            val_scale = round(max(0.6, min(1.8, float(hud_scale))), 2)
            if val_scale != state.get("hud_scale"):
                log_changes.append(f"- **HUD 缩放**：`{state.get('hud_scale', 1.0)}x` -> `{val_scale}x`")
            state["hud_scale"] = val_scale

        if hud_opacity is not None:
            val_op = round(max(0.2, min(1.0, float(hud_opacity))), 2)
            if val_op != state.get("hud_opacity"):
                log_changes.append(f"- **HUD 不透明度**：`{int(round(float(state.get('hud_opacity', 1.0)) * 100))}%` -> `{int(round(val_op * 100))}%`")
            state["hud_opacity"] = val_op

        if route_intro_sec is not None:
            val_intro = round(max(2.5, min(12.0, float(route_intro_sec))), 2)
            if val_intro != state.get("route_intro_sec"):
                log_changes.append(f"- **轨迹开场时长**：`{state.get('route_intro_sec', 6.5)}s` -> `{val_intro}s`")
            state["route_intro_sec"] = val_intro

        if enable_route_intro is not None:
            val_en_intro = bool(enable_route_intro)
            if val_en_intro != state.get("enable_route_intro"):
                log_changes.append(f"- **启用轨迹开场**：`{state.get('enable_route_intro')}` -> `{val_en_intro}`")
            state["enable_route_intro"] = val_en_intro

        if summary_position is not None:
            pos = str(summary_position).strip().lower()
            if pos not in ("after_intro", "outro", "none"):
                raise ValueError(f"不支持的数据卡位置：{pos}（可选 after_intro / outro / none）")
            if pos != state.get("summary_position"):
                log_changes.append(f"- **数据卡位置**：`{state.get('summary_position', 'outro')}` -> `{pos}`")
            state["summary_position"] = pos

        if outro_fade_sec is not None:
            val_fade = round(max(0.6, min(4.5, float(outro_fade_sec))), 2)
            if val_fade != state.get("outro_fade_sec"):
                log_changes.append(f"- **片尾渐暗时长**：`{state.get('outro_fade_sec', 2.0)}s` -> `{val_fade}s`")
            state["outro_fade_sec"] = val_fade

        if disable_bgm is not None:
            val_no_bgm = bool(disable_bgm)
            if val_no_bgm != bool(state.get("disable_bgm", False)):
                log_changes.append(f"- **纯破风无 BGM 模式**：`{bool(state.get('disable_bgm', False))}` -> `{val_no_bgm}`")
            state["disable_bgm"] = val_no_bgm

        if bgm_start_sec is not _UNSET:
            if bgm_start_sec is None or str(bgm_start_sec).strip() == "":
                if state.get("bgm_start_sec") is not None:
                    log_changes.append(f"- **BGM 起播点**：`{state.get('bgm_start_sec')}s` -> `自动`")
                state["bgm_start_sec"] = None
            else:
                val_bgm_start = round(max(0.0, float(bgm_start_sec)), 3)
                if val_bgm_start != state.get("bgm_start_sec"):
                    log_changes.append(f"- **BGM 起播点**：`{state.get('bgm_start_sec')}` -> `{val_bgm_start}s`")
                state["bgm_start_sec"] = val_bgm_start

        if freeframe_policy is not _UNSET:
            cleaned_ff = str(freeframe_policy).strip().lower() if freeframe_policy is not None else ""
            if cleaned_ff == "":
                new_ff: str | None = None
            elif cleaned_ff in ("continue_flat", "skip_freeframe"):
                new_ff = cleaned_ff
            else:
                raise ValueError(
                    f"不支持的 FreeFrame 处理策略：{freeframe_policy!r}（可选 continue_flat / skip_freeframe / null）"
                )
            if new_ff != state.get("freeframe_policy"):
                ff_label = {
                    None: "默认暂停提醒",
                    "continue_flat": "按标准平面继续编排",
                    "skip_freeframe": "跳过疑似 FreeFrame 片段",
                }
                log_changes.append(
                    f"- **FreeFrame 策略**：`{ff_label.get(state.get('freeframe_policy'), '默认')}` -> `{ff_label[new_ff]}`"
                )
            state["freeframe_policy"] = new_ff

        if burn_subtitles is not None:
            val_sub = bool(burn_subtitles)
            if val_sub != state.get("burn_subtitles"):
                log_changes.append(f"- **压制字幕**：`{state.get('burn_subtitles')}` -> `{val_sub}`")
            state["burn_subtitles"] = val_sub

        if title_card is not None:
            if not isinstance(title_card, dict):
                raise ValueError("title_card 必须为 JSON 对象")
            cleaned_tc = {
                "enabled": bool(title_card.get("enabled", False)),
                "title": str(title_card.get("title") or "").strip(),
                "subtitle": str(title_card.get("subtitle") or "").strip(),
            }
            if cleaned_tc != state.get("title_card"):
                log_changes.append(f"- **极简片头标题**：`enabled={cleaned_tc['enabled']}`")
            state["title_card"] = cleaned_tc

        if telemetry_file is not None:
            state["telemetry_file"] = str(telemetry_file).strip() or None

        if intro_source is not None:
            src = str(intro_source).strip()
            if src not in ("route", "velotrace_film"):
                raise ValueError(f"不支持的开场来源：{src}（可选 route / velotrace_film）")
            if src == "velotrace_film" and not (state.get("velotrace_film") or {}).get("file"):
                raise ValueError("还没有导入 VeloTrace 实况，无法设为开场")
            if src != (state.get("intro_source") or "route"):
                label = {"route": "轨迹开场", "velotrace_film": "VeloTrace 实况"}
                log_changes.append(f"- **开场来源**：`{label[state.get('intro_source') or 'route']}` -> `{label[src]}`")
            state["intro_source"] = src

        if film_position is not None:
            film_pos = str(film_position).strip().lower()
            if film_pos not in ("intro", "outro"):
                raise ValueError(f"不支持的 VeloTrace 实况位置：{film_pos}（可选 intro / outro）")
            if film_pos != (state.get("film_position") or "intro"):
                label = {"intro": "开场", "outro": "片尾"}
                log_changes.append(f"- **VeloTrace 实况位置**：`{label[state.get('film_position') or 'intro']}` -> `{label[film_pos]}`")
            state["film_position"] = film_pos

        if film_keep_audio is not None:
            if not isinstance(film_keep_audio, bool):
                raise ValueError(f"保留实况原声只接受 true / false，收到：{film_keep_audio!r}")
            if film_keep_audio != bool(state.get("film_keep_audio", False)):
                log_changes.append(f"- **保留实况原声**：`{bool(state.get('film_keep_audio', False))}` -> `{film_keep_audio}`")
            state["film_keep_audio"] = film_keep_audio

        if style_note is not None:
            new_style = str(style_note).strip()
            if new_style != str(state.get("style_note") or ""):
                log_changes.append(f"- **风格口径**：{new_style or '（已清空）'}")
            state["style_note"] = new_style

        if custom_hud_mov is not None:
            new_mov = str(custom_hud_mov).strip() or None
            state["custom_hud_mov"] = new_mov
            if new_mov != prev_mov:
                log_changes.append(
                    f"- **自定义透明 HUD 视频**：`{prev_mov or '无'}` -> `{new_mov or '无'}`"
                )

        if excluded_clips is not None:
            if not isinstance(excluded_clips, list):
                raise ValueError("excluded_clips 必须为文件名列表")
            cleaned_excluded = [s for s in dict.fromkeys(str(x or "").strip() for x in excluded_clips) if s]
            prev_excluded = list(state.get("excluded_clips") or [])
            if cleaned_excluded != prev_excluded:
                log_changes.append(
                    f"- **手动屏蔽废片列表**：`{len(prev_excluded)}` 段 -> `{len(cleaned_excluded)}` 段"
                    + (f"（{', '.join(cleaned_excluded[:6])}{' 等' if len(cleaned_excluded) > 6 else ''}）" if cleaned_excluded else "（已清空）")
                )
            state["excluded_clips"] = cleaned_excluded

        saved = save_episode_state(episode_name, state)
    if log_changes:
        append_production_log(
            episode_name,
            "更新期次设置",
            "\n".join(log_changes),
        )
    return saved


def rename_episode(old_name: str, new_name: str) -> dict[str, Any]:
    """原子重命名期次目录并同步 episode_state.json 内部名称（绝不触碰外部 raw_dir）。"""
    old_clean = str(old_name or "").strip()
    new_clean = str(new_name or "").strip()
    if not new_clean or new_clean.startswith("."):
        raise ValueError(f"非法新期次名称：{new_name!r}")
    old_dir = get_episode_dir(old_clean)
    new_dir = get_episode_dir(new_clean)
    if not old_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{old_clean}")
    if new_clean == old_clean:
        raise ValueError("新期次名称与当前名称相同")
    if new_dir.exists() and new_dir.resolve() != old_dir.resolve():
        raise FileExistsError(f"目标期次已存在：{new_clean}")

    with _STATE_LOCK:
        state = get_episode_state(old_clean)
        old_raw = str(state.get("raw_dir") or "").strip()
        # 仅当 raw_dir 指向旧期次内部默认目录时跟随改写；外部原片目录保持原样绝对不动
        if old_raw:
            try:
                rel_raw = Path(old_raw).resolve().relative_to(old_dir.resolve())
                state["raw_dir"] = str((new_dir / rel_raw).resolve())
            except ValueError:
                pass
        old_dir.rename(new_dir)
        state["name"] = new_clean
        saved = save_episode_state(new_clean, state)

        # 若存在活跃分镜单，同步其中的 episode_name 字段
        active_sl = new_dir / "01_analysis" / "shotlist_active.json"
        if active_sl.is_file():
            sl_data = load_json(active_sl, default=None)
            if isinstance(sl_data, dict) and sl_data.get("episode_name") == old_clean:
                sl_data["episode_name"] = new_clean
                raw_dirs = [Path(saved["raw_dir"])] if saved.get("raw_dir") else None
                save_json(active_sl, sl_data, raw_dirs=raw_dirs)

    append_production_log(
        new_clean,
        "重命名期次",
        f"- **原期次名**：`{old_clean}`\n- **新期次名**：`{new_clean}`",
    )
    return {"old_name": old_clean, "new_name": new_clean, "state": saved}


def delete_episode(episode_name: str) -> dict[str, Any]:
    """将期次目录 episodes/<ep> 移至系统废纸篓（可恢复）；严格红线：绝不触碰外部 raw_dir。"""
    from pipeline import qa_publish

    ep_clean = str(episode_name or "").strip()
    ep_dir = get_episode_dir(ep_clean)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{ep_clean}")
    episodes_root = EPISODES_DIR.resolve()
    ep_resolved = ep_dir.resolve()
    if ep_resolved.parent != episodes_root or ep_resolved == episodes_root:
        raise PermissionError(f"安全拦截：期次目录越界，拒绝移入废纸篓：{ep_clean!r}")

    with _STATE_LOCK:
        trash_name = qa_publish.move_path_to_trash(ep_resolved)
    return {
        "deleted": ep_clean,
        "moved_to_trash": True,
        "trash_name": trash_name,
    }


def list_episodes() -> list[dict[str, Any]]:
    """列出工作区全部期次摘要。"""
    from pipeline.config import get_video_mode

    if not EPISODES_DIR.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for entry in sorted(EPISODES_DIR.iterdir(), key=lambda p: p.name, reverse=True):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        try:
            state = get_episode_state(entry.name)
        except (OSError, ValueError):
            continue
        analysis_dir = entry / "01_analysis"
        media_inv = load_json(analysis_dir / "media_inventory.json", default=None)
        ep_cfg = (media_inv or {}).get("episode_config", {}) if isinstance(media_inv, dict) else {}
        clips = (media_inv or {}).get("clips", []) if isinstance(media_inv, dict) else []
        shotlist, shotlist_filename = load_shotlist(entry.name)
        exports = _list_export_files(entry)
        previews = [e for e in exports if e["kind"] == "preview"]
        finals = [e for e in exports if e["kind"] == "final"]
        hud_sync = load_json(analysis_dir / "hud_sync_verified.json", default=None)
        v_mode = str(state.get("video_mode") or "safa_cinema")
        v_meta = get_video_mode(v_mode)

        items.append(
            {
                "name": entry.name,
                "workflow": state.get("workflow", "montage"),
                "video_mode": v_meta["id"],
                "video_mode_short": v_meta.get("short_name", v_meta["id"]),
                "video_mode_badge": v_meta.get("badge", ""),
                "raw_dir": state.get("raw_dir", ""),
                "telemetry_file": state.get("telemetry_file"),
                "use_hud": bool(state.get("use_hud", False)),
                "hud_verified": bool(isinstance(hud_sync, dict) and hud_sync.get("verified")),
                "style_note": state.get("style_note", ""),
                "created_at": state.get("created_at"),
                "clip_count": ep_cfg.get("clip_count", len(clips)),
                "total_duration_sec": ep_cfg.get("total_duration_sec", 0.0),
                "shot_count": len((shotlist or {}).get("shots", [])),
                "shotlist_filename": shotlist_filename,
                "gates": state.get("gates", {}),
                "final_status": state.get("final_status", "not_started"),
                "latest_preview": previews[-1]["filename"] if previews else None,
                "latest_final": finals[-1]["filename"] if finals else None,
                "export_count": len(exports),
            }
        )
    return items


def load_shotlist(episode_name: str) -> tuple[dict[str, Any] | None, str | None]:
    """按优先级加载当期最新有效分镜单 JSON。"""
    ep_dir = get_episode_dir(episode_name)
    analysis_dir = ep_dir / "01_analysis"
    if not analysis_dir.is_dir():
        return None, None
    for fname in SHOTLIST_CANDIDATE_NAMES:
        cand = analysis_dir / fname
        if cand.is_file():
            data = load_json(cand, default=None)
            if isinstance(data, dict):
                return data, fname
    return None, None


def render_shotlist_markdown(shotlist: dict[str, Any]) -> str:
    """将结构化分镜 JSON 渲染为供人类在闸门 1 审批的 Markdown 分镜单。"""
    ep_name = shotlist.get("episode_name", "")
    variant = shotlist.get("variant", "active")
    fps = int(shotlist.get("target_fps", 24) or 24)
    shots = shotlist.get("shots", []) or []
    total_sec = float(shotlist.get("actual_total_sec", 0.0) or 0.0)
    total_frames = sum(int(s.get("n_frames", 0) or 0) for s in shots)
    bgm = shotlist.get("bgm") or {}
    bgm_desc = "未指定"
    if bgm:
        track = bgm.get("track") or Path(str(bgm.get("file", ""))).name
        artist = bgm.get("artist", "")
        lic = bgm.get("license", "")
        bpm = bgm.get("bpm", "")
        grid = bgm.get("strong_beat_interval_sec", "")
        bgm_desc = f"*{track}* — {artist}（{lic}，{bpm} BPM / 强拍 {grid}s）"

    selection = shotlist.get("segment") if variant == "climb" else None
    segment_lines = []
    if selection:
        stats = selection["stats"]
        if not bgm:
            bgm_desc = "纯原声"
        else:
            bgm_desc = f"{track} · {artist} · {lic}（低音量铺底）"
        segment_lines = [
            f"- **{selection['name']}** · 遥测 {selection['start_t']:g}–{selection['end_t']:g} 秒 · "
            f"素材覆盖 {selection['coverage_ratio']:.2%} · 另加片尾成绩卡 3.5 秒",
            f"- 赛段用时 {stats['duration_sec']:g} 秒 · 距离 {stats['distance_km']:g} km · "
            f"爬升 {stats['ascent_m']:g} m · 均坡 {stats['avg_grade_pct']:g}% · "
            f"均速 {stats['avg_speed_kmh']:g} km/h · VAM {stats['vam']:g} m/h"
            + (f" · 平均心率 {stats['avg_hr']:g} bpm" if stats.get("avg_hr") is not None else "")
            + (f" · 平均功率 {stats['avg_power']:g} W" if stats.get("avg_power") is not None else ""),
        ]
    mins = int(total_sec // 60)
    rem = total_sec - mins * 60
    lines = [
        f"# {ep_name} 分镜单（{variant} · 全原速 + 零假 ND + 通透 HDR）",
        "",
        f"- **镜头数**：`{len(shots)}` 镜 | **目标帧率**：`{fps}fps`",
        *segment_lines,
        f"- **{'镜头合计' if selection else '预计成片时长'}**：**`{total_sec:.2f}s`（{mins} 分 {rem:04.1f} 秒，{total_frames} 帧）**",
        f"- **BGM**：{bgm_desc}",
        "- **红线策略**：`speed = 1.0x`（全原速，零阶跃加速）、`digital_nd = false`（彻底禁用后期模拟假 ND 模糊）",
        "",
        "| 镜号 | 幕次 | 源文件 | 入点-出点 (s) | 速度 | 帧数 / 时长 | 时间线 (s) | 拍点误差 | 转场 | 音频组 | 调色 | HUD | 画面内容 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    for s in shots:
        sid = s.get("shot_id", "")
        act = s.get("act", "")
        cid = s.get("clip_id") or s.get("filename", "")
        st = float(s.get("start_sec", 0.0))
        en = float(s.get("end_sec", 0.0))
        spd = float(s.get("speed", 1.0))
        nf = int(s.get("n_frames", round(max(0.0, en - st) * fps)))
        odur = float(s.get("out_dur_sec", nf / fps if fps else 0.0))
        tin = float(s.get("timeline_in_sec", 0.0))
        tout = float(s.get("timeline_out_sec", tin + odur))
        err = s.get("nearest_beat_err_ms")
        err_s = f"{err:+.1f}ms" if isinstance(err, (int, float)) else "-"
        trans = s.get("transition_in", "beat_cut")
        ag = str(s.get("audio_group", "wind") or "wind")
        if s.get("mute"):
            ag = f"{ag}(静音)"
        elif isinstance(s.get("volume_db"), (int, float)) and abs(float(s["volume_db"])) > 1e-4:
            ag = f"{ag}({float(s['volume_db']):+.1f}dB)"
        hud_flag = "开" if s.get("hud_enabled", shotlist.get("use_hud", False)) else "关"
        notes = str(s.get("notes", "")).replace("|", "/")
        lines.append(
            f"| **{sid}** | {act} | `{cid}` | `{st:.2f}–{en:.2f}` | `{spd:.1f}x` | "
            f"{nf}f / {odur:.2f}s | `{tin:.2f}–{tout:.2f}` | `{err_s}` | `{trans}` | `{ag}` | {s.get('color_preset') or '自动'} | {hud_flag} | {notes} |"
        )

    return "\n".join(lines) + "\n"


def save_shotlist(
    episode_name: str,
    shotlist: dict[str, Any],
    recompute_frames: bool = True,
    reset_gate_1: bool = False,
) -> dict[str, Any]:
    """保存 01_analysis/shotlist_active.json 并生成人类可读 shotlist_active.md，不删除旧版本。"""
    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")
    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None

    cleaned = copy.deepcopy(shotlist)
    cleaned["episode_name"] = episode_name
    cleaned.setdefault("variant", "active")
    cleaned.setdefault("raw_dir", state.get("raw_dir", ""))
    cleaned.setdefault("use_hud", bool(state.get("use_hud", False)))
    fps = int(cleaned.get("target_fps", 24) or 24)
    cleaned["target_fps"] = fps

    shots = cleaned.get("shots", [])
    if not isinstance(shots, list):
        raise ValueError("shotlist.shots 必须为列表")

    min_shot_dur_sec = 1 / fps if state.get("workflow") == "climb" else 0.5
    min_shot_frames = max(1, int(round(min_shot_dur_sec * fps)))

    cursor = 0.0
    for idx, s in enumerate(shots):
        # 严格执行红线：禁用假 ND 与阶跃加速
        s["digital_nd"] = False
        s["speed"] = 1.0
        s.setdefault("shot_id", f"C{idx + 1:02d}")
        s.setdefault("transition_in", "fade_in_black_0.5s" if idx == 0 else "beat_cut")
        s.setdefault("audio_group", "wind")
        if "mute" in s:
            s["mute"] = bool(s["mute"])
        if "volume_db" in s and s["volume_db"] is not None and str(s["volume_db"]).strip() != "":
            raw_v = s["volume_db"]
            if isinstance(raw_v, bool):
                raise ValueError(f"镜头 {s.get('shot_id')} 的 volume_db 不能为布尔值")
            try:
                vol_val = float(raw_v)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"镜头 {s.get('shot_id')} 的 volume_db 无效：{raw_v!r}") from exc
            if not math.isfinite(vol_val):
                raise ValueError(f"镜头 {s.get('shot_id')} 的 volume_db 必须为有限数值：{raw_v!r}")
            s["volume_db"] = round(max(-24.0, min(12.0, vol_val)), 1)
        raw_st = s.get("start_sec", 0.0)
        raw_en = s.get("end_sec", None)
        if isinstance(raw_st, bool) or not math.isfinite(float(raw_st)):
            raise ValueError(f"镜头 {s.get('shot_id')} 的 start_sec 必须为有限数值")
        st = max(0.0, float(raw_st))
        if raw_en is None:
            en = st + 4.0
        else:
            if isinstance(raw_en, bool) or not math.isfinite(float(raw_en)):
                raise ValueError(f"镜头 {s.get('shot_id')} 的 end_sec 必须为有限数值")
            en = float(raw_en)
        if en - st < min_shot_dur_sec:
            en = st + min_shot_dur_sec
        st_r = round(st, 3)
        en_r = round(en, 3)
        s["start_sec"] = st_r
        s["end_sec"] = en_r
        existing_nf = int(s.get("n_frames") or 0)
        if recompute_frames:
            if existing_nf <= 0 or abs((en_r - st_r) - (existing_nf / float(fps))) > (0.5 / float(fps)):
                nf = max(min_shot_frames, int(round((en_r - st_r) * fps)))
            else:
                nf = existing_nf
        else:
            nf = existing_nf if existing_nf > 0 else max(min_shot_frames, int(round((en_r - st_r) * fps)))
        s["n_frames"] = nf
        odur = round(nf / float(fps), 6)
        s["out_dur_sec"] = odur

        dissolve_dur = 0.0
        trans = str(s.get("transition_in", "")).lower()
        if idx > 0 and not trans.startswith("fade_in") and any(
            k in trans for k in ("dissolve", "crossfade", "smoothleft", "smoothright", "smoothup", "smoothdown", "fadeblack", "wipeleft", "wiperight")
        ):
            m = re.search(r"([0-9]+(?:\.[0-9]+)?)", trans)
            dissolve_dur = min(0.8, max(0.12, float(m.group(1)) if m else 0.25))

        tin = max(0.0, cursor - dissolve_dur)
        tout = tin + odur
        s["timeline_in_sec"] = round(tin, 4)
        s["timeline_out_sec"] = round(tout, 4)
        cursor = tout

    cleaned["actual_total_sec"] = round(cursor, 3)
    cleaned["updated_at"] = now_iso()

    analysis_dir = ep_dir / "01_analysis"
    analysis_dir.mkdir(parents=True, exist_ok=True)
    json_path = analysis_dir / "shotlist_active.json"
    md_path = analysis_dir / "shotlist_active.md"

    save_json(json_path, cleaned, raw_dirs=raw_dirs)
    assert_not_raw_write(md_path, raw_dirs=raw_dirs)
    md_path.write_text(render_shotlist_markdown(cleaned), encoding="utf-8")

    # 仅当期次已有 episode_state.json 时更新闸门状态，避免无意改写首期只读基线
    if (ep_dir / "episode_state.json").is_file():

        def _mark_gate_1(latest: dict[str, Any]) -> None:
            gates = latest.setdefault("gates", {})
            g1 = gates.setdefault("gate_1_shotlist", {"status": "not_started", "updated_at": None, "comment": ""})
            if reset_gate_1 or g1.get("status") == "not_started":
                g1["status"] = "pending_review"
                g1["updated_at"] = now_iso()
                if reset_gate_1:
                    g1["comment"] = "分镜单已更新，待重新审批"

        update_episode_state(episode_name, _mark_gate_1)

    return {
        "shotlist": cleaned,
        "json_rel_path": safe_rel_path(json_path),
        "md_rel_path": safe_rel_path(md_path),
    }


def append_production_log(episode_name: str, heading: str, body_md: str) -> Path:
    """向期次 PRODUCTION_LOG.md 追加带时间戳的记录段落（线程安全）。"""
    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")
    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    log_path = ep_dir / "PRODUCTION_LOG.md"
    assert_not_raw_write(log_path, raw_dirs=raw_dirs)

    ts = now_iso()
    section = f"\n\n---\n\n## {heading}（{ts}）\n{body_md.strip()}\n"
    with _LOG_LOCK:
        if not log_path.exists():
            log_path.write_text(f"# {episode_name} 制作记录（PRODUCTION_LOG）\n" + section, encoding="utf-8")
        else:
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(section)
    return log_path


def remember_export_version(
    ep_dir: Path, filename: str, *, raw_dirs: list[Path] | None = None, exclusive: bool = False,
) -> None:
    """Keep the allocated number after the MP4 and its disposable stems are cleaned up."""
    if not re.fullmatch(r"(?:preview|final|vertical)-v\d+\.mp4", filename):
        return
    receipt = ep_dir / "01_analysis" / "export_versions" / filename
    assert_not_raw_write(receipt, raw_dirs=raw_dirs)
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.touch(exist_ok=not exclusive)


def reserve_export_path(ep_dir: Path, kind: str, *, raw_dirs: list[Path] | None = None) -> Path:
    """Allocate one immutable export identity across native renders, remuxes and concurrent jobs."""
    if kind not in {"preview", "final", "vertical"}:
        raise ValueError(f"未知导出类型：{kind}")
    exports = ep_dir / "03_export"
    receipts = ep_dir / "01_analysis" / "export_versions"
    work = ep_dir / "02_work"
    names = [p.name for folder in (exports, receipts) for p in folder.glob(f"{kind}-v*.mp4")]
    state = load_json(ep_dir / "episode_state.json", default={}) or {}
    for key in ("export_music", "export_timeline_keys", "export_ambient_sources"):
        names.extend(state.get(key) or {})
    gate = (state.get("gates") or {}).get("gate_2_preview") or {}
    names.extend(gate.get("approved_versions") or [])
    names.extend(gate.get("vertical_preview_versions") or [])
    names.extend([gate.get("version"), state.get("latest_final"), (state.get("selected_final") or {}).get("filename")])
    versions = [int(m[1]) for name in names if name and (m := re.fullmatch(rf"{kind}-v(\d+)\.mp4", name))]
    # Before receipts existed these directories and cleanup logs were the durable version evidence.
    for directory in work.glob(f"*{kind}*"):
        m = re.fullmatch(rf"(?:segments|remux|qa)_{kind}[-_]v(\d+)", directory.name)
        if m:
            versions.append(int(m[1]))
    log = ep_dir / "PRODUCTION_LOG.md"
    if log.is_file():
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("- **已移到废纸篓**："):
                versions.extend(int(v) for v in re.findall(rf"`{kind}-v(\d+)\.mp4`", line))
    version = max(versions, default=0) + 1
    while True:
        filename = f"{kind}-v{version}.mp4"
        try:
            remember_export_version(ep_dir, filename, raw_dirs=raw_dirs, exclusive=True)
        except FileExistsError:
            version += 1
        else:
            return exports / filename


def record_preview_ready(state: dict[str, Any], filename: str) -> None:
    """Keep past approvals attached to their files and submit the new preview for review."""
    gate = state.setdefault("gates", {}).setdefault("gate_2_preview", {})
    approved = gate.setdefault("approved_versions", [])
    previous = gate.get("version")
    if gate.get("status") == "approved" and previous and previous not in approved:
        approved.append(previous)
    if filename.startswith("vertical-"):
        verticals = gate.setdefault("vertical_preview_versions", [])
        for name in (previous, filename):
            if name and name.startswith("vertical-") and name not in verticals:
                verticals.append(name)
    gate.update(version=filename, status="pending_review", updated_at=now_iso(), comment="")


def _legacy_remux_receipt(ep_dir: Path, state: dict[str, Any], filename: str) -> dict[str, Any] | None:
    """Find the most recent producer of this filename in installations without per-export receipts."""
    if not filename:
        return None
    log = ep_dir / "PRODUCTION_LOG.md"
    if log.is_file():
        for section in reversed(re.split(r"^## ", log.read_text(encoding="utf-8", errors="replace"), flags=re.M)):
            header, _, body = section.partition("\n")
            if f"`{filename}`" not in header:
                continue
            if header.startswith(("Phase 4：渲染输出 ", "Phase 5：渲染输出 ", "竖屏 9:16 高光派生 ")):
                return None
            if header.startswith(f"音频无损重封装 `{filename}`（"):
                mix = re.search(r"^- \*\*新音轨配置\*\*：`([^`\n]+)`", body, re.M)
                origin = re.search(r"\*\*环境音来源\*\*：`([^`]+)`", body)
                track = mix[1] if mix else None
                if track in ("纯原声（关闭 BGM）", "未配置 BGM（沿用环境音）"):
                    track = None
                return {"ambient_source": origin[1] if origin else "unknown", "bgm_filename": track}
    last = state.get("last_audio_remux") or {}
    return last if last.get("export_filename") == filename else None


def get_export_ambient_source(ep_dir: Path, state: dict[str, Any], filename: str) -> str | None:
    """Return the producer's dry-audio decision, including an explicitly music-only mix."""
    origin = (state.get("export_ambient_sources") or {}).get(filename)
    if origin is not None:
        return origin
    remux = _legacy_remux_receipt(ep_dir, state, filename)
    return (remux.get("ambient_source") or "unknown") if remux else None


def get_export_music(ep_dir: Path, state: dict[str, Any], filename: str) -> dict[str, Any] | None:
    """An empty record means no added track; None means the export has no known mix record."""
    music = state.get("export_music") or {}
    if filename in music:
        return music[filename]
    last = _legacy_remux_receipt(ep_dir, state, filename)
    if last is None:
        return None
    track = last.get("bgm_filename")
    result = {"file": track, "track": track} if track else {}
    if last.get("ambient_source") not in ("cached_ambient_stem", "verified_source_export_audio", "none"):
        result["inherited_audio"] = True
    return result


def record_export_plan(
    state: dict[str, Any], filename: str, shotlist: dict[str, Any], beats: dict[str, Any],
    bgm_start_sec: float, intro_sec: float,
) -> None:
    """保留每版实际剪辑依据，重选历史成片时不混入后来的分镜或配乐。"""
    if (state.get("gates") or {}).get("gate_1_shotlist", {}).get("status") != "approved":
        return
    state.setdefault("export_plans", {})[filename] = {
        "shotlist": copy.deepcopy(shotlist),
        "beats": {k: v for k, v in beats.items() if k not in ("rms_1s_db", "waveform")},
        "bgm_start_sec": bgm_start_sec,
        "intro_sec": intro_sec,
    }


def record_export_music(
    state: dict[str, Any], filename: str, track_path: Path | None, shotlist_bgm: dict[str, Any],
    *, ambient_source: str = "native",
) -> None:
    """Record music identity and dry audio independently of later edits and deleted stems."""
    music: dict[str, Any] = {}
    if track_path is not None:
        actual = track_path.resolve()
        catalog_path = (config.BGM_DIR / track_path.name).resolve()
        declared = Path(str(shotlist_bgm.get("file") or ""))
        if declared.resolve() == actual or (declared == Path(track_path.name) and actual == catalog_path):
            music.update(shotlist_bgm)
        music["file_source"] = "catalog" if actual == catalog_path else "external"
        music["file"] = track_path.name
        music["track"] = str(music.get("track") or "").strip() or track_path.name
    state.setdefault("export_music", {})[filename] = music
    state.setdefault("export_ambient_sources", {})[filename] = ambient_source


def update_gate_status(
    episode_name: str,
    gate_name: str,
    status: str,
    comment: str = "",
    version: str = "",
) -> dict[str, Any]:
    """更新闸门审批状态至 episode_state.json，并追加正式记录到 PRODUCTION_LOG.md。"""
    if status not in VALID_GATE_STATUSES:
        raise ValueError(f"非法闸门状态 {status!r}，允许值：{sorted(VALID_GATE_STATUSES)}")

    gate_map = {
        "gate_1": "gate_1_shotlist",
        "gate_1_shotlist": "gate_1_shotlist",
        "shotlist": "gate_1_shotlist",
        "gate_2": "gate_2_preview",
        "gate_2_preview": "gate_2_preview",
        "preview": "gate_2_preview",
        "final": "final_acceptance",
        "final_acceptance": "final_acceptance",
    }
    norm_gate = gate_map.get(gate_name)
    if not norm_gate:
        raise ValueError(f"未知闸门名称：{gate_name!r}")

    with _STATE_LOCK:  # 读-改-写期间持锁，防止并发写入互相覆盖
        state = get_episode_state(episode_name)
        ts = now_iso()
        gates = state.setdefault("gates", {})

        if state.get("workflow") == "climb" and norm_gate != "final_acceptance":
            from pipeline.segment import validate_selection
            if norm_gate == "gate_1_shotlist":
                if status == "approved" or status in _RETURNED_REVIEW:
                    if not version or version != (state.get("segment") or {}).get("shotlist_sha256"):
                        raise ValueError("缺少当前赛段分镜版本或分镜已更新，请重新核对后审批")
                if status == "approved":
                    validate_selection(episode_name)
                if status != "approved" and gates["gate_2_preview"].get("status") == "approved":
                    gates["gate_2_preview"]["status"] = "pending_review"
            elif status == "approved" or status in _RETURNED_REVIEW:
                if gates["gate_1_shotlist"]["status"] != "approved":
                    raise ValueError("请先批准本次赛段与入选片段")
                if not version or version != validate_selection(episode_name).get("preview_version"):
                    raise ValueError("请先渲染并审看本次赛段的预览")

        if norm_gate == "final_acceptance":
            state["final_status"] = status
            if version:
                state["latest_final"] = version
            heading = f"终版验收状态更新：{status}"
            body = (
                f"- **目标版本**：`{version or state.get('latest_final') or '未指定'}`\n"
                f"- **验收状态**：`{status}`\n"
                f"- **用户意见**：{comment or '（无补充意见）'}"
            )
        else:
            entry = gates.setdefault(norm_gate, {})
            if norm_gate == "gate_2_preview" and (status == "approved" or status in _RETURNED_REVIEW):
                ep_dir = get_episode_dir(episode_name)
                if not _PREVIEW_NAME.fullmatch(version) or not (ep_dir / "03_export" / version).is_file():
                    raise ValueError("请选取已渲染的预览文件进行审批或退回")
                current = entry.get("version") or _latest_review_file(ep_dir, "preview")
                if not current or current != version:
                    raise ValueError(f"当前待审预览为 {current or '无'}，请刷新并审看对应版本")
            if norm_gate == "gate_2_preview" and version and re.fullmatch(
                r"(preview|vertical)-v[0-9]+\.mp4", entry.get("version") or ""
            ) and version != entry["version"]:
                raise ValueError(f"当前待审预览为 {entry['version']}，请刷新并审看对应版本")
            entry["status"] = status
            entry["updated_at"] = ts
            entry["comment"] = comment
            if norm_gate == "gate_2_preview":
                if version:
                    entry["version"] = version
                reviewed = entry.get("version")
                if reviewed and (status == "approved" or status in _RETURNED_REVIEW):
                    approved = entry.setdefault("approved_versions", [])
                    if status == "approved" and reviewed not in approved:
                        approved.append(reviewed)
                    elif status in _RETURNED_REVIEW and reviewed in approved:
                        approved.remove(reviewed)
                    if reviewed.startswith("vertical-"):
                        verticals = entry.setdefault("vertical_preview_versions", [])
                        if reviewed not in verticals:
                            verticals.append(reviewed)
            label = "强制闸门 1（分镜单审批）" if norm_gate == "gate_1_shotlist" else "强制闸门 2（预览验收）"
            heading = f"{label} — {status}"
            body_lines = [
                f"- **闸门**：`{norm_gate}`",
                f"- **决定状态**：`{status}`",
            ]
            if version:
                body_lines.append(f"- **关联版本**：`{version}`")
            body_lines.append(f"- **审批备注**：{comment or '（无补充意见）'}")
            body = "\n".join(body_lines)

        saved = save_episode_state(episode_name, state)
        # Keep the decision log in the same order as state writes, including concurrent reviews.
        append_production_log(episode_name, heading, body)
    res_gates = copy.deepcopy(saved.get("gates", {}))
    res_gates["final_status"] = saved.get("final_status", "not_started")
    return res_gates


def _summarize_activity_metrics(activity_raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(activity_raw, dict):
        return None
    clips_map = activity_raw.get("clips")
    if not isinstance(clips_map, dict):
        return None
    per_clip: list[dict[str, Any]] = []
    clean_clips: list[str] = []
    static_warning_clips: list[str] = []
    for cid, info in clips_map.items():
        if not isinstance(info, dict):
            continue
        aud_sum = (info.get("audio") or {}).get("summary", {})
        vis_sum = (info.get("visual_motion") or {}).get("summary", {})
        low_motion = vis_sum.get("low_motion_intervals_lt12") or vis_sum.get("static_intervals") or []
        clean_win = int(aud_sum.get("clean_audio_windows", 0) or 0)
        heavy_win = int(aud_sum.get("heavy_wind_windows", 0) or 0)
        win_cnt = int(aud_sum.get("window_count", 0) or 0)
        clean_ratio = round(clean_win / float(win_cnt), 3) if win_cnt > 0 else None
        if clean_win > 0 or (win_cnt > 0 and heavy_win == 0):
            clean_clips.append(str(cid))
        if low_motion:
            static_warning_clips.append(str(cid))
        per_clip.append(
            {
                "clip_id": str(cid),
                "filename": info.get("filename", ""),
                "duration_sec": info.get("duration_sec", 0.0),
                "avg_rms_db": aud_sum.get("avg_rms_db"),
                "avg_low_freq_ratio": aud_sum.get("avg_low_freq_ratio"),
                "heavy_wind_windows": heavy_win,
                "clean_audio_windows": clean_win,
                "window_count": win_cnt,
                "clean_ratio": clean_ratio,
                "mean_visual_diff": vis_sum.get("mean_visual_diff"),
                "max_visual_diff": vis_sum.get("max_visual_diff"),
                "low_motion_count": len(low_motion),
            }
        )
    return {
        "clip_count": len(per_clip),
        "clean_audio_clips": clean_clips,
        "static_warning_clips": static_warning_clips,
        "per_clip": per_clip,
        "per_clip_map": {item["clip_id"]: item for item in per_clip},
    }


def _summarize_beats(beats_raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(beats_raw, dict):
        return None
    beats_list = beats_raw.get("beats") or []
    rms_list = beats_raw.get("rms_1s_db") or []
    return {
        "track": beats_raw.get("track"),
        "artist": beats_raw.get("artist"),
        "file": beats_raw.get("file"),
        "license": beats_raw.get("license"),
        "duration_sec": beats_raw.get("duration_sec"),
        "bpm": beats_raw.get("bpm"),
        "half_time_strong_bpm": beats_raw.get("half_time_strong_bpm"),
        "beat_interval_sec": beats_raw.get("beat_interval_sec"),
        "strong_beat_interval_sec": beats_raw.get("strong_beat_interval_sec"),
        "phase_sec": beats_raw.get("phase_sec"),
        "selected_bgm_start_sec": beats_raw.get("selected_bgm_start_sec"),
        "selected_bgm_duration_sec": beats_raw.get("selected_bgm_duration_sec"),
        "selection_reason": beats_raw.get("selection_reason"),
        "drop_points": beats_raw.get("drop_points", []),
        "breakdowns": beats_raw.get("breakdowns", []),
        "silent_pauses": beats_raw.get("silent_pauses", []),
        "natural_outro_sec": beats_raw.get("natural_outro_sec"),
        "beat_count": len(beats_list),
        "rms_1s_db": rms_list[:360],
    }


def get_episode_detail(episode_name: str) -> dict[str, Any]:
    """返回前端工作台所需的全量只读聚合对象。"""
    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")

    state = get_episode_state(episode_name)
    analysis_dir = ep_dir / "01_analysis"
    work_dir = ep_dir / "02_work"
    export_dir = ep_dir / "03_export"

    media_inventory = load_json(analysis_dir / "media_inventory.json", default=None)
    activity_raw = load_json(analysis_dir / "activity_metrics.json", default=None)
    clip_curation = load_json(analysis_dir / "clip_curation.json", default=None)
    telemetry_summary = load_json(analysis_dir / "telemetry_summary.json", default=None)
    hud_sync = load_json(analysis_dir / "hud_sync_verified.json", default=None)
    if state.get("workflow") == "climb" and hud_sync:
        from pipeline.telemetry import climb_source_id
        points = load_json(analysis_dir / "telemetry_points.json", default={})
        try:
            current = climb_source_id(state, points or {}, media_inventory or {})
        except (ValueError, OSError):
            current = None
        if not current or current != hud_sync.get("source_id") or len(hud_sync.get("events") or []) < 2:
            hud_sync = None
    hud_sync_assist = load_json(analysis_dir / "hud_sync_assist.json", default=None)
    beats_raw = load_json(analysis_dir / "beats.json", default=None)
    shotlist, shotlist_filename = load_shotlist(episode_name)

    contact_sheets: list[dict[str, str]] = []
    cs_dir = analysis_dir / "contact_sheets"
    if cs_dir.is_dir():
        for img in sorted(cs_dir.iterdir(), key=lambda x: x.name):
            if img.is_file() and img.suffix.lower() in (".jpg", ".jpeg", ".png") and not img.name.startswith("."):
                contact_sheets.append({"name": img.name, "rel_path": safe_rel_path(img)})

    nd_check_frames: list[dict[str, str]] = []
    nd_dir = analysis_dir / "nd_check"
    if nd_dir.is_dir():
        for img in sorted(nd_dir.iterdir(), key=lambda x: x.name):
            if img.is_file() and img.suffix.lower() in (".jpg", ".jpeg", ".png") and not img.name.startswith("."):
                nd_check_frames.append({"name": img.name, "rel_path": safe_rel_path(img)})

    exports = _list_export_files(ep_dir)

    fcpxml_files: list[dict[str, str]] = []
    if export_dir.is_dir():
        for fcp in sorted(export_dir.glob("*.fcpxml"), key=lambda x: x.name, reverse=True):
            fcpxml_files.append({"name": fcp.name, "rel_path": safe_rel_path(fcp)})

    custom_covers: list[dict[str, Any]] = []
    covers_dir = export_dir / "covers"
    if covers_dir.is_dir():
        cov_entries: list[tuple[int, Path]] = []
        for cov in covers_dir.iterdir():
            if not cov.is_file() or cov.name.startswith("."):
                continue
            m_cov = re.fullmatch(r"custom_cover-v(\d+)\.(?:jpg|jpeg|png)", cov.name, re.IGNORECASE)
            if m_cov:
                cov_entries.append((int(m_cov.group(1)), cov))
        cov_entries.sort(key=lambda pair: pair[0], reverse=True)
        for ver_num, cov_path in cov_entries:
            custom_covers.append(
                {
                    "name": cov_path.name,
                    "version": ver_num,
                    "rel_path": safe_rel_path(cov_path),
                    "mtime": _file_mtime_iso(cov_path),
                }
            )

    publish_kit = load_json(export_dir / "publish_kit.json", default=None)
    if isinstance(publish_kit, dict):
        kit_md_file = export_dir / "publish_kit.md"
        if kit_md_file.is_file():
            try:
                publish_kit["markdown_content"] = kit_md_file.read_text(encoding="utf-8")
            except OSError:
                pass

    highlight_exports: list[dict[str, Any]] = []
    if export_dir.is_dir():
        for hdir in export_dir.glob("highlights-v*"):
            if not hdir.name[len("highlights-v") :].isdigit():
                continue
            manifest = load_json(hdir / "highlights.json", default=None) if hdir.is_dir() else None
            if not isinstance(manifest, dict):
                continue
            highlight_exports.append(
                {
                    "name": hdir.name,
                    "abs_dir": str(hdir.resolve()),
                    "count": len(manifest.get("clips") or []),
                    "skipped": manifest.get("skipped") or [],
                    "offset_sec": manifest.get("offset_sec"),
                    "offset_verified": bool(manifest.get("offset_verified")),
                    "resolution": manifest.get("resolution"),
                    "exported_at": manifest.get("exported_at"),
                }
            )
        highlight_exports.sort(key=lambda h: int(h["name"][len("highlights-v") :]), reverse=True)

    log_path = ep_dir / "PRODUCTION_LOG.md"
    production_log_md = ""
    if log_path.is_file():
        try:
            production_log_md = log_path.read_text(encoding="utf-8")
        except OSError:
            production_log_md = ""

    workflow_runs_disk = load_json(analysis_dir / "workflow_runs.json", default=None)
    workflow_runs = (
        workflow_runs_disk
        if isinstance(workflow_runs_disk, list)
        else state.get("workflow_runs", [])
    )

    from pipeline.config import get_video_mode
    from pipeline.derive import get_derivatives

    video_mode = str(state.get("video_mode") or "safa_cinema")
    video_mode_meta = get_video_mode(video_mode)
    voiceover_analysis = load_json(analysis_dir / "voiceover_analysis.json", default=None)
    multicam_sync = load_json(analysis_dir / "multicam_sync.json", default=None)

    subtitles_rel_path: str | None = None
    for s_cand in (analysis_dir / "subtitles.srt", analysis_dir / "subtitles_draft.srt"):
        if s_cand.is_file():
            subtitles_rel_path = safe_rel_path(s_cand)
            break

    route_intro_dir = work_dir / "route_intro"
    route_intro_preview: dict[str, str] | None = None
    if route_intro_dir.is_dir():
        intro_png = route_intro_dir / "intro_preview.png"
        outro_png = route_intro_dir / "outro_preview.png"
        intro_mp4 = route_intro_dir / "intro_preview.mp4"
        if intro_png.is_file() or outro_png.is_file() or intro_mp4.is_file():
            route_intro_preview = {
                "intro_png_rel": safe_rel_path(intro_png) if intro_png.is_file() else "",
                "outro_png_rel": safe_rel_path(outro_png) if outro_png.is_file() else "",
                "intro_mp4_rel": safe_rel_path(intro_mp4) if intro_mp4.is_file() else "",
            }

    velotrace_info = copy.deepcopy(state.get("velotrace")) if isinstance(state.get("velotrace"), dict) else None
    if velotrace_info is not None:
        from pipeline import velotrace_link

        live_url = velotrace_link.resolve_live_web_url(velotrace_info)
        if live_url:
            velotrace_info["web_url"] = live_url

    return {
        "name": episode_name,
        "workflow": state.get("workflow", "montage"),
        "video_mode": video_mode_meta["id"],
        "video_mode_meta": video_mode_meta,
        "raw_dir": state.get("raw_dir", ""),
        "telemetry_file": state.get("telemetry_file"),
        "velotrace": velotrace_info,
        "velotrace_film": state.get("velotrace_film") or None,
        "intro_source": state.get("intro_source") or "route",
        "film_position": state.get("film_position") or "intro",
        "film_keep_audio": bool(state.get("film_keep_audio", False)),
        "selected_final": state.get("selected_final") or None,
        "derivatives": get_derivatives(episode_name, state),
        "segment": state.get("segment"),
        "use_hud": bool(state.get("use_hud", False)),
        "hud_style": state.get("hud_style") or None,
        "hud_scale": float(state.get("hud_scale", 1.0) or 1.0),
        "hud_opacity": float(state.get("hud_opacity", 1.0) or 1.0),
        "route_intro_sec": float(state.get("route_intro_sec", 6.5) or 6.5),
        "enable_route_intro": state.get("enable_route_intro"),
        "summary_position": str(state.get("summary_position") or "outro"),
        "outro_fade_sec": float(state.get("outro_fade_sec", 2.0) or 2.0),
        "disable_bgm": bool(state.get("disable_bgm", False)),
        "bgm_start_sec": state.get("bgm_start_sec"),
        "freeframe_policy": state.get("freeframe_policy") or None,
        "burn_subtitles": state.get("burn_subtitles"),
        "title_card": state.get("title_card") or None,
        "custom_hud_mov": state.get("custom_hud_mov") or None,
        "excluded_clips": list(state.get("excluded_clips") or []),
        "last_render_cache_stats": state.get("last_render_cache_stats") or None,
        "style_note": state.get("style_note", ""),
        "created_at": state.get("created_at"),
        "final_status": state.get("final_status", "not_started"),
        "gates": state.get(
            "gates",
            {
                "gate_1_shotlist": {"status": "not_started", "updated_at": None, "comment": ""},
                "gate_2_preview": {
                    "status": "not_started",
                    "updated_at": None,
                    "comment": "",
                    "version": "",
                },
            },
        ),
        "media_inventory": media_inventory,
        "activity_summary": _summarize_activity_metrics(activity_raw),
        "clip_curation": clip_curation,
        "telemetry_summary": telemetry_summary,
        "hud_sync": hud_sync,
        "hud_sync_assist": hud_sync_assist,
        "last_audio_remux": state.get("last_audio_remux"),
        "highlight_exports": highlight_exports,
        "voiceover_analysis": voiceover_analysis,
        "multicam_sync": multicam_sync,
        "subtitles_rel_path": subtitles_rel_path,
        "route_intro_preview": route_intro_preview,
        "contact_sheets": contact_sheets,
        "nd_check_frames": nd_check_frames,
        "shotlist": shotlist,
        "shotlist_filename": shotlist_filename,
        "beats_summary": _summarize_beats(beats_raw),
        "exports": exports,
        "custom_covers": custom_covers,
        "fcpxml_files": fcpxml_files,
        "publish_kit": publish_kit,
        "production_log_md": production_log_md,
        "disk_usage": {
            "analysis_mb": _dir_size_mb(analysis_dir),
            "work_mb": _dir_size_mb(work_dir),
            "export_mb": _dir_size_mb(export_dir),
        },
        "workflow_runs": workflow_runs,
    }
