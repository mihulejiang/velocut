"""按经过校时的拍摄区间组片。范围、用时与统计都基于遥测，覆盖率基于区间并集。"""

from __future__ import annotations

import hashlib
import json
import math
from bisect import bisect_right
from pathlib import Path
from typing import Any

import numpy as np

from pipeline import beat_sync, config, episode_store, telemetry


def _inputs(name: str, state: dict[str, Any]) -> tuple[list, list, dict]:
    if state.get("workflow") != "climb":
        raise ValueError("仅爬坡挑战可选赛段")
    if not state.get("telemetry_file"):
        raise ValueError("请在体检与校时关联 .fit / .gpx 遥测文件")
    analysis = episode_store.get_episode_dir(name) / "01_analysis"
    cache = config.load_json(analysis / "telemetry_points.json", default={}) or {}
    inventory = config.load_json(analysis / "media_inventory.json", default={}) or {}
    sync = config.load_json(analysis / "hud_sync_verified.json", default={}) or {}
    source_id = telemetry.climb_source_id(state, cache, inventory)
    if (not sync.get("verified") or len(sync.get("events") or []) < 2
            or sync.get("source_id") != source_id or not math.isfinite(float(sync["offset_sec"]))):
        raise ValueError("请前往体检与校时，核验本期原片与遥测的至少两个视觉事件点")
    points = cache.get("points", [])
    if (len(points) < 2 or points[0].get("epoch_sec") is None
            or any(p.get("elevation_m") is None for p in (points[0], points[-1]))
            or any(b["t_rel_sec"] < a["t_rel_sec"] for a, b in zip(points, points[1:]))):
        raise ValueError("请在体检与校时检查遥测时间戳与海拔数据")
    policy = state.get("freeframe_policy")
    if inventory.get("episode_config", {}).get("freeframe_detected") and policy not in ("skip_freeframe", "continue_flat"):
        raise ValueError("请在体检与校时选择 FreeFrame 处理策略")
    clips = [c for c in inventory["clips"]
             if Path(c["filename"]).suffix.lower() in (".mp4", ".mov")
             and not (policy == "skip_freeframe" and c.get("freeframe_suspected"))]
    return points, clips, sync


class _Profile:
    """按遥测时间插值边界，保留原始距离精度，包含未拍摄区间的爬升。"""

    def __init__(self, points: list, start: float, end: float):
        measured = [p for p in points if p.get("elevation_m") is not None]
        t = np.array([p["t_rel_sec"] for p in points])
        self.time = np.r_[start, t[(t > start) & (t < end)], end]
        self.elevation = np.interp(self.time, [p["t_rel_sec"] for p in measured], [p["elevation_m"] for p in measured])
        self.distance = np.interp(self.time, t, [p["distance_km"] for p in points])
        self.distance -= self.distance[0]
        self.gain = np.r_[0.0, np.cumsum(np.maximum(0, np.diff(self.elevation)))]

    def progress(self, t: float) -> float:
        return float(np.interp(t, self.time, self.distance) / self.distance[-1])


def _stats(points: list, start: float, end: float) -> dict:
    p = _Profile(points, start, end)
    seconds = end - start
    km, ascent = float(p.distance[-1]), float(p.gain[-1])
    first, last = float(p.elevation[0]), float(p.elevation[-1])
    if km <= 0 or not np.all(np.isfinite(p.distance)) or not np.all(np.isfinite(p.elevation)):
        raise ValueError("所选赛段没有有效的里程或海拔变化数据，请调整范围或检查遥测")
    stats = {
        "duration_sec": round(seconds, 3), "distance_km": round(km, 5), "ascent_m": round(ascent, 2),
        "start_elevation_m": round(first, 2), "end_elevation_m": round(last, 2),
        "avg_grade_pct": round((last - first) / (km * 10), 2),
        "avg_speed_kmh": round(km * 3600 / seconds, 2), "vam": round(ascent * 3600 / seconds, 1),
    }
    for key in ("hr", "power"):
        values = [pt[key] for pt in points if start <= pt["t_rel_sec"] <= end and pt.get(key) is not None]
        if values:
            stats["avg_" + key] = round(sum(values) / len(values), 1)
    return stats


def get_candidates(episode_name: str) -> dict[str, Any]:
    points, _, _ = _inputs(episode_name, episode_store.get_episode_state(episode_name))
    # 复用体检识别的陡坡，使用全量区间，避免遗漏前 20 条高光以外的坡段。
    climbs = telemetry.steep_climbs(points)
    merged: list[dict] = []
    for climb in climbs:
        start, end = climb["t_start_sec"], climb["t_end_sec"]
        if merged and start - merged[-1]["end_t"] <= 10:
            before = telemetry.lookup_telemetry_at(points, merged[-1]["end_t"]).get("elevation_m")
            after = telemetry.lookup_telemetry_at(points, start).get("elevation_m")
            if before is not None and after is not None and before - after <= 3:
                merged[-1]["end_t"] = end
                continue
        merged.append({"start_t": start, "end_t": end})
    for item in merged:
        item["stats"] = _stats(points, item["start_t"], item["end_t"])
    profile = [{"t": p["t_rel_sec"], "elevation_m": p["elevation_m"], "distance_km": p["distance_km"]}
               for p in telemetry._downsample_points([p for p in points if p.get("elevation_m") is not None], 1200)]
    return {"candidates": merged, "profile": profile}


def _clip_ranges(clips: list, epoch: float, offset: float, start: float, end: float, excluded: set) -> list[dict]:
    spans = []
    for clip in clips:
        created = telemetry._parse_iso_epoch(clip.get("creation_time"))
        if created is None:
            continue
        origin = round(created - epoch + offset, 3)
        a, b = max(origin, start), min(origin + clip["duration_sec"], end)
        if a < b:
            spans.append((a, origin, clip["filename"], b))
    # 重叠素材优先使用先拍的片段。剔除后释放其占用时段，时间线绝不回跳。
    cursor = start
    result = []
    for a, origin, filename, b in sorted(spans):
        skip = filename in excluded
        if not skip:
            a = max(a, cursor)
            if b <= a:
                continue
            cursor = b
        result.append({"filename": filename, "start_sec": round(a - origin, 3), "end_sec": round(b - origin, 3),
                       "tel_start_t": round(a, 3), "excluded": skip})
    return result


def _music(filename: str) -> dict:
    if not filename:
        return {}
    if not isinstance(filename, str) or Path(filename).name != filename or filename.startswith("."):
        raise ValueError("请从合规曲库选择背景音乐")
    path = beat_sync.BGM_DIR / filename
    track = beat_sync._lookup_catalog_entry(path)
    if (not track or not (track.get("license") or "").strip() or not path.is_file()
            or path.resolve().parent != beat_sync.BGM_DIR.resolve()
            or path.suffix.lower() not in beat_sync.ALLOWED_BGM_EXTENSIONS):
        raise ValueError("请从合规曲库选择有许可记录的本机曲目")
    return {**track, "file": str(path), "track": track.get("title") or filename}


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("赛段起止必须是有限秒数")
    return round(float(value), 3)


def _digest(shotlist: dict) -> str:
    return hashlib.sha256(json.dumps(shotlist, sort_keys=True).encode()).hexdigest()


def select_segment(episode_name: str, body: dict[str, Any]) -> dict[str, Any]:
    state = episode_store.get_episode_state(episode_name)
    points, inventory, sync = _inputs(episode_name, state)
    start, end = _number(body.get("start_t")), _number(body.get("end_t"))
    if not points[0]["t_rel_sec"] <= start < end <= points[-1]["t_rel_sec"]:
        raise ValueError("请在遥测范围内选择赛段，终点须晚于起点")
    stats = _stats(points, start, end)
    source = body.get("source", "manual")
    name = body.get("name", "")
    if source not in ("manual", "auto") or not isinstance(name, str) or len(name.strip()) > 40:
        raise ValueError("请指定 auto / manual 和不超过 40 字的赛段名")
    excluded = body.get("excluded", [])
    if not isinstance(excluded, list) or not all(isinstance(f, str) for f in excluded):
        raise ValueError("剔除片段须为文件名列表")
    clips = _clip_ranges(inventory, points[0]["epoch_sec"], sync["offset_sec"], start, end, set(excluded))
    selected = [c for c in clips if not c["excluded"]]
    covered = sum(c["end_sec"] - c["start_sec"] for c in selected)
    bgm = _music(body.get("bgm_filename", ""))
    segment = {
        "source": source, "start_t": start, "end_t": end, "stats": stats, "clips": clips,
        "name": name.strip() or f"{stats['start_elevation_m']:.0f} m → {stats['end_elevation_m']:.0f} m",
        "coverage_ratio": round(covered / (end - start), 8), "bgm_filename": bgm.get("filename", ""),
    }
    if body.get("preview_only") is True:
        return segment
    if not selected:
        raise ValueError("赛段没有入选片段，请修改剔除项、起止范围或检查原片拍摄时间与校时")
    chosen = {c["filename"] for c in selected}
    sources = [c for c in inventory if c["filename"] in chosen]
    fps = min(round(c.get("fps") or 24) for c in sources)
    width = max(c.get("width") or 1920 for c in sources)
    shots = []
    for clip in selected:
        frames = math.floor((clip["end_sec"] - clip["start_sec"]) * fps + 1e-6)
        if frames < 1:
            raise ValueError(f"{clip['filename']} 入选不足一帧，请调整起止或剔除该片段")
        shots.append({**clip, "n_frames": frames, "transition_in": "cut", "audio_group": "clean_239",
                      "hud_enabled": True, "notes": f"赛段遥测 {clip['tel_start_t']:.3f}s"})
    draft = {
        "variant": "climb", "target_fps": fps, "use_hud": True, "hud_style": "climb",
        "target_resolution_preview": "1280x720",
        "target_resolution_final": f"{width - width % 2}x{int(width * 9 / 32) * 2}",
        "shots": shots, "bgm": bgm,
        "segment": {**segment, "source_id": sync["source_id"], "offset_sec": sync["offset_sec"]},
    }

    def save(latest: dict) -> None:
        saved = episode_store.save_shotlist(episode_name, draft, recompute_frames=False, reset_gate_1=True)
        latest["segment"] = {**draft["segment"], "shotlist_sha256": _digest(saved["shotlist"])}
        latest.update(use_hud=True, disable_bgm=not bgm, final_status="not_started")
        gates = latest["gates"]
        gates["gate_1_shotlist"].update(status="pending_review", updated_at=config.now_iso(), comment="赛段已更新，待审批")
        gates["gate_2_preview"].update(status="not_started", version="", comment="", updated_at=None)

    episode_store.update_episode_state(episode_name, save)
    music_note = f"{bgm['track']} · {bgm['license']}" if bgm else "关闭，保留原声"
    episode_store.append_production_log(
        episode_name, "爬坡挑战 · 待闸门 1 审批",
        f"{segment['name']} · {start:g}–{end:g} s · {len(shots)} 镜 · 覆盖 {segment['coverage_ratio']:.1%}\n\n配乐 {music_note}",
    )
    return segment


def validate_selection(episode_name: str) -> dict[str, Any]:
    state = episode_store.get_episode_state(episode_name)
    _, clips, sync = _inputs(episode_name, state)
    selected = state.get("segment")
    shotlist, _ = episode_store.load_shotlist(episode_name)
    if (not selected or not shotlist or not shotlist.get("shots") or selected["source_id"] != sync["source_id"]
            or selected["offset_sec"] != sync["offset_sec"] or _digest(shotlist) != selected["shotlist_sha256"]
            or not {shot["filename"] for shot in shotlist["shots"]}.issubset(c["filename"] for c in clips)
            or _music(selected.get("bgm_filename")) != shotlist.get("bgm")):
        raise ValueError("请在选赛段中确认本次校时、范围与片段清单，保存分镜后重新审批")
    return selected


def hud_profile(points: list, selection: dict) -> dict[str, Any]:
    """剖面沿距离均匀重采样；标出首尾以及片段之间全部未拍区间。"""
    start, end = selection["start_t"], selection["end_t"]
    p = _Profile(points, start, end)
    x = np.linspace(0, p.distance[-1], 241)
    gaps = []
    cursor = start
    for clip in selection["clips"]:
        if clip["excluded"]:
            continue
        if clip["tel_start_t"] > cursor + 0.001:
            gaps.append((p.progress(cursor), p.progress(clip["tel_start_t"])))
        cursor = clip["tel_start_t"] + clip["end_sec"] - clip["start_sec"]
    if end > cursor + 0.001:
        gaps.append((p.progress(cursor), 1.0))
    return {"elevation": np.interp(x, p.distance, p.elevation).tolist(), "gaps": gaps,
            "distance_m": float(p.distance[-1] * 1000)}


def hud_samples(shots: list, total_dur: float, points: list, selection: dict, fps: int) -> list[dict]:
    """每镜从第一帧读对应遥测，沿用 4Hz 表盘更新，硬切不跨镜平滑。"""
    p = _Profile(points, selection["start_t"], selection["end_t"])
    timestamps = [p["t_rel_sec"] for p in points]
    samples = []
    for shot in shots:
        for i in range(math.ceil(shot["n_frames"] * 4 / fps)):
            t = shot["tel_start_t"] + i / 4
            sample = telemetry.lookup_telemetry_at(points, t)
            # 使用区间内最近一次实际采样，缺失的传感器值不向前借用下一点。
            j = bisect_right(timestamps, t) - 1
            current = points[j] if j >= 0 and timestamps[j] >= selection["start_t"] else {}
            sample["hr"], sample["power"] = current.get("hr"), current.get("power")
            progress = p.progress(t)
            sample.update(
                elapsed_sec=t - selection["start_t"],
                remaining_m=float(p.distance[-1] * (1 - progress) * 1000),
                remaining_ascent_m=float(p.gain[-1] - np.interp(t, p.time, p.gain)),
            )
            samples.append({"t_timeline_sec": shot["timeline_in_sec"] + i / 4,
                            "progress_ratio": progress, "sample": sample})
    # 成绩卡起点必须准确关闭 HUD，即使它不是整 250ms。
    t = shots[-1]["timeline_out_sec"]
    while t < total_dur + 0.5:
        samples.append({"t_timeline_sec": t, "hud_enabled": False})
        t += 0.25
    return samples
