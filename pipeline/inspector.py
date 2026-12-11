"""原始素材只读体检（ffprobe、FreeFrame 识别、风噪/动态分析、接触表拼装）与自动分镜草稿生成。"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from pipeline import config as _config
from pipeline.beat_sync import align_shotlist_to_beats, analyze_bgm_beats, list_bgm_catalog
from pipeline.config import (
    system_font_candidates,
    BGM_DIR,
    FFMPEG_BIN,
    FFPROBE_BIN,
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
    render_shotlist_markdown,
    save_shotlist,
)

VIDEO_EXTS: set[str] = {".mp4", ".mov", ".insv"}
_SKIPPED_SCAN_DIRS: frozenset[str] = frozenset({"01_analysis", "02_work", "03_export"})


def _scan_raw_video_files(target_raw: Path, ep_dir: Path | None = None) -> tuple[list[Path], list[str]]:
    """只读递归扫描原始素材目录，自动跳过隐藏目录/文件、.lrv 及期次自身输出目录。"""
    resolved_raw = target_raw.resolve()
    skip_resolved: set[Path] = set()
    if ep_dir is not None:
        ep_res = ep_dir.resolve()
        for sub in _SKIPPED_SCAN_DIRS:
            skip_resolved.add((ep_res / sub).resolve())

    found: list[tuple[str, Path]] = []
    seen_resolved: set[Path] = set()
    skipped_lrv: list[str] = []
    for root, dirs, files in os.walk(resolved_raw, followlinks=False):
        root_path = Path(root)
        kept_dirs: list[str] = []
        for d in sorted(dirs):
            if d.startswith(".") or d in _SKIPPED_SCAN_DIRS:
                continue
            dir_entry = root_path / d
            if dir_entry.is_symlink():
                continue
            cand_dir = dir_entry.resolve()
            if cand_dir in skip_resolved:
                continue
            try:
                cand_dir.relative_to(resolved_raw)
            except ValueError:
                continue
            kept_dirs.append(d)
        dirs[:] = kept_dirs

        for fname in sorted(files):
            if fname.startswith("."):
                continue
            entry = root_path / fname
            if entry.is_symlink() or not entry.is_file():
                continue
            resolved_entry = entry.resolve()
            try:
                resolved_entry.relative_to(resolved_raw)
            except ValueError:
                continue
            if resolved_entry in seen_resolved:
                continue
            seen_resolved.add(resolved_entry)
            rel_posix = entry.relative_to(resolved_raw).as_posix()
            ext = entry.suffix.lower()
            if ext == ".lrv":
                skipped_lrv.append(rel_posix)
                continue
            if ext in VIDEO_EXTS:
                found.append((rel_posix, entry))

    found.sort(key=lambda item: item[0])
    return [p for _, p in found], skipped_lrv


def _parse_fps(rate_str: str | None) -> float:
    if not rate_str:
        return 0.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        try:
            d = float(den)
            return float(num) / d if d != 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(rate_str)
    except ValueError:
        return 0.0


def _derive_clip_id(filename: str, existing_ids: set[str]) -> str:
    stem = Path(filename).stem
    m = re.search(r"_(\d{2,5})$", stem)
    cand = m.group(1) if m else stem
    if cand not in existing_ids:
        return cand
    if stem not in existing_ids:
        return stem
    idx = 2
    while f"{stem}_{idx}" in existing_ids:
        idx += 1
    return f"{stem}_{idx}"


def _suggest_16_9_crop(width: int, height: int) -> str | None:
    if width <= 0 or height <= 0:
        return None
    aspect = width / float(height)
    target = 16.0 / 9.0
    diff = abs(aspect - target)
    if diff < 0.0015 or diff > 0.08:
        return None
    if width == 2688 and height == 1520:
        return "2688x1512"
    if aspect < target:
        cw = width - (width % 2)
        ch = int(round(cw * 9.0 / 16.0))
        ch -= ch % 2
        return f"{cw}x{ch}"
    ch = height - (height % 2)
    cw = int(round(ch * 16.0 / 9.0))
    cw -= cw % 2
    return f"{cw}x{ch}"


def _detect_freeframe(
    width: int,
    height: int,
    filename: str,
    format_tags: dict[str, Any],
    stream_tags: dict[str, Any],
) -> tuple[bool, str]:
    reasons: list[str] = []
    if width > 0 and height > 0:
        aspect = width / float(height)
        if 0.95 <= aspect <= 1.05:
            reasons.append(f"近 1:1 画幅（{width}x{height}），疑似 FreeFrame / 方形传感器录像")
        elif 1.08 <= aspect <= 1.24:
            reasons.append(f"近 8:7 画幅（{width}x{height}），疑似 FreeFrame 模式")
        elif 1.25 <= aspect <= 1.42:
            reasons.append(f"近 4:3 画幅（{width}x{height}），疑似 FreeFrame 未固化模式")

    text_blob = " ".join(
        [filename]
        + [f"{k}={v}" for k, v in (format_tags or {}).items()]
        + [f"{k}={v}" for k, v in (stream_tags or {}).items()]
    ).lower()
    if "freeframe" in text_blob or "pro_vid" in text_blob:
        reasons.append("文件名或元数据包含 FreeFrame 标识")

    return bool(reasons), "；".join(reasons)


def _probe_video(file_path: Path, episode_name: str | None = None) -> dict[str, Any]:
    cmd = [
        FFPROBE_BIN,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(file_path),
    ]
    proc = _config.run_cancellable_subprocess(cmd, episode_name=episode_name, text=True)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(f"ffprobe 检测失败：{file_path.name}")
    info = json.loads(proc.stdout)
    streams = info.get("streams", []) or []
    fmt = info.get("format", {}) or {}
    vstream = next((s for s in streams if s.get("codec_type") == "video"), {})
    astream = next((s for s in streams if s.get("codec_type") == "audio"), {})

    width = int(vstream.get("width") or 0)
    height = int(vstream.get("height") or 0)
    r_fr = str(vstream.get("r_frame_rate") or "0/1")
    avg_fr = str(vstream.get("avg_frame_rate") or r_fr)
    fps = round(_parse_fps(avg_fr) or _parse_fps(r_fr), 3)
    duration_sec = round(float(fmt.get("duration") or vstream.get("duration") or 0.0), 3)
    bit_rate = int(fmt.get("bit_rate") or vstream.get("bit_rate") or 0)
    fmt_tags = fmt.get("tags") or {}
    v_tags = vstream.get("tags") or {}
    creation_time = fmt_tags.get("creation_time") or v_tags.get("creation_time")

    ff_flag, ff_reason = _detect_freeframe(width, height, file_path.name, fmt_tags, v_tags)
    crop_hint = _suggest_16_9_crop(width, height)
    is_insv = file_path.suffix.lower() == ".insv"

    return {
        "filename": file_path.name,
        "abs_path": str(file_path.resolve()),
        "size_mb": round(file_path.stat().st_size / (1024 * 1024), 2),
        "duration_sec": duration_sec,
        "width": width,
        "height": height,
        "r_frame_rate": r_fr,
        "avg_frame_rate": avg_fr,
        "fps": fps,
        "vcodec": vstream.get("codec_name") or "",
        "pix_fmt": vstream.get("pix_fmt") or "",
        "color_space": vstream.get("color_space") or "",
        "color_transfer": vstream.get("color_transfer") or "",
        "color_primaries": vstream.get("color_primaries") or "",
        "acodec": astream.get("codec_name") or "",
        "sample_rate": int(astream.get("sample_rate") or 0),
        "channels": int(astream.get("channels") or 0),
        "bit_rate": bit_rate,
        "creation_time": creation_time,
        "tags": fmt_tags,
        "is_360_insv": is_insv,
        "freeframe_suspected": ff_flag,
        "freeframe_reason": ff_reason,
        "crop_16_9_suggestion": crop_hint,
    }


def _analyze_clip_audio(
    file_path: Path,
    has_audio: bool,
    episode_name: str | None = None,
) -> dict[str, Any]:
    if not has_audio:
        return {
            "windows": [],
            "summary": {
                "window_count": 0,
                "avg_rms_db": None,
                "peak_db": None,
                "avg_low_freq_ratio": None,
                "heavy_wind_windows": 0,
                "moderate_wind_windows": 0,
                "clean_audio_windows": 0,
            },
        }
    sr = 16000
    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(file_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sr),
        "-f",
        "f32le",
        "pipe:1",
    ]
    proc = _config.run_cancellable_subprocess(cmd, episode_name=episode_name, text=False)
    if proc.returncode != 0 or not proc.stdout:
        return {
            "windows": [],
            "summary": {
                "window_count": 0,
                "avg_rms_db": None,
                "peak_db": None,
                "avg_low_freq_ratio": None,
                "heavy_wind_windows": 0,
                "moderate_wind_windows": 0,
                "clean_audio_windows": 0,
            },
        }

    samples = np.frombuffer(proc.stdout, dtype=np.float32)
    win_samples = sr * 2  # 2s 窗口
    n_total = len(samples)
    windows: list[dict[str, Any]] = []
    heavy_cnt = 0
    mod_cnt = 0
    clean_cnt = 0

    for start in range(0, n_total, win_samples):
        seg = samples[start : min(n_total, start + win_samples)]
        if len(seg) < sr // 4:
            continue
        t_start = round(start / float(sr), 2)
        t_end = round((start + len(seg)) / float(sr), 2)
        rms = float(np.sqrt(np.mean(seg * seg) + 1e-12))
        peak = float(np.max(np.abs(seg)) + 1e-12)
        rms_db = round(20.0 * math.log10(max(rms, 1e-6)), 2)
        peak_db = round(20.0 * math.log10(max(peak, 1e-6)), 2)

        win_fn = np.hanning(len(seg)).astype(np.float32)
        spec = np.abs(np.fft.rfft(seg * win_fn)) ** 2
        freqs = np.fft.rfftfreq(len(seg), d=1.0 / sr)
        total_energy = float(np.sum(spec)) + 1e-12
        low_energy = float(np.sum(spec[freqs < 250.0]))
        low_ratio = round(low_energy / total_energy, 4)

        if low_ratio >= 0.58 and rms_db >= -34.0:
            cls = "heavy_wind_noise"
            heavy_cnt += 1
        elif low_ratio >= 0.42:
            cls = "moderate_wind"
            mod_cnt += 1
        else:
            cls = "clean"
            clean_cnt += 1

        windows.append(
            {
                "t_start": t_start,
                "t_end": t_end,
                "rms_db": rms_db,
                "peak_db": peak_db,
                "low_freq_ratio_lt250hz": low_ratio,
                "audio_class": cls,
            }
        )

    if not windows:
        return {
            "windows": [],
            "summary": {
                "window_count": 0,
                "avg_rms_db": None,
                "peak_db": None,
                "avg_low_freq_ratio": None,
                "heavy_wind_windows": 0,
                "moderate_wind_windows": 0,
                "clean_audio_windows": 0,
            },
        }

    return {
        "windows": windows,
        "summary": {
            "window_count": len(windows),
            "avg_rms_db": round(float(np.mean([w["rms_db"] for w in windows])), 2),
            "peak_db": round(max(w["peak_db"] for w in windows), 2),
            "avg_low_freq_ratio": round(float(np.mean([w["low_freq_ratio_lt250hz"] for w in windows])), 4),
            "heavy_wind_windows": heavy_cnt,
            "moderate_wind_windows": mod_cnt,
            "clean_audio_windows": clean_cnt,
        },
    }


def _analyze_clip_motion(file_path: Path, episode_name: str | None = None) -> dict[str, Any]:
    """用 ffmpeg 1fps 缩放 160x90 灰度帧计算帧差 motion_score，识别静止等待区间与高动态段。"""
    w, h = 160, 90
    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(file_path),
        "-vf",
        f"fps=1,scale={w}:{h},format=gray",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    proc = _config.run_cancellable_subprocess(cmd, episode_name=episode_name, text=False)
    frame_bytes = w * h
    if proc.returncode != 0 or len(proc.stdout) < frame_bytes * 2:
        return {
            "intervals": [],
            "summary": {
                "mean_visual_diff": 0.0,
                "min_visual_diff": 0.0,
                "max_visual_diff": 0.0,
                "low_motion_intervals_lt12": [],
                "high_motion_intervals_ge35": [],
                "static_intervals": [],
            },
        }

    n_frames = len(proc.stdout) // frame_bytes
    arr = np.frombuffer(proc.stdout[: n_frames * frame_bytes], dtype=np.uint8).reshape(
        (n_frames, h, w)
    )
    intervals: list[dict[str, Any]] = []
    diffs: list[float] = []
    low_list: list[str] = []
    high_list: list[str] = []
    static_ranges: list[dict[str, float]] = []
    static_start: float | None = None

    for i in range(1, n_frames):
        score = float(np.mean(np.abs(arr[i].astype(np.float32) - arr[i - 1].astype(np.float32))))
        score_r = round(score, 2)
        diffs.append(score_r)
        t_prev = float(i - 1)
        t_curr = float(i)
        intervals.append(
            {
                "t_prev": t_prev,
                "t_curr": t_curr,
                "visual_diff": score_r,
                "motion_score": score_r,
            }
        )
        if score_r < 12.0:
            low_list.append(f"{t_prev:.1f}->{t_curr:.1f}s ({score_r})")
            if static_start is None:
                static_start = t_prev
        else:
            if static_start is not None:
                if t_prev - static_start >= 2.0:
                    static_ranges.append({"t_start": static_start, "t_end": t_prev})
                static_start = None
        if score_r >= 35.0:
            high_list.append(f"{t_prev:.1f}->{t_curr:.1f}s ({score_r})")

    if static_start is not None and (float(n_frames - 1) - static_start) >= 2.0:
        static_ranges.append({"t_start": static_start, "t_end": float(n_frames - 1)})

    return {
        "intervals": intervals,
        "summary": {
            "mean_visual_diff": round(float(np.mean(diffs)), 2) if diffs else 0.0,
            "min_visual_diff": round(float(min(diffs)), 2) if diffs else 0.0,
            "max_visual_diff": round(float(max(diffs)), 2) if diffs else 0.0,
            "low_motion_intervals_lt12": low_list,
            "high_motion_intervals_ge35": high_list,
            "static_intervals": static_ranges,
        },
    }


def _load_ui_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    hud_cfg = load_hud_config()
    for p in (
        hud_cfg.get("fonts", {}).get("fallback"),
        "/System/Library/Fonts/HelveticaNeue.ttc",
        hud_cfg.get("fonts", {}).get("mono"),
        "/System/Library/Fonts/SFNSMono.ttf",
        *system_font_candidates("label"),
    ):
        if p and Path(p).is_file():
            try:
                return ImageFont.truetype(p, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _format_mmss(sec: float) -> str:
    s = max(0, int(round(sec)))
    return f"{s // 60:02d}:{s % 60:02d}"


def _generate_contact_sheets_for_clip(
    clip: dict[str, Any],
    out_dir: Path,
    raw_dirs: list[Path] | None = None,
    episode_name: str | None = None,
) -> list[str]:
    """用 ffmpeg 管道抽帧 + PIL 拼装带文件名与 MM:SS 时间码标签的接触表。"""
    src = Path(clip["abs_path"])
    dur = float(clip.get("duration_sec") or 0.0)
    clip_id = str(clip["id"])
    if dur <= 0.1 or not src.is_file():
        return []

    if dur <= 28.0:
        step = 2.0
    elif dur <= 75.0:
        step = 3.0
    else:
        step = 4.0

    tile_w, tile_h = 320, 180
    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-vf",
        (
            f"fps=1/{step:.3f},"
            f"scale={tile_w}:{tile_h}:force_original_aspect_ratio=decrease,"
            f"pad={tile_w}:{tile_h}:(ow-iw)/2:(oh-ih)/2:color=black"
        ),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "pipe:1",
    ]
    proc = _config.run_cancellable_subprocess(cmd, episode_name=episode_name, text=False)
    frame_bytes = tile_w * tile_h * 3
    n_frames = len(proc.stdout) // frame_bytes
    if proc.returncode != 0 or n_frames == 0:
        return []

    out_dir.mkdir(parents=True, exist_ok=True)
    cols = 4
    max_per_sheet = 20  # 4x5 网格
    n_parts = max(1, math.ceil(n_frames / float(max_per_sheet)))
    font_hdr = _load_ui_font(18)
    font_tc = _load_ui_font(15)
    created: list[str] = []

    for part in range(n_parts):
        start_idx = part * max_per_sheet
        end_idx = min(n_frames, start_idx + max_per_sheet)
        count = end_idx - start_idx
        rows = max(1, math.ceil(count / float(cols)))
        pad = 8
        header_h = 40
        canvas_w = cols * tile_w + (cols + 1) * pad
        canvas_h = header_h + rows * tile_h + (rows + 1) * pad
        sheet = Image.new("RGB", (canvas_w, canvas_h), (14, 18, 24))
        draw = ImageDraw.Draw(sheet)

        part_tag = f" (Part {part + 1}/{n_parts})" if n_parts > 1 else ""
        hdr_text = (
            f"[{clip_id}] {clip['filename']}  |  {clip['width']}x{clip['height']} "
            f"@ {clip.get('fps', 0)}fps  |  {dur:.1f}s  |  step={step:.0f}s{part_tag}"
        )
        draw.text((pad, 10), hdr_text, fill=(235, 240, 248), font=font_hdr)

        for local_i, f_idx in enumerate(range(start_idx, end_idx)):
            r = local_i // cols
            c = local_i % cols
            offset = f_idx * frame_bytes
            tile = Image.frombytes("RGB", (tile_w, tile_h), proc.stdout[offset : offset + frame_bytes])
            x = pad + c * (tile_w + pad)
            y = header_h + pad + r * (tile_h + pad)
            sheet.paste(tile, (x, y))

            t_sec = f_idx * step
            tc = _format_mmss(t_sec)
            box_w, box_h = 62, 22
            draw.rectangle([(x + 6, y + tile_h - box_h - 6), (x + 6 + box_w, y + tile_h - 6)], fill=(10, 12, 16))
            draw.text((x + 12, y + tile_h - box_h - 4), tc, fill=(255, 255, 255), font=font_tc)

        fname = f"{clip_id}_part{part + 1}.jpg" if n_parts > 1 else f"{clip_id}.jpg"
        out_path = out_dir / fname
        assert_not_raw_write(out_path, raw_dirs=raw_dirs)
        sheet.save(out_path, format="JPEG", quality=86)
        created.append(safe_rel_path(out_path))

    return created


def _extract_nd_check_frames(
    clips: list[dict[str, Any]],
    nd_dir: Path,
    raw_dirs: list[Path] | None = None,
    episode_name: str | None = None,
) -> list[str]:
    if not clips:
        return []
    nd_dir.mkdir(parents=True, exist_ok=True)
    # 挑首、中、尾最多 3 个代表片段
    idxs = sorted({0, len(clips) // 2, len(clips) - 1})
    saved: list[str] = []
    for idx in idxs[:3]:
        if episode_name and _config.is_cancelled(episode_name):
            raise RuntimeError("任务已被用户中止")
        c = clips[idx]
        src = Path(c["abs_path"])
        dur = float(c.get("duration_sec") or 0.0)
        if not src.is_file() or dur < 1.0:
            continue
        t_sample = round(min(max(2.0, dur * 0.4), max(0.5, dur - 1.0)), 1)
        out_jpg = nd_dir / f"nd_{c['id']}_t{int(round(t_sample))}s.jpg"
        assert_not_raw_write(out_jpg, raw_dirs=raw_dirs)
        cmd = [
            FFMPEG_BIN,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{t_sample:.2f}",
            "-i",
            str(src),
            "-frames:v",
            "1",
            "-vf",
            "scale=1920:-2",
            "-q:v",
            "2",
            str(out_jpg),
        ]
        proc = _config.run_cancellable_subprocess(cmd, episode_name=episode_name, text=False)
        if proc.returncode == 0 and out_jpg.is_file():
            saved.append(safe_rel_path(out_jpg))
    return saved


def inspect_episode_media(
    episode_name: str,
    raw_dir: str | None = None,
    generate_sheets: bool = True,
    progress_cb: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """只读扫描期次原始素材目录，执行 ffprobe 体检、音频风噪/画面动态分析与接触表生成。"""
    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")

    state = get_episode_state(episode_name)
    target_raw = Path(raw_dir or state.get("raw_dir") or (ep_dir / "00_raw" / "video"))
    if not target_raw.is_dir():
        raise FileNotFoundError(f"原始素材目录不存在：{target_raw}")

    raw_dirs = [target_raw]
    video_files, skipped_lrv = _scan_raw_video_files(target_raw, ep_dir=ep_dir)

    if not video_files:
        raise ValueError(f"目录中未找到 .mp4/.mov/.insv 视频文件（已跳过 {len(skipped_lrv)} 个 .lrv）：{target_raw}")

    resolved_raw = target_raw.resolve()
    basename_counts: dict[str, int] = {}
    for vf in video_files:
        basename_counts[vf.name] = basename_counts.get(vf.name, 0) + 1

    clips: list[dict[str, Any]] = []
    existing_ids: set[str] = set()
    activity_clips: dict[str, Any] = {}
    contact_sheets_created: list[str] = []

    analysis_dir = ep_dir / "01_analysis"
    cs_dir = analysis_dir / "contact_sheets"
    nd_dir = analysis_dir / "nd_check"
    total_n = len(video_files)

    for idx, vf in enumerate(video_files, start=1):
        if _config.is_cancelled(episode_name):
            raise RuntimeError("任务已被用户中止")
        rel_posix = vf.resolve().relative_to(resolved_raw).as_posix()
        display_name = rel_posix if basename_counts.get(vf.name, 0) > 1 else vf.name
        emit_progress(progress_cb, (idx - 0.8) / (total_n + 1), f"体检素材 {idx}/{total_n}: {rel_posix}")

        meta = _probe_video(vf, episode_name=episode_name)
        meta["rel_path"] = rel_posix
        meta["filename"] = display_name
        cid = _derive_clip_id(rel_posix.replace("/", "_"), existing_ids) if "/" in display_name else _derive_clip_id(vf.name, existing_ids)
        existing_ids.add(cid)
        meta["id"] = cid
        clips.append(meta)

        emit_progress(progress_cb, (idx - 0.4) / (total_n + 1), f"分析风噪与动态 {idx}/{total_n}: {rel_posix}")
        audio_metrics = _analyze_clip_audio(vf, has_audio=bool(meta["acodec"]), episode_name=episode_name)
        motion_metrics = _analyze_clip_motion(vf, episode_name=episode_name)
        activity_clips[cid] = {
            "filename": display_name,
            "rel_path": rel_posix,
            "duration_sec": meta["duration_sec"],
            "audio": audio_metrics,
            "visual_motion": motion_metrics,
        }

        if generate_sheets and not meta["is_360_insv"]:
            emit_progress(progress_cb, idx / (total_n + 1), f"生成接触表 {idx}/{total_n}: {cid}")
            contact_sheets_created.extend(
                _generate_contact_sheets_for_clip(meta, cs_dir, raw_dirs=raw_dirs, episode_name=episode_name)
            )

    nd_frames = _extract_nd_check_frames(
        [c for c in clips if not c["is_360_insv"]], nd_dir, raw_dirs=raw_dirs, episode_name=episode_name
    )

    # 汇总规格与风险
    fps_set = sorted({round(c["fps"]) for c in clips if c.get("fps")})
    res_set = sorted({f"{c['width']}x{c['height']}" for c in clips if c.get("width") and c.get("height")})
    freeframe_clips = [c["filename"] for c in clips if c.get("freeframe_suspected")]
    insv_files = [c["filename"] for c in clips if c.get("is_360_insv")]
    crop_hints = sorted({c["crop_16_9_suggestion"] for c in clips if c.get("crop_16_9_suggestion")})
    total_duration = round(sum(float(c["duration_sec"]) for c in clips), 2)

    fps_summary = (
        f"{fps_set[0]}fps（禁止对 <=30fps 源片强拉慢动作插帧）"
        if len(fps_set) == 1 and fps_set[0] <= 30
        else (" / ".join(f"{f}fps" for f in fps_set) or "unknown")
    )
    res_summary = " / ".join(res_set)
    if crop_hints:
        res_summary += f"（建议 16:9 裁切：{', '.join(crop_hints)}）"

    media_inventory = {
        "episode_config": {
            "episode_name": episode_name,
            "raw_dir": str(target_raw.resolve()),
            "use_hud": bool(state.get("use_hud", False)),
            "style": state.get("style_note", ""),
            "source_fps_summary": fps_summary,
            "source_resolution_summary": res_summary,
            "clip_count": len(clips),
            "total_duration_sec": total_duration,
            "skipped_lrv": skipped_lrv,
            "freeframe_detected": bool(freeframe_clips),
            "freeframe_clips": freeframe_clips,
            "insv_warning_files": insv_files,
            "inspected_at": now_iso(),
        },
        "clips": clips,
    }
    activity_payload = {
        "episode_name": episode_name,
        "analyzed_at": now_iso(),
        "clips": activity_clips,
    }

    save_json(analysis_dir / "media_inventory.json", media_inventory, raw_dirs=raw_dirs)
    save_json(analysis_dir / "activity_metrics.json", activity_payload, raw_dirs=raw_dirs)

    log_lines = [
        f"- **原始素材目录（只读）**：`{target_raw}`",
        f"- **有效视频数**：`{len(clips)}` 段，总时长 `{total_duration:.2f}s`（跳过 `.lrv`：`{len(skipped_lrv)}` 个）",
        f"- **主体规格**：{res_summary} | {fps_summary}",
        f"- **FreeFrame 检测**：`{'检测到疑似 FreeFrame，需暂停确认方案' if freeframe_clips else '否（机内固化平面视频）'}`",
        f"- **接触表 / 高清抽帧**：生成 `{len(contact_sheets_created)}` 张接触表、`{len(nd_frames)}` 张高清曝光核查帧",
    ]
    if insv_files:
        log_lines.append(f"- **全景文件告警（.insv）**：`{', '.join(insv_files)}`（非平面素材，需确认是否先重取景）")
    append_production_log(episode_name, "Phase 0：素材自动体检与接触表生成", "\n".join(log_lines))

    emit_progress(progress_cb, 100, "素材体检完成")
    return {
        **media_inventory,
        "media_inventory": media_inventory,
        "activity_clip_count": len(activity_clips),
        "contact_sheets": contact_sheets_created,
        "nd_check_frames": nd_frames,
    }


def _apply_music_structure(
    draft: dict[str, Any],
    beats: dict[str, Any],
    bgm_start_sec: float,
    outro_target_sec: float | None,
) -> dict[str, Any]:
    """按 BGM 乐段结构调整自动草稿的混音分组：舒缓段与悬念停顿处切到"呼吸过渡"，让破风/环境声浮上来。

    只在生成草稿时调用，不改用户已审批分镜；人声口播与末镜收尾分组保持不变。
    """
    breakdowns = [
        (float(b["start_sec"]) - bgm_start_sec, float(b["end_sec"]) - bgm_start_sec)
        for b in beats.get("breakdowns") or []
        if isinstance(b, dict) and b.get("start_sec") is not None and b.get("end_sec") is not None
    ]
    pauses = [
        float(p.get("start_sec", p.get("time_sec", 0.0))) - bgm_start_sec
        for p in beats.get("silent_pauses") or []
        if isinstance(p, dict) and (p.get("start_sec") is not None or p.get("time_sec") is not None)
    ]
    shots = draft.get("shots") or []
    breathing: list[str] = []
    for idx, shot in enumerate(shots):
        if idx == len(shots) - 1 or shot.get("audio_group") in ("voiceover", "finale_sunset"):
            continue
        t_in = shot.get("timeline_in_sec")
        t_out = shot.get("timeline_out_sec")
        if t_in is None or t_out is None or float(t_out) <= float(t_in):
            continue
        t_in, t_out = float(t_in), float(t_out)
        overlap = sum(max(0.0, min(t_out, b_end) - max(t_in, b_start)) for b_start, b_end in breakdowns)
        in_breakdown = overlap >= 0.5 * (t_out - t_in)
        has_pause = any(t_in <= p < t_out for p in pauses)
        if in_breakdown or has_pause:
            shot["audio_group"] = "clean_239"
            reason = "BGM 舒缓段" if in_breakdown else "BGM 悬念停顿"
            shot["notes"] = f"{shot.get('notes', '')} [{reason}：呼吸过渡，凸显破风与环境声]".strip()
            breathing.append(str(shot.get("shot_id")))
    return {
        "breakdown_count": len(breakdowns),
        "silent_pause_count": len(pauses),
        "breathing_shots": breathing,
        "natural_outro_target_sec": outro_target_sec,
        "actual_total_sec": draft.get("actual_total_sec"),
    }


def auto_draft_shotlist(
    episode_name: str,
    target_duration_sec: float | None = None,
    bgm_filename: str | None = None,
    video_mode: str | None = None,
    overwrite_active: bool = True,
    freeframe_policy: str | None = None,
    progress_cb: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """根据素材体检、动态/风噪指标、可选遥测/口播/多机位分析及视频模式，自动编排全 1.0x 原速候选分镜单。"""
    from pipeline.config import get_video_mode
    from pipeline.telemetry import _parse_iso_epoch

    ep_dir = get_episode_dir(episode_name)
    analysis_dir = ep_dir / "01_analysis"
    media_inv = load_json(analysis_dir / "media_inventory.json", default=None)
    if not isinstance(media_inv, dict) or not media_inv.get("clips"):
        raise FileNotFoundError("尚未生成 media_inventory.json，请先运行 inspect_episode_media")

    activity = load_json(analysis_dir / "activity_metrics.json", default={}) or {}
    activity_clips = activity.get("clips", {}) if isinstance(activity, dict) else {}
    telemetry = load_json(analysis_dir / "telemetry_summary.json", default=None)
    vo_analysis = load_json(analysis_dir / "voiceover_analysis.json", default=None)
    mc_sync = load_json(analysis_dir / "multicam_sync.json", default=None)
    state = get_episode_state(episode_name)
    mode_meta = get_video_mode(video_mode or state.get("video_mode"))
    eff_mode = mode_meta["id"]
    eff_target_dur = float(target_duration_sec or mode_meta.get("default_duration_sec") or 90.0)
    win_min, win_max = mode_meta.get("shot_duration_range", [4.0, 7.2])
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    eff_ff_policy = (
        str(freeframe_policy).strip().lower()
        if freeframe_policy is not None and str(freeframe_policy).strip()
        else (str(state.get("freeframe_policy") or "").strip().lower() or None)
    )

    emit_progress(progress_cb, 25, f"按「{mode_meta['name']}」模式筛选高光候选镜头...")

    valid_clips = [c for c in media_inv["clips"] if not c.get("is_360_insv") and float(c.get("duration_sec", 0)) >= 2.5]
    excluded_set = {str(x).strip() for x in (state.get("excluded_clips") or []) if str(x).strip()}
    manually_excluded_clips: list[str] = []
    if excluded_set:
        kept_unexcluded: list[dict[str, Any]] = []
        for c in valid_clips:
            fn = str(c.get("filename") or "")
            rp = str(c.get("rel_path") or "")
            cid = str(c.get("id") or "")
            if fn in excluded_set or (rp and rp in excluded_set) or (cid and cid in excluded_set):
                manually_excluded_clips.append(fn or rp or cid)
            else:
                kept_unexcluded.append(c)
        valid_clips = kept_unexcluded

    skipped_freeframe_clips: list[str] = []
    if eff_ff_policy == "skip_freeframe":
        skipped_freeframe_clips = [str(c["filename"]) for c in valid_clips if c.get("freeframe_suspected")]
        valid_clips = [c for c in valid_clips if not c.get("freeframe_suspected")]
    if not valid_clips:
        if manually_excluded_clips and not skipped_freeframe_clips:
            raise ValueError("所有可用素材均已被手动屏蔽，请在素材列表中恢复至少 1 段后再编排分镜")
        if skipped_freeframe_clips:
            raise ValueError(
                "跳过疑似 FreeFrame 片段后没有可用平面视频素材，请切换为「按标准平面继续编排」或先预处理原片"
            )
        raise ValueError("没有可用于编排分镜的有效平面视频素材")

    # 长途骑游模式：优先按素材真实拍摄时间 creation_time 排序，无有效时间戳时回退文件名字典序
    touring_ordering: str | None = None
    if eff_mode == "touring_story":
        parsed_epochs = [_parse_iso_epoch(c.get("creation_time")) for c in valid_clips]
        if any(ep is not None for ep in parsed_epochs):
            valid_clips = sorted(
                valid_clips,
                key=lambda c: (
                    0 if _parse_iso_epoch(c.get("creation_time")) is not None else 1,
                    _parse_iso_epoch(c.get("creation_time")) or 0.0,
                    str(c.get("filename") or ""),
                ),
            )
            touring_ordering = "creation_time"
        else:
            valid_clips = sorted(valid_clips, key=lambda c: str(c.get("filename") or ""))
            touring_ordering = "filename_fallback"

    # 读取自动粗筛结果：剔除建议跳过的废片（剩余不足 3 段时保留），高光素材排序加权
    curation = load_json(analysis_dir / "clip_curation.json", default=None)
    curation_by_file: dict[str, dict[str, Any]] = {}
    if isinstance(curation, dict):
        for item in curation.get("clips", []) or []:
            if isinstance(item, dict) and item.get("filename"):
                curation_by_file[str(item["filename"])] = item
    curation_report: dict[str, Any] = {"applied": bool(curation_by_file), "skipped_files": [], "kept_skip_suggested": False}
    if curation_by_file:
        kept = [
            c
            for c in valid_clips
            if (curation_by_file.get(str(c["filename"])) or {}).get("curation_tier") != "skip_suggested"
        ]
        if len(kept) >= 3:
            curation_report["skipped_files"] = [
                str(c["filename"]) for c in valid_clips if c not in kept
            ]
            valid_clips = kept
        elif len(kept) < len(valid_clips):
            curation_report["kept_skip_suggested"] = True

    # 确定主体帧率与目标分辨率
    fps_vals = [int(round(float(c.get("fps") or _parse_fps(c.get("avg_frame_rate")) or 24))) for c in valid_clips]
    target_fps = max(set(fps_vals), key=fps_vals.count) if fps_vals else 24
    max_w = max(int(c.get("width") or 1920) for c in valid_clips)
    target_res_final = "1080x1920" if eff_mode == "vertical_sprint" else ("3840x2160" if max_w >= 3840 else ("2560x1440" if max_w >= 2560 else "1920x1080"))

    # 读取或分析 BGM 节拍
    beats_data = load_json(analysis_dir / "beats.json", default=None)
    if bgm_filename:
        beats_data = analyze_bgm_beats(
            bgm_filename,
            target_duration_sec=eff_target_dur,
            episode_dir=ep_dir,
            restrict_to_bgm_dir=True,
        )
    elif not isinstance(beats_data, dict):
        cat = list_bgm_catalog()
        avail = [t for t in cat.get("tracks", []) if t.get("exists")]
        if avail:
            beats_data = analyze_bgm_beats(
                Path(avail[0]["abs_path"]),
                target_duration_sec=eff_target_dur,
                episode_dir=ep_dir,
            )

    # 旧版 beats.json 没有乐段结构（breakdowns / silent_pauses / natural_outro_sec）时按原曲目重新分析
    if isinstance(beats_data, dict) and "breakdowns" not in beats_data and beats_data.get("file"):
        if Path(str(beats_data["file"])).is_file():
            beats_data = analyze_bgm_beats(
                Path(str(beats_data["file"])), target_duration_sec=eff_target_dur, episode_dir=ep_dir
            )

    grid = float((beats_data or {}).get("strong_beat_interval_sec") or 0.8)
    bgm_start_tl = float(
        (beats_data or {}).get("selected_bgm_start_sec")
        if (beats_data or {}).get("selected_bgm_start_sec") is not None
        else (beats_data or {}).get("phase_sec", 0.0) or 0.0
    )
    # 音乐自然收尾点落在目标时长附近时，以它为片长目标，让片尾跟着音乐自然收束
    outro_target_sec: float | None = None
    raw_outro = (beats_data or {}).get("natural_outro_sec")
    if raw_outro is not None and eff_mode != "voiceover_guide":
        outro_tl = float(raw_outro) - bgm_start_tl
        if 0.75 * eff_target_dur <= outro_tl <= 1.35 * eff_target_dur:
            outro_target_sec = round(outro_tl, 3)
            eff_target_dur = outro_target_sec
    clip_angle_map = (mc_sync or {}).get("clip_angle_map", {}) if isinstance(mc_sync, dict) else {}
    vo_per_clip = (vo_analysis or {}).get("per_clip", {}) if isinstance(vo_analysis, dict) else {}

    # 在每段素材内搜索非静止高动态 / 人声 / KOM 长镜候选窗口
    candidates: list[dict[str, Any]] = []
    for clip_order, clip in enumerate(valid_clips):
        cid = str(clip["id"])
        dur = float(clip["duration_sec"])
        act_info = activity_clips.get(cid, {})
        motion_intervals = (act_info.get("visual_motion") or {}).get("intervals", [])
        audio_windows = (act_info.get("audio") or {}).get("windows", [])
        angle = clip_angle_map.get(clip["filename"], "cam_a")
        clip_epoch = _parse_iso_epoch(clip.get("creation_time"))

        # 口播攻略模式：优先直接采用检出的人声活跃段（避开停顿）
        vo_segs = (vo_per_clip.get(cid) or {}).get("segments", [])
        if eff_mode == "voiceover_guide" and vo_segs:
            for seg in vo_segs[:3]:
                st_v, en_v = float(seg["start_sec"]), float(seg["end_sec"])
                if en_v - st_v >= 1.5:
                    candidates.append(
                        {
                            "clip_order": clip_order,
                            "clip_id": cid,
                            "filename": clip["filename"],
                            "start_sec": round(st_v, 2),
                            "end_sec": round(min(dur - 0.2, en_v), 2),
                            "dur_sec": round(min(dur - 0.2, en_v) - st_v, 2),
                            "motion_score": 45.0,
                            "clean_ratio": 1.0,
                            "is_voiceover": True,
                            "angle": angle,
                            "creation_time": clip.get("creation_time"),
                            "shot_epoch": (clip_epoch + st_v) if clip_epoch is not None else None,
                        }
                    )
            continue

        # 按模式决定单镜推荐长度（KOM 竞速保留完整长镜，竖屏短切紧凑 2.4–4.0s）
        if eff_mode == "kom_descent":
            win_len = min(float(win_max), max(float(win_min), dur * 0.78))
            step = max(win_len * 0.95, dur * 0.6)
        elif eff_mode == "vertical_sprint":
            win_len = min(4.0, max(2.4, dur * 0.35))
            step = max(win_len * 1.1, dur / 5.0)
        else:
            win_len = min(float(win_max), max(float(win_min), min(6.4, dur * 0.45)))
            step = max(win_len * 1.15, dur / 4.0)

        t = 1.0 if dur > win_len + 2.0 else 0.0
        while t + min(2.4, win_len) <= dur - 0.3:
            end_t = min(dur - 0.2, t + win_len)
            m_scores = [
                float(iv.get("motion_score", iv.get("visual_diff", 25.0)))
                for iv in motion_intervals
                if float(iv.get("t_prev", 0)) >= t and float(iv.get("t_curr", 0)) <= end_t
            ]
            avg_m = float(np.mean(m_scores)) if m_scores else 25.0
            min_m = float(min(m_scores)) if m_scores else 25.0

            if min_m < 8.0 and avg_m < 14.0 and eff_mode != "kom_descent":
                t += step
                continue

            a_wins = [
                w
                for w in audio_windows
                if float(w.get("t_start", 0)) >= t - 1.0 and float(w.get("t_end", 0)) <= end_t + 1.0
            ]
            clean_ratio = (
                sum(1 for w in a_wins if w.get("audio_class") == "clean") / float(len(a_wins))
                if a_wins
                else 0.0
            )
            candidates.append(
                {
                    "clip_order": clip_order,
                    "clip_id": cid,
                    "filename": clip["filename"],
                    "start_sec": round(t, 2),
                    "end_sec": round(end_t, 2),
                    "dur_sec": round(end_t - t, 2),
                    "motion_score": round(avg_m, 2),
                    "clean_ratio": round(clean_ratio, 2),
                    "is_voiceover": False,
                    "angle": angle,
                    "creation_time": clip.get("creation_time"),
                    "shot_epoch": (clip_epoch + t) if clip_epoch is not None else None,
                }
            )
            t += step

    if not candidates:
        for clip_order, clip in enumerate(valid_clips):
            dur = float(clip["duration_sec"])
            st = min(1.0, dur * 0.1)
            en = min(dur - 0.2, st + min(6.0, dur * 0.8))
            candidates.append(
                {
                    "clip_order": clip_order,
                    "clip_id": str(clip["id"]),
                    "filename": clip["filename"],
                    "start_sec": round(st, 2),
                    "end_sec": round(en, 2),
                    "dur_sec": round(en - st, 2),
                    "motion_score": 25.0,
                    "clean_ratio": 0.0,
                    "is_voiceover": False,
                    "angle": clip_angle_map.get(clip["filename"], "cam_a"),
                    "creation_time": clip.get("creation_time"),
                    "shot_epoch": (
                        (_parse_iso_epoch(clip.get("creation_time")) + st)
                        if _parse_iso_epoch(clip.get("creation_time")) is not None
                        else None
                    ),
                }
            )

    _CURATION_BONUS = {"highlight": 15.0, "candidate": 0.0, "skip_suggested": -15.0}
    for cand in candidates:
        cur = curation_by_file.get(str(cand["filename"])) or {}
        cand["curation_tier"] = cur.get("curation_tier")
        cand["curation_score"] = cur.get("score")
        cand["curation_bonus"] = _CURATION_BONUS.get(str(cur.get("curation_tier")), 0.0)

    emit_progress(progress_cb, 65, f"按「{mode_meta['name']}」节奏编排分镜并对齐强拍...")

    # 多机位模式：尽量交替排布 cam_a 与副机位/无人机空镜，并依据声纹/时间同步 offset_sec 精确对齐副机位窗口
    clip_dur_map = {str(c["filename"]): float(c.get("duration_sec") or 0.0) for c in valid_clips}
    if eff_mode == "group_multicam" and len({c["angle"] for c in candidates}) >= 2:
        sync_pairs = (mc_sync or {}).get("sync_pairs", []) if isinstance(mc_sync, dict) else []
        sync_by_sec: dict[str, dict[str, Any]] = {
            str(p["secondary_filename"]): p
            for p in sync_pairs
            if isinstance(p, dict) and p.get("secondary_filename")
        }
        configured_main = str((mc_sync or {}).get("main_angle") or "").strip() if isinstance(mc_sync, dict) else ""
        avail_angles = {c["angle"] for c in candidates}
        if configured_main and configured_main in avail_angles:
            main_angle = configured_main
        elif "cam_a" in avail_angles:
            main_angle = "cam_a"
        else:
            main_angle = candidates[0]["angle"]
        main_c = [c for c in candidates if c["angle"] == main_angle]
        remaining_sec = [c for c in candidates if c["angle"] != main_angle]
        interleaved: list[dict[str, Any]] = []
        im = 0
        last_main: dict[str, Any] | None = None
        while im < len(main_c) or remaining_sec:
            if im < len(main_c):
                main_ref = dict(main_c[im])
                interleaved.append(main_ref)
                last_main = main_ref
                im += 1
            if remaining_sec:
                pick_idx = 0
                if last_main is not None:
                    main_fname = str(last_main.get("filename", ""))
                    for s_idx, cand in enumerate(remaining_sec):
                        cand_pair = sync_by_sec.get(str(cand.get("filename", "")))
                        if cand_pair is not None and str(cand_pair.get("main_filename", "")) == main_fname:
                            pick_idx = s_idx
                            break
                sec = dict(remaining_sec.pop(pick_idx))
                if last_main is not None:
                    pair = sync_by_sec.get(str(sec.get("filename", "")))
                    if (
                        pair is not None
                        and str(pair.get("main_filename", "")) == str(last_main.get("filename", ""))
                        and (
                            float(pair.get("confidence", 0.0) or 0.0) >= 0.25
                            or float(pair.get("offset_sec", 0.0) or 0.0) != 0.0
                        )
                    ):
                        offset_sec = float(pair.get("offset_sec", 0.0) or 0.0)
                        sec_clip_dur = float(clip_dur_map.get(str(sec.get("filename", "")), 0.0))
                        dur = max(
                            1.6,
                            float(
                                sec.get("dur_sec")
                                or (float(sec.get("end_sec", 0.0)) - float(sec.get("start_sec", 0.0)))
                                or 4.0
                            ),
                        )
                        synced_start = max(0.0, float(last_main["end_sec"]) - offset_sec)
                        if sec_clip_dur > 0.4:
                            max_end = max(0.2, sec_clip_dur - 0.2)
                            if synced_start + dur > max_end:
                                synced_start = max(0.0, max_end - dur)
                            synced_end = min(max_end, synced_start + dur)
                        else:
                            synced_end = synced_start + dur
                        if synced_end - synced_start >= 1.2:
                            sec["start_sec"] = round(synced_start, 2)
                            sec["end_sec"] = round(synced_end, 2)
                            sec["dur_sec"] = round(synced_end - synced_start, 2)
                            sec["multicam_synced"] = True
                            sec["sync_offset_sec"] = round(offset_sec, 3)
                interleaved.append(sec)
        selected = interleaved
    else:
        n_cands = len(candidates)
        avg_slot = max(2.8, (float(win_min) + float(win_max)) * 0.45)
        desired_shots = max(3, min(18, int(round(eff_target_dur / avg_slot))))
        cand_epochs = [c["shot_epoch"] for c in candidates if c.get("shot_epoch") is not None]
        use_time_buckets = (
            eff_mode == "touring_story"
            and len(cand_epochs) >= 2
            and (max(cand_epochs) - min(cand_epochs)) >= 1.0
        )
        if use_time_buckets:
            t_min_c, t_max_c = min(cand_epochs), max(cand_epochs)
            span_c = t_max_c - t_min_c
            q_buckets: list[list[int]] = [[], [], [], []]
            for ci, c in enumerate(candidates):
                ep_val = c.get("shot_epoch")
                if ep_val is not None:
                    q_idx = min(3, max(0, int(((ep_val - t_min_c) / span_c) * 4.0)))
                else:
                    q_idx = min(3, int(ci * 4 / max(1, n_cands)))
                q_buckets[q_idx].append(ci)
            buckets = [np.array(b, dtype=int) for b in q_buckets if b]
        else:
            buckets = list(np.array_split(np.arange(n_cands), min(4, n_cands)))
        selected = []
        per_bucket = max(1, math.ceil(desired_shots / float(len(buckets))))
        for b_idx, idxs in enumerate(buckets):
            b_cands = [candidates[int(i)] for i in idxs]
            if b_idx == 2 or eff_mode == "voiceover_guide":
                b_cands.sort(
                    key=lambda x: -(
                        x["motion_score"]
                        + x["clean_ratio"] * 30.0
                        + (40.0 if x.get("is_voiceover") else 0.0)
                        + x.get("curation_bonus", 0.0)
                    )
                )
            else:
                b_cands.sort(key=lambda x: -(x["motion_score"] + x.get("curation_bonus", 0.0)))
            chosen = sorted(b_cands[:per_bucket], key=lambda x: (x["clip_order"], x["start_sec"]))
            selected.extend(chosen)

    acc = 0.0
    final_picks: list[dict[str, Any]] = []
    min_pick_cnt = 2 if eff_mode == "kom_descent" else 4
    for item in selected:
        if acc >= eff_target_dur * 0.96 and len(final_picks) >= min_pick_cnt:
            break
        final_picks.append(item)
        acc += item["dur_sec"]

    act_map_by_mode = {
        "kom_descent": ["段1 起步拉速", "段2 连续压弯/爬坡", "段3 极速拉扯", "段4 冲线滑行"],
        "voiceover_guide": ["章节1 路线开场", "章节2 路况评测", "章节3 骑行体验", "章节4 总结推荐"],
        "vertical_sprint": ["Hook 开场钩子", "燃点推进", "压弯高潮", "收尾定格"],
        "group_multicam": ["Act1 集结发车", "Act2 集团拉扯", "Act3 多机位超车", "Act4 冲线收尾"],
        "touring_story": ["晨光出发", "正午攀爬", "午后巡航", "落日归途"],
    }
    _TIER_LABEL = {"highlight": "高光", "candidate": "备选", "skip_suggested": "建议跳过"}
    act_names = act_map_by_mode.get(eff_mode, ["Act1 晨光出发", "Act2 提速追风", "Act3 巡航呼吸", "Act4 高潮收尾"])
    shots: list[dict[str, Any]] = []
    total_picks = len(final_picks)
    act4_started = False

    pick_epochs = [p["shot_epoch"] for p in final_picks if p.get("shot_epoch") is not None]
    use_time_acts = (
        eff_mode == "touring_story"
        and len(pick_epochs) >= 2
        and (max(pick_epochs) - min(pick_epochs)) >= 1.0
    )
    t_min_act = min(pick_epochs) if use_time_acts else 0.0
    t_span_act = (max(pick_epochs) - t_min_act) if use_time_acts else 0.0

    for idx, p in enumerate(final_picks):
        if use_time_acts and p.get("shot_epoch") is not None:
            act_idx = min(3, max(0, int(((float(p["shot_epoch"]) - t_min_act) / t_span_act) * 4.0)))
        else:
            act_idx = min(3, int(idx * 4 / max(1, total_picks)))
        act_name = act_names[act_idx]
        trans_in = "beat_cut"
        if idx == 0:
            trans_in = "fade_in_black_0.5s"
        elif act_idx == 3 and not act4_started and eff_mode != "vertical_sprint":
            trans_in = "dissolve_0.25s"
            act4_started = True

        if p.get("is_voiceover"):
            audio_group = "voiceover"
        elif eff_mode == "kom_descent":
            audio_group = "clean_233"
        elif idx == total_picks - 1:
            audio_group = "finale_sunset"
        elif p["clean_ratio"] >= 0.5:
            audio_group = "clean_239" if act_idx == 2 else "clean_233"
        elif act_idx == 3:
            audio_group = "wind_sunset"
        else:
            audio_group = "wind"

        tel_note = ""
        if isinstance(telemetry, dict) and telemetry.get("summary"):
            ms = telemetry["summary"].get("max_speed_kmh")
            if ms and act_idx == 3:
                tel_note = f"（极速参考 {ms} km/h）"

        angle_tag = f"[{p['angle']}] " if eff_mode == "group_multicam" else ""
        sync_note = (
            f" [多机位同步 offset={float(p.get('sync_offset_sec', 0.0)):+.3f}s]"
            if p.get("multicam_synced")
            else ""
        )
        shot_item: dict[str, Any] = {
            "shot_id": f"C{idx + 1:02d}",
            "act": act_name,
            "clip_id": p["clip_id"],
            "filename": p["filename"],
            "start_sec": p["start_sec"],
            "end_sec": p["end_sec"],
            "speed": 1.0,
            "digital_nd": False,
            "transition_in": trans_in,
            "audio_group": audio_group,
            "hud_enabled": bool(state.get("use_hud", mode_meta.get("default_use_hud", False))),
            "notes": f"{angle_tag}{'口播人声段' if p.get('is_voiceover') else '高动态骑行片段'}（动态 {p['motion_score']}）{tel_note}{sync_note}"
            + (f" [粗筛 {_TIER_LABEL.get(p['curation_tier'], p['curation_tier'])} {p['curation_score']}分]" if p.get("curation_tier") else ""),
        }
        if p.get("multicam_synced"):
            shot_item["multicam_synced"] = True
            shot_item["sync_offset_sec"] = float(p.get("sync_offset_sec", 0.0))
        if eff_mode == "group_multicam" and p.get("angle") in ("cam_drone", "drone"):
            shot_item["color_preset"] = "insta360_flat_to_hdr"
        shots.append(shot_item)

    draft: dict[str, Any] = {
        "episode_name": episode_name,
        "video_mode": eff_mode,
        "variant": f"auto_draft_{eff_mode}",
        "raw_dir": media_inv["episode_config"]["raw_dir"],
        "use_hud": bool(state.get("use_hud", mode_meta.get("default_use_hud", False))),
        "hud_style": mode_meta.get("hud_style", "safa_minimal"),
        "style": state.get("style_note") or mode_meta.get("description") or "SAFA Brian 电影速度感",
        "target_fps": target_fps,
        "target_resolution_preview": "1080x1920" if eff_mode == "vertical_sprint" else "1280x720",
        "target_resolution_final": target_res_final,
        "shots": shots,
    }

    lock_drop = bool(mode_meta.get("lock_climax_to_drop", True))
    if isinstance(beats_data, dict):
        bounds: dict[str, float] = {}
        if outro_target_sec is not None:
            bounds = {"min_duration_sec": outro_target_sec - grid, "max_duration_sec": outro_target_sec + grid}
        draft = align_shotlist_to_beats(
            draft, beats_data, lock_climax_to_drop=lock_drop, media_inventory=media_inv, **bounds
        )
        draft["music_structure_report"] = _apply_music_structure(draft, beats_data, bgm_start_tl, outro_target_sec)
    else:
        draft = align_shotlist_to_beats(draft, {"strong_beat_interval_sec": grid}, lock_climax_to_drop=False)

    draft["curation_report"] = curation_report
    if manually_excluded_clips:
        draft["excluded_clips_skipped"] = manually_excluded_clips
    if eff_ff_policy:
        draft["freeframe_policy"] = eff_ff_policy
        draft["skipped_freeframe_clips"] = skipped_freeframe_clips
    if touring_ordering is not None:
        draft["touring_timeline_ordering"] = touring_ordering
        draft["touring_act_division"] = "creation_time_span" if use_time_acts else "equal_quarters_fallback"

    draft_json_path = analysis_dir / "shotlist_draft.json"
    draft_md_path = analysis_dir / "shotlist_draft.md"
    save_json(draft_json_path, draft, raw_dirs=raw_dirs)
    assert_not_raw_write(draft_md_path, raw_dirs=raw_dirs)
    draft_md_path.write_text(render_shotlist_markdown(draft), encoding="utf-8")

    active_path = analysis_dir / "shotlist_active.json"
    active_written = False
    backup_rel_path: str | None = None
    if overwrite_active or not active_path.is_file():
        if active_path.is_file():
            ts_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = analysis_dir / f"shotlist_backup_{ts_tag}.json"
            suffix_i = 1
            while backup_path.exists():
                backup_path = analysis_dir / f"shotlist_backup_{ts_tag}_{suffix_i}.json"
                suffix_i += 1
            assert_not_raw_write(backup_path, raw_dirs=raw_dirs)
            existing_active = load_json(active_path, default=None)
            if existing_active is not None:
                save_json(backup_path, existing_active, raw_dirs=raw_dirs)
            else:
                shutil.copy2(active_path, backup_path)
            backup_rel_path = safe_rel_path(backup_path)
        save_shotlist(episode_name, draft)
        active_written = True

    emit_progress(progress_cb, 100, f"「{mode_meta['name']}」分镜草稿已生成")
    return {
        **draft,
        "shotlist": draft,
        "draft_json_rel_path": safe_rel_path(draft_json_path),
        "draft_md_rel_path": safe_rel_path(draft_md_path),
        "active_initialized": active_written,
        "active_overwritten": bool(active_written and backup_rel_path),
        "backup_json_rel_path": backup_rel_path,
    }


def _find_clip_contact_sheets(cs_dir: Path, clip_id: str) -> list[Path]:
    if not cs_dir.is_dir():
        return []
    found: list[Path] = []
    for ext in (".jpg", ".jpeg", ".png"):
        single = cs_dir / f"{clip_id}{ext}"
        if single.is_file():
            found.append(single)
    if not found:
        for ext in (".jpg", ".jpeg", ".png"):
            parts = sorted(cs_dir.glob(f"{clip_id}_part*{ext}"), key=lambda p: p.name)
            if parts:
                found.extend(parts)
                break
    return found


def _extract_contact_sheet_tiles(img: Image.Image) -> list[np.ndarray]:
    """从 VeloCut 4x5 接触表提取各非空缩略帧（去除底部时间码黑框），兼容自定义分辨率接触表。"""
    arr = np.asarray(img.convert("RGB"), dtype=np.uint8)
    h, w, _ = arr.shape
    tiles: list[np.ndarray] = []

    pad = 8
    header_h = 40
    tile_w, tile_h = 320, 180
    if w >= tile_w + 2 * pad and h >= header_h + tile_h + 2 * pad and (w - pad) % (tile_w + pad) == 0 and (h - header_h - pad) % (tile_h + pad) == 0:
        cols = (w - pad) // (tile_w + pad)
        rows = (h - header_h - pad) // (tile_h + pad)
        for r in range(rows):
            for c in range(cols):
                x0 = pad + c * (tile_w + pad)
                y0 = header_h + pad + r * (tile_h + pad)
                # 裁掉底部 28px 时间码标签框，避免文字直角干扰 Sobel 方向统计
                tile = arr[y0 : y0 + tile_h - 28, x0 : x0 + tile_w]
                # 跳过网格尾部未填充的深色画布背景 (14, 18, 24)
                bg_diff = np.abs(tile.astype(np.int16) - np.array([14, 18, 24], dtype=np.int16))
                if float(np.mean(bg_diff)) < 3.0 and float(np.std(tile)) < 2.5:
                    continue
                tiles.append(tile[::2, ::2])  # 2x 下采样至 ~160x76 提速
    else:
        # 通用接触表或单帧图：按中心有效区域切分 2x2（或整图）
        margin_x = max(0, int(w * 0.04))
        margin_y = max(0, int(h * 0.06))
        cropped = arr[margin_y : max(margin_y + 8, h - margin_y), margin_x : max(margin_x + 8, w - margin_x)]
        ch, cw, _ = cropped.shape
        if cw >= 160 and ch >= 90:
            step_x = max(1, cw // 160)
            step_y = max(1, ch // 90)
            tiles.append(cropped[::step_y, ::step_x])
        elif cw >= 8 and ch >= 8:
            tiles.append(cropped)
    return tiles


def _analyze_contact_sheet_quality(cs_paths: list[Path]) -> dict[str, Any]:
    """仅用 numpy + PIL 分析接触表的曝光缺陷（过暗/过曝占比）、Sobel 梯度地平线偏斜与画面锐度。"""
    default_out: dict[str, Any] = {
        "analyzed": False,
        "tile_count": 0,
        "horizon_skew_deg": None,
        "tilt_jitter_deg": None,
        "dark_frame_ratio": None,
        "overexposed_frame_ratio": None,
        "mean_sharpness": None,
    }
    if not cs_paths:
        return default_out

    tiles: list[np.ndarray] = []
    for p in cs_paths[:3]:
        try:
            with Image.open(p) as im:
                tiles.extend(_extract_contact_sheet_tiles(im))
        except OSError:
            continue

    if not tiles:
        return default_out

    dark_cnt = 0
    over_cnt = 0
    tile_tilts: list[float] = []
    sharpness_vals: list[float] = []

    for tile in tiles:
        rgb = tile.astype(np.float32)
        gray = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
        mean_luma = float(np.mean(gray))
        dark_pix_ratio = float(np.mean(gray < 20.0))
        bright_pix_ratio = float(np.mean(gray > 245.0))

        if mean_luma < 32.0 or dark_pix_ratio > 0.65:
            dark_cnt += 1
        if mean_luma > 228.0 or bright_pix_ratio > 0.45:
            over_cnt += 1

        if gray.shape[0] < 4 or gray.shape[1] < 4:
            continue

        # 3x3 Sobel 梯度（零外部依赖，纯 numpy 向量化）
        gx = (
            -gray[:-2, :-2]
            + gray[:-2, 2:]
            - 2.0 * gray[1:-1, :-2]
            + 2.0 * gray[1:-1, 2:]
            - gray[2:, :-2]
            + gray[2:, 2:]
        )
        gy = (
            -gray[:-2, :-2]
            - 2.0 * gray[:-2, 1:-1]
            - gray[:-2, 2:]
            + gray[2:, :-2]
            + 2.0 * gray[2:, 1:-1]
            + gray[2:, 2:]
        )
        mag = np.hypot(gx, gy)
        sharpness_vals.append(float(np.mean(mag)))

        thresh = max(35.0, float(np.percentile(mag, 85)))
        strong = mag >= thresh
        if int(np.sum(strong)) >= 12:
            # 将边缘切线角按 90° 周期折叠至 [-45, +45]°：水平/竖直结构为 0°，持久相机倾斜产生非零有符号偏角
            angles = np.degrees(np.arctan2(gx[strong], gy[strong]))
            folded = ((angles + 45.0) % 90.0) - 45.0
            weights = mag[strong]
            w_sum = float(np.sum(weights))
            if w_sum > 1e-6:
                tile_tilts.append(float(np.sum(folded * weights) / w_sum))

    n_tiles = len(tiles)
    horizon_skew = round(abs(float(np.median(tile_tilts))), 2) if tile_tilts else 0.0
    tilt_jitter = round(float(np.std(tile_tilts)), 2) if len(tile_tilts) >= 2 else 0.0
    mean_sharpness = round(float(np.mean(sharpness_vals)), 2) if sharpness_vals else 0.0

    return {
        "analyzed": True,
        "tile_count": n_tiles,
        "horizon_skew_deg": horizon_skew,
        "tilt_jitter_deg": tilt_jitter,
        "dark_frame_ratio": round(dark_cnt / float(n_tiles), 3),
        "overexposed_frame_ratio": round(over_cnt / float(n_tiles), 3),
        "mean_sharpness": mean_sharpness,
    }


def build_clip_curation_scores(
    episode_name: str,
    progress_cb: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """综合遥测速度、音频纯净度、接触表地平线/曝光稳定性与片段时长，为期次全部素材生成精选评分与推荐分层。"""
    from pipeline.telemetry import _parse_iso_epoch

    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")

    analysis_dir = ep_dir / "01_analysis"
    media_inv = load_json(analysis_dir / "media_inventory.json", default=None)
    if not isinstance(media_inv, dict) or not media_inv.get("clips"):
        raise FileNotFoundError("尚未生成 media_inventory.json，请先运行 inspect_episode_media")

    activity = load_json(analysis_dir / "activity_metrics.json", default={}) or {}
    activity_clips = activity.get("clips", {}) if isinstance(activity, dict) else {}
    activity_by_name = {
        str(v.get("filename", "")): v
        for v in activity_clips.values()
        if isinstance(v, dict) and v.get("filename")
    }

    tel_cache = load_json(analysis_dir / "telemetry_points.json", default=None)
    tel_points = tel_cache.get("points", []) if isinstance(tel_cache, dict) else []
    sync_info = load_json(analysis_dir / "hud_sync_verified.json", default=None)
    tel_offset_sec = (
        float(sync_info.get("offset_sec", 0.0) or 0.0)
        if isinstance(sync_info, dict) and sync_info.get("offset_sec") is not None
        else 0.0
    )

    state = get_episode_state(episode_name)
    raw_dir_val = state.get("raw_dir") or (media_inv.get("episode_config") or {}).get("raw_dir")
    raw_dirs = [Path(raw_dir_val)] if raw_dir_val else None

    # 预处理遥测时间轴（epoch_sec, speed_kmh）用于快速区间匹配
    tel_epochs: np.ndarray | None = None
    tel_speeds: np.ndarray | None = None
    tel_p75_speed: float | None = None
    if tel_points:
        base_epoch = tel_points[0].get("epoch_sec")
        ep_list: list[float] = []
        sp_list: list[float] = []
        for p in tel_points:
            spd = p.get("speed_kmh")
            if spd is None:
                continue
            p_ep = p.get("epoch_sec")
            if p_ep is None and base_epoch is not None and p.get("t_rel_sec") is not None:
                p_ep = float(base_epoch) + float(p["t_rel_sec"])
            if p_ep is not None:
                ep_list.append(float(p_ep))
                sp_list.append(float(spd))
        if ep_list:
            tel_epochs = np.array(ep_list, dtype=np.float64)
            tel_speeds = np.array(sp_list, dtype=np.float64)
            moving_sp = tel_speeds[tel_speeds >= 5.0]
            if len(moving_sp) >= 4:
                tel_p75_speed = float(np.percentile(moving_sp, 75))

    clips_raw: list[dict[str, Any]] = media_inv["clips"]

    # 第一遍：先计算每段素材的遥测匹配速度，便于确定本场 Top 25% 高速阈值
    clip_tel_stats: dict[str, tuple[float | None, float | None]] = {}
    matched_avg_speeds: list[float] = []
    for clip in clips_raw:
        cid = str(clip.get("id") or Path(str(clip.get("filename", ""))).stem)
        dur = float(clip.get("duration_sec") or 0.0)
        avg_spd: float | None = None
        max_spd: float | None = None
        if tel_epochs is not None and tel_speeds is not None:
            c_epoch = _parse_iso_epoch(clip.get("creation_time"))
            if c_epoch is not None:
                lo_ep = c_epoch + tel_offset_sec - 1.0
                hi_ep = c_epoch + tel_offset_sec + max(1.0, dur) + 1.0
                mask = (tel_epochs >= lo_ep) & (tel_epochs <= hi_ep)
                if np.any(mask):
                    seg_sp = tel_speeds[mask]
                    avg_spd = round(float(np.mean(seg_sp)), 1)
                    max_spd = round(float(np.max(seg_sp)), 1)
                    matched_avg_speeds.append(avg_spd)
        clip_tel_stats[cid] = (avg_spd, max_spd)

    top25_speed_threshold: float | None = None
    if len(matched_avg_speeds) >= 3:
        top25_speed_threshold = float(np.percentile(matched_avg_speeds, 75))
    elif tel_p75_speed is not None:
        top25_speed_threshold = tel_p75_speed

    cs_dir = analysis_dir / "contact_sheets"
    scored_clips: list[dict[str, Any]] = []
    total_n = len(clips_raw)

    for idx, clip in enumerate(clips_raw, start=1):
        cid = str(clip.get("id") or Path(str(clip.get("filename", ""))).stem)
        fname = str(clip.get("filename", ""))
        dur = float(clip.get("duration_sec") or 0.0)
        emit_progress(progress_cb, idx / max(1, total_n + 1), f"素材精选评分 {idx}/{total_n}: {cid}")

        score = 52.0
        reasons: list[str] = []

        # 1. 遥测速度匹配评分
        avg_spd, max_spd = clip_tel_stats.get(cid, (None, None))
        if avg_spd is not None and max_spd is not None:
            if avg_spd < 8.0:
                score -= 22.0
                reasons.append(f"低速/停靠段（均速 {avg_spd:.1f} km/h）")
            elif (
                avg_spd >= 28.0
                or max_spd >= 28.0
                or (top25_speed_threshold is not None and avg_spd >= max(20.0, top25_speed_threshold))
            ):
                score += 20.0
                reasons.append(f"高速破风高光（均速 {avg_spd:.1f} / 极速 {max_spd:.1f} km/h）")
            elif avg_spd >= 16.0:
                score += 6.0
                reasons.append(f"稳定巡航速度（均速 {avg_spd:.1f} km/h）")

        # 2. 音频纯净度与画面动态（activity_metrics.json）
        act_info = activity_clips.get(cid) or activity_by_name.get(fname) or {}
        aud_info = act_info.get("audio") or {}
        aud_sum = aud_info.get("summary") or {}
        win_cnt = int(aud_sum.get("window_count") or 0)
        clean_win = int(aud_sum.get("clean_audio_windows") or 0)
        heavy_win = int(aud_sum.get("heavy_wind_windows") or 0)
        if win_cnt <= 0 and isinstance(aud_info.get("windows"), list) and aud_info["windows"]:
            wins = aud_info["windows"]
            win_cnt = len(wins)
            clean_win = sum(1 for w in wins if w.get("audio_class") == "clean")
            heavy_win = sum(1 for w in wins if w.get("audio_class") == "heavy_wind_noise")

        clean_ratio: float | None = round(clean_win / float(win_cnt), 3) if win_cnt > 0 else None
        heavy_wind_ratio: float | None = round(heavy_win / float(win_cnt), 3) if win_cnt > 0 else None

        if clean_ratio is not None:
            if clean_ratio >= 0.6:
                score += 10.0
                reasons.append(f"原声通透少风噪（纯净率 {int(round(clean_ratio * 100))}%）")
            elif clean_ratio >= 0.25:
                score += 4.0
            elif heavy_wind_ratio is not None and heavy_wind_ratio >= 0.75 and clean_ratio == 0.0:
                score -= 6.0
                reasons.append("强风噪偏重（建议高通压风噪或 BGM 主导）")

        vis_info = act_info.get("visual_motion") or {}
        vis_sum = vis_info.get("summary") or {}
        mean_vdiff_raw = vis_sum.get("mean_visual_diff")
        if mean_vdiff_raw is None and isinstance(vis_info.get("intervals"), list) and vis_info["intervals"]:
            vals = [float(iv.get("motion_score", iv.get("visual_diff", 0.0))) for iv in vis_info["intervals"]]
            mean_vdiff_raw = float(np.mean(vals)) if vals else None
        mean_vdiff: float | None = round(float(mean_vdiff_raw), 2) if mean_vdiff_raw is not None else None

        if mean_vdiff is not None:
            if mean_vdiff < 10.0:
                score -= 15.0
                reasons.append(f"画面静止/低动态（帧差 {mean_vdiff:.1f}）")
            elif mean_vdiff >= 28.0:
                score += 12.0
                reasons.append(f"画面高速动感（帧差 {mean_vdiff:.1f}）")
            elif mean_vdiff >= 16.0:
                score += 5.0

        low_motion_list = vis_sum.get("low_motion_intervals_lt12") or []
        if dur > 0 and len(low_motion_list) / max(1.0, dur) >= 0.5:
            score -= 10.0
            reasons.append("停顿/低动感占比过高")

        # 3. 接触表视觉倾斜/地平线稳定性与暗场/过曝缺陷分析
        cs_paths = _find_clip_contact_sheets(cs_dir, cid)
        cs_metrics = _analyze_contact_sheet_quality(cs_paths)
        if cs_metrics["analyzed"]:
            dark_r = float(cs_metrics["dark_frame_ratio"] or 0.0)
            over_r = float(cs_metrics["overexposed_frame_ratio"] or 0.0)
            bad_exp_r = min(1.0, dark_r + over_r)
            skew_deg = float(cs_metrics["horizon_skew_deg"] or 0.0)
            jitter_deg = float(cs_metrics["tilt_jitter_deg"] or 0.0)
            sharp = float(cs_metrics["mean_sharpness"] or 0.0)

            has_visual_defect = False
            if bad_exp_r >= 0.45:
                score -= 22.0
                has_visual_defect = True
                reasons.append(f"暗场/过曝帧占比高（{int(round(bad_exp_r * 100))}%）")
            elif bad_exp_r >= 0.25:
                score -= 10.0
                has_visual_defect = True
                reasons.append(f"局部曝光异常（{int(round(bad_exp_r * 100))}%）")

            if skew_deg >= 14.0:
                score -= 16.0
                has_visual_defect = True
                reasons.append(f"地平线明显倾斜（约 {skew_deg:.1f}°）")
            elif skew_deg >= 9.0:
                score -= 7.0
                has_visual_defect = True
                reasons.append(f"画面轻微倾斜（约 {skew_deg:.1f}°）")

            if jitter_deg >= 10.0:
                score -= 10.0
                has_visual_defect = True
                reasons.append(f"机位滚转晃动偏大（抖动 {jitter_deg:.1f}°）")

            if sharp < 6.0:
                score -= 18.0
                has_visual_defect = True
                reasons.append("画面模糊或疑似镜头遮挡")

            if not has_visual_defect and bad_exp_r < 0.1 and skew_deg < 7.0 and sharp >= 12.0:
                score += 8.0
                reasons.append("构图平稳曝光通透")

        # 4. 时长充足度与特殊画幅告警
        if dur < 3.5:
            score -= 22.0
            reasons.append(f"过短片段（{dur:.1f}s < 3.5s）")
        elif dur >= 8.0:
            score += 4.0

        if clip.get("is_360_insv"):
            score -= 35.0
            reasons.append("全景 .insv 素材需先重取景")
        if clip.get("freeframe_suspected"):
            score -= 15.0
            reasons.append("疑似 FreeFrame 非标准画幅")

        final_score = int(round(max(0.0, min(100.0, score))))
        if final_score >= 70:
            tier = "highlight"
        elif final_score >= 45:
            tier = "candidate"
        else:
            tier = "skip_suggested"

        if not reasons:
            reasons.append("常规可用骑行素材")

        scored_clips.append(
            {
                "clip_id": cid,
                "filename": fname,
                "duration_sec": round(dur, 2),
                "score": final_score,
                "curation_tier": tier,
                "reasons": reasons,
                "telemetry": {
                    "matched": avg_spd is not None,
                    "avg_speed_kmh": avg_spd,
                    "max_speed_kmh": max_spd,
                },
                "audio": {
                    "clean_ratio": clean_ratio,
                    "heavy_wind_ratio": heavy_wind_ratio,
                },
                "visual": {
                    "mean_visual_diff": mean_vdiff,
                    "contact_sheet_analyzed": cs_metrics["analyzed"],
                    "horizon_skew_deg": cs_metrics["horizon_skew_deg"],
                    "tilt_jitter_deg": cs_metrics["tilt_jitter_deg"],
                    "dark_frame_ratio": cs_metrics["dark_frame_ratio"],
                    "overexposed_frame_ratio": cs_metrics["overexposed_frame_ratio"],
                    "mean_sharpness": cs_metrics["mean_sharpness"],
                },
            }
        )

    curation_path = analysis_dir / "clip_curation.json"
    result: dict[str, Any] = {
        "episode_name": episode_name,
        "analyzed_at": now_iso(),
        "clip_count": len(scored_clips),
        "highlight_count": sum(1 for c in scored_clips if c["curation_tier"] == "highlight"),
        "candidate_count": sum(1 for c in scored_clips if c["curation_tier"] == "candidate"),
        "skip_suggested_count": sum(1 for c in scored_clips if c["curation_tier"] == "skip_suggested"),
        "clips": scored_clips,
        "per_clip_map": {c["clip_id"]: c for c in scored_clips},
        "report_rel_path": safe_rel_path(curation_path),
    }
    save_json(curation_path, result, raw_dirs=raw_dirs)
    emit_progress(progress_cb, 100, "素材精选与缺陷评分完成")
    return result
