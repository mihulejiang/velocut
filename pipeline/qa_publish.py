"""成片技术质检（ffprobe / EBU R128 / 6点抽帧）、发布素材包（章节+CC-BY+封面）、FCPXML 1.10 导出与 02_work 安全清理。"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import uuid

_STDLIB_SUBPROCESS_RUN = subprocess.run


def _run_qa_cmd(
    cmd: list[str],
    *,
    episode_name: str,
    text: bool = True,
) -> Any:
    """执行 QA / 发布子进程：生产走可中止封装，单元测试 mock subprocess.run 时仍兼容透传。"""
    if subprocess.run is not _STDLIB_SUBPROCESS_RUN:
        return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=text)
    return _config.run_cancellable_subprocess(cmd, episode_name=episode_name, text=text)
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote
from xml.sax.saxutils import escape as xml_escape

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from pipeline import config as _config
from pipeline.beat_sync import list_bgm_catalog
from pipeline.config import (
    BGM_DIR,
    FFMPEG_BIN,
    FFPROBE_BIN,
    assert_not_raw_write,
    detect_camera_label,
    emit_progress,
    load_hud_config,
    load_json,
    next_version_path,
    now_iso,
    safe_rel_path,
    save_json,
    system_font_candidates,
)
from pipeline.episode_store import (
    append_production_log,
    get_episode_dir,
    get_export_music,
    remember_export_version,
    get_episode_state,
    load_shotlist,
    update_episode_state,
)


def _format_timestamp(sec: float) -> str:
    s = max(0, int(round(sec)))
    h = s // 3600
    m = (s % 3600) // 60
    rem = s % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{rem:02d}"
    return f"{m:02d}:{rem:02d}"


def _parse_fps(rate_str: str | None) -> float:
    if not rate_str:
        return 0.0
    if "/" in rate_str:
        n, d = rate_str.split("/", 1)
        try:
            den = float(d)
            return float(n) / den if den != 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(rate_str)
    except ValueError:
        return 0.0


def _find_black_grid_component(
    gray: np.ndarray,
) -> tuple[float, bool, bool, dict[str, Any]]:
    """分析 4x4 网格中的纯黑均匀连通块，返回 (black_area_ratio, adjacent_textured, sharp_rect_discontinuity, details)。"""
    h, w = gray.shape
    row_edges = [int(round(r * h / 4.0)) for r in range(5)]
    col_edges = [int(round(c * w / 4.0)) for c in range(5)]
    is_black = np.zeros((4, 4), dtype=bool)
    is_textured = np.zeros((4, 4), dtype=bool)

    for r in range(4):
        y0, y1 = row_edges[r], row_edges[r + 1]
        for c in range(4):
            x0, x1 = col_edges[c], col_edges[c + 1]
            tile = gray[y0:y1, x0:x1]
            if tile.size == 0:
                continue
            m = float(np.mean(tile))
            s = float(np.std(tile))
            is_black[r, c] = m < 2.5 and s < 1.5
            is_textured[r, c] = m >= 12.0 and s >= 4.0

    visited = np.zeros((4, 4), dtype=bool)
    components: list[list[tuple[int, int]]] = []
    for r in range(4):
        for c in range(4):
            if not is_black[r, c] or visited[r, c]:
                continue
            stack = [(r, c)]
            visited[r, c] = True
            comp: list[tuple[int, int]] = []
            while stack:
                cr, cc = stack.pop()
                comp.append((cr, cc))
                for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    nr, nc = cr + dr, cc + dc
                    if 0 <= nr < 4 and 0 <= nc < 4 and is_black[nr, nc] and not visited[nr, nc]:
                        visited[nr, nc] = True
                        stack.append((nr, nc))
            components.append(comp)

    if not components:
        return 0.0, False, False, {}

    comp = max(components, key=len)
    grid_ratio = len(comp) / 16.0
    if len(comp) < 3:
        return grid_ratio, False, False, {}

    rs = [rc[0] for rc in comp]
    cs = [rc[1] for rc in comp]
    r0, r1 = min(rs), max(rs)
    c0, c1 = min(cs), max(cs)
    bbox_cells = (r1 - r0 + 1) * (c1 - c0 + 1)
    rect_fill = len(comp) / float(bbox_cells)

    ref_y0, ref_y1 = row_edges[r0], row_edges[r1 + 1]
    ref_x0, ref_x1 = col_edges[c0], col_edges[c1 + 1]

    if rect_fill >= 0.75:
        if c1 < 3:
            strip = gray[ref_y0:ref_y1, ref_x1:w]
            if strip.size > 0:
                cm = strip.mean(axis=0)
                cs_arr = strip.std(axis=0)
                adv = 0
                while adv < len(cm) and cm[adv] < 2.5 and cs_arr[adv] < 1.5:
                    adv += 1
                ref_x1 += adv
        if c0 > 0:
            strip = gray[ref_y0:ref_y1, 0:ref_x0]
            if strip.size > 0:
                cm = strip.mean(axis=0)
                cs_arr = strip.std(axis=0)
                adv = 0
                while adv < len(cm) and cm[len(cm) - 1 - adv] < 2.5 and cs_arr[len(cm) - 1 - adv] < 1.5:
                    adv += 1
                ref_x0 -= adv
        if r1 < 3:
            strip = gray[ref_y1:h, ref_x0:ref_x1]
            if strip.size > 0:
                rm = strip.mean(axis=1)
                rs_arr = strip.std(axis=1)
                adv = 0
                while adv < len(rm) and rm[adv] < 2.5 and rs_arr[adv] < 1.5:
                    adv += 1
                ref_y1 += adv
        if r0 > 0:
            strip = gray[0:ref_y0, ref_x0:ref_x1]
            if strip.size > 0:
                rm = strip.mean(axis=1)
                rs_arr = strip.std(axis=1)
                adv = 0
                while adv < len(rm) and rm[len(rm) - 1 - adv] < 2.5 and rs_arr[len(rm) - 1 - adv] < 1.5:
                    adv += 1
                ref_y0 -= adv

    refined_ratio = (
        ((ref_y1 - ref_y0) * (ref_x1 - ref_x0)) / float(h * w)
        if rect_fill >= 0.75
        else grid_ratio
    )
    black_area_ratio = min(1.0, max(grid_ratio, refined_ratio))
    if black_area_ratio < 0.20 or black_area_ratio >= 0.95:
        return black_area_ratio, False, False, {}

    comp_set = set(comp)
    direct_neighbors: set[tuple[int, int]] = set()
    for cr, cc in comp:
        for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            nr, nc = cr + dr, cc + dc
            if 0 <= nr < 4 and 0 <= nc < 4 and (nr, nc) not in comp_set:
                direct_neighbors.add((nr, nc))

    adj_textured = any(is_textured[nr, nc] for nr, nc in direct_neighbors)
    outside_mask = np.ones((h, w), dtype=bool)
    if rect_fill >= 0.75:
        outside_mask[ref_y0:ref_y1, ref_x0:ref_x1] = False
    else:
        for cr, cc in comp:
            outside_mask[row_edges[cr]:row_edges[cr + 1], col_edges[cc]:col_edges[cc + 1]] = False
    outside_pixels = gray[outside_mask]
    outside_mean = float(np.mean(outside_pixels)) if outside_pixels.size > 0 else 0.0
    outside_std = float(np.std(outside_pixels)) if outside_pixels.size > 0 else 0.0
    if not adj_textured and outside_pixels.size > 0 and outside_mean >= 12.0 and outside_std >= 4.0:
        adj_textured = True

    sharp = False
    if rect_fill >= 0.75:
        pad = max(1, min(6, min(w, h) // 60))
        band = max(4, min(20, min(w, h) // 16))
        if ref_x1 < w - pad - 2:
            in_b = gray[ref_y0:ref_y1, max(ref_x0, ref_x1 - pad - band):max(ref_x0 + 1, ref_x1 - pad)]
            out_b = gray[ref_y0:ref_y1, min(w - 1, ref_x1 + pad):min(w, ref_x1 + pad + band)]
            if in_b.size > 0 and out_b.size > 0 and float(np.mean(in_b)) < 2.5 and float(np.mean(out_b)) >= 10.0:
                sharp = True
        if not sharp and ref_x0 > pad + 2:
            in_b = gray[ref_y0:ref_y1, min(ref_x1 - 1, ref_x0 + pad):min(ref_x1, ref_x0 + pad + band)]
            out_b = gray[ref_y0:ref_y1, max(0, ref_x0 - pad - band):max(1, ref_x0 - pad)]
            if in_b.size > 0 and out_b.size > 0 and float(np.mean(in_b)) < 2.5 and float(np.mean(out_b)) >= 10.0:
                sharp = True
        if not sharp and ref_y1 < h - pad - 2:
            in_b = gray[max(ref_y0, ref_y1 - pad - band):max(ref_y0 + 1, ref_y1 - pad), ref_x0:ref_x1]
            out_b = gray[min(h - 1, ref_y1 + pad):min(h, ref_y1 + pad + band), ref_x0:ref_x1]
            if in_b.size > 0 and out_b.size > 0 and float(np.mean(in_b)) < 2.5 and float(np.mean(out_b)) >= 10.0:
                sharp = True
        if not sharp and ref_y0 > pad + 2:
            in_b = gray[min(ref_y1 - 1, ref_y0 + pad):min(ref_y1, ref_y0 + pad + band), ref_x0:ref_x1]
            out_b = gray[max(0, ref_y0 - pad - band):max(1, ref_y0 - pad), ref_x0:ref_x1]
            if in_b.size > 0 and out_b.size > 0 and float(np.mean(in_b)) < 2.5 and float(np.mean(out_b)) >= 10.0:
                sharp = True

    return (
        black_area_ratio,
        adj_textured,
        sharp,
        {
            "detector": "grid_4x4",
            "black_cells": len(comp),
            "grid_cells_total": 16,
            "rect_fill": round(rect_fill, 3),
            "adjacent_mean_luma": round(outside_mean, 2),
            "adjacent_std_luma": round(outside_std, 2),
        },
    )


def _find_black_vertical_strip(
    gray: np.ndarray,
) -> tuple[float, bool, bool, dict[str, Any]]:
    """检测左右边缘连续纯黑竖条（宽度 >= 15%），捕捉局部底图瓦片缺失黑边。"""
    _, w = gray.shape
    col_mean = gray.mean(axis=0)
    col_std = gray.std(axis=0)
    pad = max(1, min(6, w // 60))
    band = max(4, min(20, w // 16))

    best: tuple[float, bool, bool, dict[str, Any]] = (0.0, False, False, {})

    left_w = 0
    while left_w < w and col_mean[left_w] < 2.5 and col_std[left_w] < 1.5:
        left_w += 1
    left_frac = left_w / float(w)
    if 0.15 <= left_frac < 0.95:
        strip = gray[:, :left_w]
        adj_start = min(w - 1, left_w + pad)
        adj_region = gray[:, adj_start:]
        if (
            strip.size > 0
            and adj_region.size > 0
            and float(np.mean(strip)) < 2.5
            and float(np.std(strip)) < 1.5
            and float(np.mean(adj_region)) >= 12.0
            and float(np.std(adj_region)) >= 4.0
        ):
            in_band = gray[:, max(0, left_w - pad - band):max(1, left_w - pad)]
            out_band = gray[:, adj_start:min(w, adj_start + band)]
            sharp = (
                in_band.size > 0
                and out_band.size > 0
                and float(np.mean(in_band)) < 2.5
                and float(np.mean(out_band)) >= 10.0
            )
            best = (
                left_frac,
                True,
                sharp,
                {
                    "detector": "left_vertical_strip",
                    "strip_width_ratio": round(left_frac, 4),
                    "strip_mean_luma": round(float(np.mean(strip)), 2),
                    "adjacent_mean_luma": round(float(np.mean(adj_region)), 2),
                    "adjacent_std_luma": round(float(np.std(adj_region)), 2),
                },
            )

    right_w = 0
    while right_w < w and col_mean[w - 1 - right_w] < 2.5 and col_std[w - 1 - right_w] < 1.5:
        right_w += 1
    right_frac = right_w / float(w)
    if 0.15 <= right_frac < 0.95 and right_frac > best[0]:
        rx0 = w - right_w
        strip = gray[:, rx0:]
        adj_end = max(1, rx0 - pad)
        adj_region = gray[:, :adj_end]
        if (
            strip.size > 0
            and adj_region.size > 0
            and float(np.mean(strip)) < 2.5
            and float(np.std(strip)) < 1.5
            and float(np.mean(adj_region)) >= 12.0
            and float(np.std(adj_region)) >= 4.0
        ):
            in_band = gray[:, min(w - 1, rx0 + pad):min(w, rx0 + pad + band)]
            out_band = gray[:, max(0, adj_end - band):adj_end]
            sharp = (
                in_band.size > 0
                and out_band.size > 0
                and float(np.mean(in_band)) < 2.5
                and float(np.mean(out_band)) >= 10.0
            )
            best = (
                right_frac,
                True,
                sharp,
                {
                    "detector": "right_vertical_strip",
                    "strip_width_ratio": round(right_frac, 4),
                    "strip_mean_luma": round(float(np.mean(strip)), 2),
                    "adjacent_mean_luma": round(float(np.mean(adj_region)), 2),
                    "adjacent_std_luma": round(float(np.std(adj_region)), 2),
                },
            )

    return best


def detect_frame_visual_anomalies(
    image_path: Path,
    *,
    time_sec: float,
    total_duration_sec: float,
) -> list[dict[str, Any]]:
    """对单张 QA 截图执行自动化视觉异常检测（中段黑帧掉帧、片头缺瓦片黑块、严重过曝）。"""
    path = Path(image_path)
    if not path.is_file():
        return []
    try:
        with Image.open(path) as im:
            gray = np.asarray(im.convert("L"), dtype=np.float32)
    except OSError:
        return []
    if gray.size == 0 or gray.ndim != 2:
        return []

    h, w = gray.shape
    mean_luma = float(np.mean(gray))
    std_luma = float(np.std(gray))
    anomalies: list[dict[str, Any]] = []

    # 1. 非渐入渐出中段黑帧掉帧检测（0.08 * dur <= t <= 0.92 * dur）
    if total_duration_sec > 0.0 and (0.08 * total_duration_sec) <= time_sec <= (0.92 * total_duration_sec):
        if mean_luma < 5.0:
            anomalies.append(
                {
                    "type": "black_frame_dropout",
                    "severity": "error",
                    "frame": path.name,
                    "time_sec": round(float(time_sec), 3),
                    "message": (
                        f"视频中段检测到黑帧掉帧（{path.name} @ {time_sec:.2f}s，"
                        f"mean_luma={mean_luma:.2f} < 5.0）"
                    ),
                    "metrics": {
                        "mean_luma": round(mean_luma, 2),
                        "std_luma": round(std_luma, 2),
                    },
                }
            )

    # 2. 片头地图缺瓦片 / 纯黑矩形缺块检测（t <= 10.0s）
    if time_sec <= 10.0 and h >= 16 and w >= 16:
        g_ratio, g_adj, g_sharp, g_meta = _find_black_grid_component(gray)
        s_ratio, s_adj, s_sharp, s_meta = _find_black_vertical_strip(gray)
        grid_hit = g_ratio >= 0.20 and g_adj
        strip_hit = s_ratio >= 0.15 and s_adj
        if grid_hit or strip_hit:
            eff_g_ratio = g_ratio if grid_hit else 0.0
            eff_s_ratio = s_ratio if strip_hit else 0.0
            black_area_ratio = max(eff_g_ratio, eff_s_ratio)
            sharp = (g_sharp if grid_hit else False) or (s_sharp if strip_hit else False)
            severity = "error" if (sharp and black_area_ratio >= 0.20) else "warning"
            chosen_meta = s_meta if (strip_hit and eff_s_ratio >= eff_g_ratio) else g_meta
            anomalies.append(
                {
                    "type": "missing_tile_or_black_block",
                    "severity": severity,
                    "frame": path.name,
                    "time_sec": round(float(time_sec), 3),
                    "message": (
                        f"片头帧检测到疑似缺瓦片/纯黑矩形缺块（{path.name} @ {time_sec:.2f}s，"
                        f"黑块占比 {black_area_ratio * 100.0:.1f}%）"
                    ),
                    "metrics": {
                        "black_area_ratio": round(black_area_ratio, 4),
                        "sharp_discontinuity": sharp,
                        **chosen_meta,
                    },
                }
            )

    # 3. 严重过曝 / 高光裁切检测（> 45% 像素亮度 >= 252）
    clipped_ratio = float(np.mean(gray >= 252.0))
    if clipped_ratio > 0.45:
        anomalies.append(
            {
                "type": "severe_overexposure",
                "severity": "warning",
                "frame": path.name,
                "time_sec": round(float(time_sec), 3),
                "message": (
                    f"检测到严重过曝/高光裁切（{path.name} @ {time_sec:.2f}s，"
                    f"{clipped_ratio * 100.0:.1f}% 像素亮度 >= 252）"
                ),
                "metrics": {
                    "clipped_ratio": round(clipped_ratio, 4),
                    "mean_luma": round(mean_luma, 2),
                },
            }
        )

    return anomalies


def run_video_qa(
    episode_name: str,
    export_filename: str,
    progress_cb: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """对 03_export/<export_filename> 执行 ffprobe 检验、EBU R128 响度实测、6 点关键帧与片头帧抽帧及视觉异常检测。"""
    ep_dir = get_episode_dir(episode_name)
    if "/" in export_filename or "\\" in export_filename or ".." in export_filename:
        raise ValueError(f"非法导出文件名：{export_filename!r}")
    video_path = ep_dir / "03_export" / export_filename
    if not video_path.is_file():
        raise FileNotFoundError(f"待检成片不存在：{video_path}")

    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None

    emit_progress(progress_cb, 15, "执行 ffprobe 流参数与音画时长偏差检验...")

    probe_proc = _run_qa_cmd(
        [
            FFPROBE_BIN,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(video_path),
        ],
        episode_name=episode_name,
        text=True,
    )
    if probe_proc.returncode != 0 or not probe_proc.stdout.strip():
        raise RuntimeError(f"ffprobe 检验失败：{export_filename}")
    info = json.loads(probe_proc.stdout)
    streams = info.get("streams", []) or []
    fmt = info.get("format", {}) or {}
    vs = next((s for s in streams if s.get("codec_type") == "video"), {})
    as_ = next((s for s in streams if s.get("codec_type") == "audio"), {})

    v_dur = float(vs.get("duration") or fmt.get("duration") or 0.0)
    a_dur = float(as_.get("duration") or 0.0) if as_ else 0.0
    av_diff_sec = round(abs(v_dur - a_dur), 4) if as_ else 0.0
    v_fps = round(_parse_fps(vs.get("avg_frame_rate") or vs.get("r_frame_rate")), 3)
    bit_rate_kbps = round(float(vs.get("bit_rate") or fmt.get("bit_rate") or 0.0) / 1000.0, 1)

    emit_progress(progress_cb, 45, "执行 EBU R128 响度与真峰值实测...")

    ebur_proc = _run_qa_cmd(
        [
            FFMPEG_BIN,
            "-hide_banner",
            "-i",
            str(video_path),
            "-af",
            "ebur128=peak=true",
            "-f",
            "null",
            "-",
        ],
        episode_name=episode_name,
        text=True,
    )
    ebur_text = ebur_proc.stderr or ""
    summary_idx = ebur_text.rfind("Summary:")
    summary_block = ebur_text[summary_idx:] if summary_idx != -1 else ebur_text

    def _extract_float(pattern: str) -> float | None:
        m = re.search(pattern, summary_block)
        return float(m.group(1)) if m else None

    integrated_lufs = _extract_float(r"I:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*LUFS")
    lra_lu = _extract_float(r"LRA:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*LU")
    true_peak_dbfs = _extract_float(r"Peak:\s*(-?[0-9]+(?:\.[0-9]+)?)\s*dBFS")

    emit_progress(progress_cb, 72, "抽取 6 个关键时间点与片头检测帧 QA 截图并执行视觉异常检测...")

    stem_tag = video_path.stem.replace("-", "_")
    qa_dir = ep_dir / "02_work" / f"qa_{stem_tag}"
    assert_not_raw_write(qa_dir, raw_dirs=raw_dirs)
    qa_dir.mkdir(parents=True, exist_ok=True)

    ratios = [0.04, 0.20, 0.38, 0.58, 0.78, 0.95]
    qa_frames: list[dict[str, Any]] = []
    black_frames: list[str] = []
    visual_anomalies: list[dict[str, Any]] = []
    standard_frame_count = 0

    for idx, r in enumerate(ratios, start=1):
        if _config.is_cancelled(episode_name):
            raise RuntimeError("任务已被用户中止")
        ts = round(max(0.1, min(max(0.1, v_dur - 0.15), v_dur * r)), 3)
        out_jpg = qa_dir / f"qa_{idx:02d}_t{int(round(ts))}s.jpg"
        assert_not_raw_write(out_jpg, raw_dirs=raw_dirs)
        _run_qa_cmd(
            [
                FFMPEG_BIN,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                f"{ts:.3f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(out_jpg),
            ],
            episode_name=episode_name,
            text=False,
        )
        mean_luma = None
        if out_jpg.is_file():
            standard_frame_count += 1
            try:
                with Image.open(out_jpg) as im:
                    gray = np.asarray(im.convert("L"), dtype=np.float32)
                    mean_luma = round(float(np.mean(gray)), 1)
                    if mean_luma < 3.0:
                        black_frames.append(out_jpg.name)
            except OSError:
                pass
            visual_anomalies.extend(
                detect_frame_visual_anomalies(out_jpg, time_sec=ts, total_duration_sec=v_dur)
            )
            qa_frames.append(
                {
                    "index": idx,
                    "time_sec": ts,
                    "name": out_jpg.name,
                    "rel_path": safe_rel_path(out_jpg),
                    "mean_luma": mean_luma,
                }
            )

    # 额外抽取 1 张片头早期检测帧（t = min(2.5, duration * 0.05)），专检地图底图缺瓦片/黑块
    intro_ts_raw = min(2.5, v_dur * 0.05) if v_dur > 0.0 else 0.1
    intro_ts = round(max(0.1, min(max(0.1, v_dur - 0.15), intro_ts_raw)), 3)
    intro_jpg = qa_dir / f"qa_intro_t{intro_ts:.1f}s.jpg"
    assert_not_raw_write(intro_jpg, raw_dirs=raw_dirs)
    _run_qa_cmd(
        [
            FFMPEG_BIN,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{intro_ts:.3f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(intro_jpg),
        ],
        episode_name=episode_name,
        text=False,
    )
    if intro_jpg.is_file():
        intro_mean_luma = None
        try:
            with Image.open(intro_jpg) as im:
                gray_intro = np.asarray(im.convert("L"), dtype=np.float32)
                intro_mean_luma = round(float(np.mean(gray_intro)), 1)
        except OSError:
            pass
        visual_anomalies.extend(
            detect_frame_visual_anomalies(intro_jpg, time_sec=intro_ts, total_duration_sec=v_dur)
        )
        qa_frames.append(
            {
                "index": 0,
                "label": "intro_check",
                "time_sec": intro_ts,
                "name": intro_jpg.name,
                "rel_path": safe_rel_path(intro_jpg),
                "mean_luma": intro_mean_luma,
            }
        )

    warnings: list[str] = []
    av_ok = av_diff_sec <= 0.08
    if not av_ok:
        warnings.append(f"音画时长偏差偏大：{av_diff_sec:.4f}s（阈值 <= 0.08s）")

    lufs_ok = integrated_lufs is not None and (-16.0 <= integrated_lufs <= -12.0)
    if not lufs_ok:
        warnings.append(f"综合响度超出推荐范围：{integrated_lufs} LUFS（目标 -14.0 ± 2.0 LUFS）")

    tp_ok = true_peak_dbfs is not None and true_peak_dbfs <= -1.0
    if not tp_ok:
        warnings.append(f"真峰值偏高：{true_peak_dbfs} dBFS（目标 <= -1.0 dBTP）")

    frames_ok = standard_frame_count == len(ratios) and not black_frames
    if black_frames:
        warnings.append(f"检测到疑似黑帧：{', '.join(black_frames)}")

    visual_errors = [a for a in visual_anomalies if a.get("severity") == "error"]
    for anom in visual_errors:
        warnings.append(str(anom.get("message") or f"视觉异常：{anom.get('type')}"))
    visual_ok = len(visual_errors) == 0

    passed = bool(vs and as_ and av_ok and lufs_ok and tp_ok and frames_ok and visual_ok)

    report = {
        "episode_name": episode_name,
        "export_filename": export_filename,
        "export_rel_path": safe_rel_path(video_path),
        "checked_at": now_iso(),
        "passed": passed,
        "warnings": warnings,
        "visual_anomalies": visual_anomalies,
        "video": {
            "width": int(vs.get("width") or 0),
            "height": int(vs.get("height") or 0),
            "fps": v_fps,
            "vcodec": vs.get("codec_name"),
            "profile": vs.get("profile"),
            "pix_fmt": vs.get("pix_fmt"),
            "color_space": vs.get("color_space"),
            "color_transfer": vs.get("color_transfer"),
            "color_primaries": vs.get("color_primaries"),
            "duration_sec": round(v_dur, 4),
            "nb_frames": int(vs.get("nb_frames") or 0),
            "bit_rate_kbps": bit_rate_kbps,
        },
        "audio": {
            "acodec": as_.get("codec_name"),
            "sample_rate": int(as_.get("sample_rate") or 0),
            "channels": int(as_.get("channels") or 0),
            "duration_sec": round(a_dur, 4),
        },
        "av_diff_sec": av_diff_sec,
        "loudness": {
            "integrated_lufs": integrated_lufs,
            "lra_lu": lra_lu,
            "true_peak_dbfs": true_peak_dbfs,
        },
        "qa_frames": qa_frames,
    }

    report_path = qa_dir / "qa_report.json"
    report["qa_report_rel_path"] = safe_rel_path(report_path)
    save_json(report_path, report, raw_dirs=raw_dirs)

    emit_progress(progress_cb, 100, "成片技术 QA 完成")
    return report


def generate_publish_kit(
    episode_name: str,
    export_filename: str | None = None,
    intro_offset_sec: float | None = None,
    *,
    copy_only: bool = False,
    source_shotlist: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """生成发布包。派生只取文案，避免覆盖主流程的发布包与封面。"""
    ep_dir = get_episode_dir(episode_name)
    export_dir = ep_dir / "03_export"
    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None

    target_video: Path | None = None
    if export_filename:
        target_video = _export_file(ep_dir, export_filename)
    else:
        for kind in ("final", "preview", "vertical"):
            versions = []
            for candidate in export_dir.glob(f"{kind}-v*.mp4"):
                match = re.fullmatch(rf"{kind}-v(\d+)\.mp4", candidate.name)
                if match and candidate.is_file():
                    versions.append((int(match.group(1)), candidate))
            if versions:
                target_video = max(versions)[1]
                break

    climb = state.get("workflow") == "climb"
    if climb and target_video:
        # 爬坡只有片尾成绩卡。按目标版本的快照分章，不用总片长反推片头。
        plan = (state.get("export_plans") or {}).get(target_video.name) or {}
        source_shotlist = plan.get("shotlist") or source_shotlist
        intro_offset_sec = 0.0
    shotlist = source_shotlist if source_shotlist is not None else load_shotlist(episode_name)[0]
    selection = (shotlist or {}).get("segment") if climb else None
    shots = (shotlist or {}).get("shots", []) if isinstance(shotlist, dict) else []
    telemetry = load_json(ep_dir / "01_analysis" / "telemetry_summary.json", default=None)

    # 自动对齐含片头轨迹/数据卡时的真实成片章节与封面时间偏移
    eff_intro_offset = 0.0
    actual_video_dur: float | None = None
    if target_video and target_video.is_file():
        try:
            p_dur = subprocess.run(
                [FFPROBE_BIN, "-v", "quiet", "-print_format", "json", "-show_format", str(target_video)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            if p_dur.returncode == 0 and p_dur.stdout.strip():
                actual_video_dur = float((json.loads(p_dur.stdout).get("format") or {}).get("duration") or 0.0)
        except Exception:
            actual_video_dur = None
    if intro_offset_sec is not None:
        eff_intro_offset = max(0.0, float(intro_offset_sec))
    elif actual_video_dur and shots:
        shots_end = max(float(s.get("timeline_out_sec", 0.0)) for s in shots)
        delta = actual_video_dur - shots_end
        if delta >= 1.5:
            eff_intro_offset = round(delta, 2)

    # 1. 提取各幕起始时间生成章节时间戳
    chapters: list[dict[str, Any]] = []
    if eff_intro_offset >= 1.5:
        chapters.append({"time_sec": 0.0, "timestamp": "00:00", "title": "轨迹开场与行程概览"})
    seen_acts: set[str] = set()
    for s in shots:
        act = str(s.get("act") or "Main").strip()
        if act not in seen_acts:
            seen_acts.add(act)
            t_in = float(s.get("timeline_in_sec", 0.0)) + eff_intro_offset
            chapters.append({"time_sec": round(t_in, 2), "timestamp": _format_timestamp(t_in), "title": act})
    if selection and shots:
        card_start = float(shots[-1]["timeline_out_sec"])
        chapters = [
            {"time_sec": 0.0, "timestamp": "00:00", "title": selection["name"]},
            {"time_sec": card_start, "timestamp": _format_timestamp(card_start), "title": "赛段成绩卡"},
        ]
    if not chapters:
        chapters.append({"time_sec": 0.0, "timestamp": "00:00", "title": "骑行正片"})

    # 2. 匹配 assets/bgm/catalog.json 生成强制 CC-BY 署名
    name = target_video.name if target_video else ""
    bgm_meta = get_export_music(ep_dir, state, name)
    legacy = bgm_meta is None
    if legacy:
        bgm_meta = (shotlist or {}).get("bgm") or {}
    bgm_file_name = Path(str(bgm_meta.get("file") or "")).name
    bgm_title = str(bgm_meta.get("track") or "").strip() or bgm_file_name
    # A user file can share a basename with a completely different catalog recording.
    declared = Path(str(bgm_meta.get("file") or ""))
    use_catalog = bgm_meta.get("file_source") != "external" and (
        not declared.is_absolute() or declared.resolve() == (_config.BGM_DIR / declared.name).resolve()
    )
    cat = list_bgm_catalog() if use_catalog else {}
    matched_track = None
    for t in cat.get("tracks", []):
        if (bgm_file_name and t.get("filename") == bgm_file_name) or (
            not bgm_file_name and bgm_title and str(t.get("title", "")).lower() == bgm_title.lower()
        ):
            # A legacy basename alone cannot override conflicting credits recorded for this mix.
            if not bgm_meta.get("file_source") and any(
                bgm_meta.get(key) and t.get(key) and bgm_meta[key] != t[key] for key in ("artist", "license")
            ):
                continue
            matched_track = t
            break

    if matched_track:
        music_credit = {
            "track": str(matched_track.get("title") or "").strip() or bgm_title,
            "artist": matched_track.get("artist"),
            "license": matched_track.get("license"),
            "attribution_required": "CC0" not in str(matched_track.get("license", "")),
            "attribution_text": matched_track.get("attribution"),
            "source_page": matched_track.get("source_page"),
        }
    elif bgm_title:
        music_credit = {
            "track": bgm_title,
            "artist": bgm_meta.get("artist", "Unknown"),
            "license": bgm_meta.get("license", "请核实许可"),
            "attribution_required": "CC0" not in str(bgm_meta.get("license", "")),
            "attribution_text": bgm_meta.get("attribution") or f"Music: '{bgm_title}' by {bgm_meta.get('artist', 'Unknown')} ({bgm_meta.get('license', '')})",
            "source_page": bgm_meta.get("source_page") or "",
        }
    elif bgm_meta.get("inherited_audio"):
        music_credit = {
            "track": "原混音配乐待核实", "artist": "", "license": "", "attribution_required": False,
            "attribution_text": "请核对源版本中的配乐与署名。", "source_page": "",
        }
    elif not legacy:
        music_credit = {
            "track": "未添加 BGM", "artist": "", "license": "", "attribution_required": False,
            "attribution_text": "本版未添加背景音乐。", "source_page": "",
        }
    else:
        music_credit = {
            "track": "未记录",
            "artist": "",
            "license": "",
            "attribution_required": False,
            "attribution_text": "（本期未记录 BGM 曲目）",
            "source_page": "",
        }

    if bgm_meta.get("inherited_audio"):
        music_credit["note"] = "源版本的混合音轨已保留，该音轨中可能已有配乐，署名前请复核。"
    elif legacy:
        music_credit["note"] = "此版本没有独立配乐记录，以上信息来自当前分镜，请对照成片核实。"

    # 3. 抽取 3 张高光封面图至 03_export/covers/
    covers: list[dict[str, Any]] = []
    if not copy_only and target_video and target_video.is_file():
        covers_dir = export_dir / "covers"
        assert_not_raw_write(covers_dir, raw_dirs=raw_dirs)
        covers_dir.mkdir(parents=True, exist_ok=True)
        total_sec = float((shotlist or {}).get("actual_total_sec") or 60.0)

        # 优先挑最长高潮镜头中点、前半高潮与开场亮眼时刻
        pick_times: list[tuple[float, str]] = []
        if shots:
            ranked = sorted(shots, key=lambda x: -float(x.get("out_dur_sec", 0.0)))
            for idx_r, sh in enumerate(ranked[:3]):
                mid = (float(sh.get("timeline_in_sec", 0.0)) + float(sh.get("timeline_out_sec", 0.0))) * 0.5 + eff_intro_offset
                pick_times.append((round(mid, 2), f"{sh.get('shot_id', f'H{idx_r+1}')} · {sh.get('act', '')}"))
            pick_times.sort(key=lambda x: x[0])
        else:
            pick_times = [
                (round(total_sec * 0.15, 2), "开场高光"),
                (round(total_sec * 0.55, 2), "中段巡航"),
                (round(total_sec * 0.80, 2), "落日高潮"),
            ]

        for idx, (ts, label) in enumerate(pick_times[:3], start=1):
            if _config.is_cancelled(episode_name):
                raise RuntimeError("任务已被用户中止")
            cov_jpg = covers_dir / f"cover_{idx:02d}.jpg"
            assert_not_raw_write(cov_jpg, raw_dirs=raw_dirs)
            _run_qa_cmd(
                [
                    FFMPEG_BIN,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    f"{max(0.1, ts):.2f}",
                    "-i",
                    str(target_video),
                    "-frames:v",
                    "1",
                    "-q:v",
                    "2",
                    str(cov_jpg),
                ],
                episode_name=episode_name,
                text=False,
            )
            if cov_jpg.is_file():
                covers.append(
                    {
                        "index": idx,
                        "time_sec": ts,
                        "label": label,
                        "name": cov_jpg.name,
                        "rel_path": safe_rel_path(cov_jpg),
                    }
                )

    tel_summary = (telemetry or {}).get("summary") if isinstance(telemetry, dict) else None
    media_inv = load_json(ep_dir / "01_analysis" / "media_inventory.json", default=None)
    camera_label = detect_camera_label(media_inv)
    pov_suffix = f"{camera_label} 纯享破风第一视角" if camera_label else "骑行第一视角纯享破风"

    # 4. 组装 Markdown 与 JSON 发布包
    md_lines = [
        f"# {episode_name} · 发布素材包（Publish Kit）",
        "",
        f"- **成片文件**：`{target_video.name if target_video else '未导出'}`",
        f"- **生成时间**：`{now_iso()}`",
        "",
        "## 一、建议标题（可直接选用或微调）",
        f"1. `{episode_name.replace('_', ' ')} | {pov_suffix}`",
        f"2. `全原速通透 HDR 骑行实录 · {episode_name.replace('_', ' ')}`",
        "",
        *(["## 简介", f"{episode_name.replace('_', ' ')}。{pov_suffix}，{len(shots)} 个镜头记录沿途变化。", ""]
          if copy_only else []),
        "## 二、视频章节时间戳（YouTube / B 站简介直贴）",
    ]
    for ch in chapters:
        md_lines.append(f"- `{ch['timestamp']}` {ch['title']}")

    if copy_only:
        # 本地自有音频、未记录的旧混音与 CC-BY 的要求不同，照录本版的授权和署名。
        md_lines.extend(["", "## 配乐与署名"])
        if music_credit.get("note"):
            md_lines.append(music_credit["note"])
        if bgm_title:
            md_lines.append(f"- 曲目　{music_credit['track']}")
            if music_credit.get("artist"):
                md_lines.append(f"- 作者　{music_credit['artist']}")
            md_lines.append(f"- 许可　{music_credit.get('license') or '请核实许可'}")
            if music_credit.get("source_page"):
                md_lines.append(f"- 来源　{music_credit['source_page']}")
        if music_credit.get("attribution_text"):
            md_lines.extend(["", music_credit["attribution_text"]])
        return {"markdown_content": "\n".join(md_lines) + "\n", "music_credit": music_credit}

    if selection:
        st = selection["stats"]
        md_lines.extend([
            "", "## 三、赛段数据摘要",
            f"- {selection['name']} · {st['distance_km']:g} km · 爬升 {st['ascent_m']:g} m · 均坡 {st['avg_grade_pct']:g}%",
            f"- 用时 {st['duration_sec']:g} s · 均速 {st['avg_speed_kmh']:g} km/h · VAM {st['vam']:g} m/h",
            f"- 素材覆盖 {selection['coverage_ratio']:.2%}",
        ])
    elif tel_summary:
        md_lines.extend(
            [
                "",
                "## 三、骑行数据摘要",
                f"- **总里程**：`{tel_summary.get('total_distance_km', 0)} km`",
                f"- **最高时速 / 均速**：`{tel_summary.get('max_speed_kmh', 0)} km/h` / `{tel_summary.get('moving_avg_speed_kmh', 0)} km/h`",
                f"- **累计爬升 / 最大坡度**：`{tel_summary.get('total_ascent_m', 0)} m` / `{tel_summary.get('max_grade_pct', 0)}%`",
            ]
        )

    md_lines.extend(
        [
            "",
            "## 四、BGM 版权与公开署名（CC-BY 合规必贴）",
            *([music_credit["note"]] if "note" in music_credit else []),
            f"- **曲目**：{music_credit.get('track')} — {music_credit.get('artist')}",
            *([f"- **许可协议**：`{music_credit['license']}`（{'必须公开署名' if music_credit['attribution_required'] else '免署名'}）"]
              if music_credit.get("license") else []),
            "",
            "```text",
            str(music_credit.get("attribution_text") or ""),
            "```",
            "",
            "## 五、高光封面候选帧",
        ]
    )
    for cov in covers:
        md_lines.append(f"- 封面 {cov['index']}（`{_format_timestamp(cov['time_sec'])}` · {cov['label']}）：`{cov['rel_path']}`")

    kit_data = {
        "episode_name": episode_name,
        "export_filename": target_video.name if target_video else None,
        "generated_at": now_iso(),
        "chapters": chapters,
        "music_credit": music_credit,
        "telemetry_summary": tel_summary,
        "covers": covers,
        "md_rel_path": safe_rel_path(export_dir / "publish_kit.md"),
        "markdown_rel_path": safe_rel_path(export_dir / "publish_kit.md"),
    }

    kit_md_path = export_dir / "publish_kit.md"
    kit_json_path = export_dir / "publish_kit.json"
    assert_not_raw_write(kit_md_path, raw_dirs=raw_dirs)
    md_text = "\n".join(md_lines) + "\n"
    kit_md_path.write_text(md_text, encoding="utf-8")
    save_json(kit_json_path, kit_data, raw_dirs=raw_dirs)
    return {**kit_data, "markdown_content": md_text}


def _load_cover_font(size: int, *, cjk: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """加载跨平台中英文字体（macOS / Windows / Linux 兜底）。"""
    hud_cfg = load_hud_config()
    fonts_cfg = hud_cfg.get("fonts", {}) if isinstance(hud_cfg, dict) else {}
    if cjk:
        candidates = [
            fonts_cfg.get("cjk"),
            "/System/Library/Fonts/PingFang.ttc",
            "/System/Library/Fonts/STHeiti Medium.ttc",
            "/System/Library/Fonts/Hiragino Sans GB.ttc",
            fonts_cfg.get("fallback"),
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            *system_font_candidates("cjk"),
            *system_font_candidates("primary"),
        ]
    else:
        candidates = [
            fonts_cfg.get("primary"),
            fonts_cfg.get("mono"),
            "/System/Library/Fonts/HelveticaNeue.ttc",
            "/System/Library/Fonts/SFNSMono.ttf",
            fonts_cfg.get("fallback"),
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            *system_font_candidates("primary"),
            *system_font_candidates("mono"),
        ]
    for path_str in candidates:
        if path_str and Path(str(path_str)).is_file():
            try:
                return ImageFont.truetype(str(path_str), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _probe_video_duration_sec(video_path: Path, *, episode_name: str) -> float | None:
    """用 ffprobe 读取成片真实时长（秒），用于将自定义封面截帧时间钳制在合法范围内。"""
    proc = _run_qa_cmd(
        [
            FFPROBE_BIN,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ],
        episode_name=episode_name,
        text=True,
    )
    if proc.returncode != 0:
        return None
    try:
        dur = float((proc.stdout or "").strip())
    except (TypeError, ValueError):
        return None
    return dur if math.isfinite(dur) and dur > 0 else None


def _sanitize_cover_line(text: Any, max_chars: int) -> str:
    cleaned = re.sub(r"[\r\n\t]+", " ", str(text or ""))
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[: max(1, max_chars - 1)].rstrip() + "…"
    return cleaned


def _fit_text_and_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    start_size: int,
    min_size: int,
    *,
    cjk: bool = True,
) -> tuple[str, ImageFont.FreeTypeFont | ImageFont.ImageFont, tuple[int, int, int, int]]:
    """自适应缩放字号并在必要时以省略号截断文本，确保在横屏与 9:16 竖屏下均不越界。"""
    sz = max(min_size, int(start_size))
    font = _load_cover_font(sz, cjk=cjk)
    bbox = draw.textbbox((0, 0), text, font=font)
    while (bbox[2] - bbox[0]) > max_width and sz > min_size:
        sz = max(min_size, int(sz * 0.88))
        font = _load_cover_font(sz, cjk=cjk)
        bbox = draw.textbbox((0, 0), text, font=font)

    fitted = text
    if (bbox[2] - bbox[0]) > max_width and len(fitted) > 2:
        lo, hi = 1, len(fitted)
        best = fitted[:1] + "…"
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = fitted[:mid].rstrip() + "…"
            cb = draw.textbbox((0, 0), cand, font=font)
            if (cb[2] - cb[0]) <= max_width:
                best = cand
                lo = mid + 1
            else:
                hi = mid - 1
        fitted = best
        bbox = draw.textbbox((0, 0), fitted, font=font)
    return fitted, font, bbox


def generate_custom_cover(
    episode_name: str,
    *,
    video_filename: str | None = None,
    time_sec: float = 0.0,
    title: str = "",
    subtitle: str = "",
    show_metrics: bool = False,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """从指定成片精确截取目标帧，叠加可选底部渐变 + 标题/副标题/骑行数据，递增存至 03_export/covers/custom_cover-vN.jpg。"""
    if isinstance(time_sec, bool):
        raise ValueError("time_sec 不能为布尔值")
    try:
        ts_raw = float(time_sec or 0.0)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"time_sec 必须为有效数值：{time_sec!r}") from exc
    if not math.isfinite(ts_raw) or ts_raw < 0.0:
        raise ValueError(f"time_sec 必须为非负有限数值：{time_sec!r}")

    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")
    export_dir = ep_dir / "03_export"
    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None

    target_video: Path | None = None
    if video_filename and str(video_filename).strip():
        target_video = _export_file(ep_dir, video_filename)
    else:
        for kind in ("final", "preview", "vertical"):
            versions = []
            for candidate in export_dir.glob(f"{kind}-v*.mp4"):
                match = re.fullmatch(rf"{kind}-v(\d+)\.mp4", candidate.name)
                if match and candidate.is_file():
                    versions.append((int(match.group(1)), candidate))
            if versions:
                target_video = max(versions)[1]
                break
    if target_video is None or not target_video.is_file():
        raise FileNotFoundError("当前期次尚无可用成片，请先渲染预览或终版")

    dur_sec = _probe_video_duration_sec(target_video, episode_name=episode_name)
    ts = min(ts_raw, max(0.0, dur_sec - 0.05)) if dur_sec is not None else ts_raw
    covers_dir = output_path.parent if output_path else export_dir / "covers"
    assert_not_raw_write(covers_dir, raw_dirs=raw_dirs)
    covers_dir.mkdir(parents=True, exist_ok=True)

    out_jpg = output_path or next_version_path(covers_dir, "custom_cover", ".jpg")
    assert_not_raw_write(out_jpg, raw_dirs=raw_dirs)
    tmp_raw = covers_dir / f".raw_frame_{os.getpid()}_{uuid.uuid4().hex[:6]}.jpg"
    tmp_out = covers_dir / f".tmp_{out_jpg.name}.{uuid.uuid4().hex[:6]}.jpg"
    assert_not_raw_write(tmp_raw, raw_dirs=raw_dirs)
    assert_not_raw_write(tmp_out, raw_dirs=raw_dirs)

    def _extract_at(seek_sec: float) -> bool:
        proc = _run_qa_cmd(
            [
                FFMPEG_BIN,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                f"{max(0.0, seek_sec):.3f}",
                "-i",
                str(target_video),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(tmp_raw),
            ],
            episode_name=episode_name,
            text=False,
        )
        return proc.returncode == 0 and tmp_raw.is_file() and tmp_raw.stat().st_size > 0

    try:
        ok = _extract_at(ts)
        if not ok and ts > 0.2:
            ok = _extract_at(max(0.0, ts - 0.5))
        if not ok:
            ok = _extract_at(0.0)
        if not ok:
            raise RuntimeError(f"无法从 {target_video.name} @ {ts:.2f}s 抽取视频帧")

        with Image.open(tmp_raw) as im:
            base = im.convert("RGBA")
        w, h = base.size

        clean_title = _sanitize_cover_line(title, 60)
        clean_sub = _sanitize_cover_line(subtitle, 100)
        metrics_text = ""
        if show_metrics:
            tel = load_json(ep_dir / "01_analysis" / "telemetry_summary.json", default=None)
            st = (tel.get("summary") or tel) if isinstance(tel, dict) else None
            if isinstance(st, dict):
                parts: list[str] = []
                if st.get("total_distance_km") is not None:
                    parts.append(f"{float(st['total_distance_km']):.1f} KM")
                avg_v = st.get("moving_avg_speed_kmh")
                if avg_v is None:
                    avg_v = st.get("avg_speed_kmh")
                if avg_v is not None:
                    parts.append(f"AVG {float(avg_v):.1f} KM/H")
                ascent = st.get("total_ascent_m")
                if ascent is None:
                    ascent = st.get("elevation_gain_m")
                if ascent is not None:
                    parts.append(f"+{int(round(float(ascent)))} M")
                metrics_text = "  ·  ".join(parts)

        if clean_title or clean_sub or metrics_text:
            # 半透明底部渐变暗晕（底部 38% 高度，平滑过渡不遮挡画面主体）
            grad_h = max(48, int(round(h * 0.38)))
            alpha_col = np.linspace(0.0, 218.0, grad_h, dtype=np.float32)
            alpha_col = np.clip((alpha_col / 218.0) ** 1.35 * 218.0, 0, 220).astype(np.uint8)
            grad_arr = np.zeros((grad_h, w, 4), dtype=np.uint8)
            grad_arr[:, :, 0] = 6
            grad_arr[:, :, 1] = 10
            grad_arr[:, :, 2] = 18
            grad_arr[:, :, 3] = alpha_col[:, None]
            grad_img = Image.fromarray(grad_arr)

            overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            overlay.paste(grad_img, (0, h - grad_h))
            draw = ImageDraw.Draw(overlay)

            base_dim = min(w, h)
            pad_x = max(20, int(round(w * 0.045)))
            pad_bottom = max(20, int(round(h * 0.05)))
            max_text_w = max(80, w - pad_x * 2)

            cursor_y = h - pad_bottom

            if metrics_text:
                pill_pad_x = max(10, int(round(base_dim * 0.02)))
                pill_pad_y = max(5, int(round(base_dim * 0.012)))
                fitted_met, f_met, mb = _fit_text_and_font(
                    draw,
                    metrics_text,
                    max(60, max_text_w - pill_pad_x * 2),
                    max(14, int(round(base_dim * 0.030))),
                    11,
                    cjk=False,
                )
                metrics_text = fitted_met
                mw, mh = mb[2] - mb[0], mb[3] - mb[1]
                pill_h = mh + pill_pad_y * 2
                y0 = cursor_y - pill_h
                draw.rounded_rectangle(
                    [(pad_x, y0), (min(w - pad_x, pad_x + mw + pill_pad_x * 2), cursor_y)],
                    radius=max(6, pill_h // 4),
                    fill=(15, 23, 42, 190),
                    outline=(249, 115, 22, 220),
                    width=max(1, base_dim // 480),
                )
                draw.text(
                    (pad_x + pill_pad_x, y0 + pill_pad_y - mb[1]),
                    fitted_met,
                    font=f_met,
                    fill=(255, 214, 153, 250),
                )
                cursor_y = y0 - max(10, int(round(base_dim * 0.02)))

            if clean_sub:
                fitted_sub, f_sub, sb = _fit_text_and_font(
                    draw,
                    clean_sub,
                    max_text_w,
                    max(16, int(round(base_dim * 0.036))),
                    12,
                    cjk=True,
                )
                clean_sub = fitted_sub
                sh = sb[3] - sb[1]
                sy = cursor_y - sh
                draw.text((pad_x + 2, sy + 2 - sb[1]), fitted_sub, font=f_sub, fill=(0, 0, 0, 170))
                draw.text((pad_x, sy - sb[1]), fitted_sub, font=f_sub, fill=(226, 232, 240, 240))
                cursor_y = sy - max(10, int(round(base_dim * 0.02)))

            if clean_title:
                bar_h = max(3, int(round(base_dim * 0.006)))
                bar_w = max(56, int(round(w * 0.09)))
                bar_y = cursor_y - bar_h
                draw.rectangle([(pad_x, bar_y), (pad_x + bar_w, cursor_y)], fill=(249, 115, 22, 245))
                cursor_y = bar_y - max(10, int(round(base_dim * 0.018)))

                fitted_title, f_title, tb = _fit_text_and_font(
                    draw,
                    clean_title,
                    max_text_w,
                    max(22, int(round(base_dim * 0.072))),
                    15,
                    cjk=True,
                )
                clean_title = fitted_title
                th = tb[3] - tb[1]
                ty = cursor_y - th
                draw.text((pad_x + 3, ty + 3 - tb[1]), fitted_title, font=f_title, fill=(0, 0, 0, 185))
                draw.text((pad_x, ty - tb[1]), fitted_title, font=f_title, fill=(255, 255, 255, 252))

            composed = Image.alpha_composite(base, overlay).convert("RGB")
        else:
            composed = base.convert("RGB")

        composed.save(tmp_out, format="JPEG", quality=92)
        if output_path:
            # 派生版本由调度器统一预留，同名文件出现时不得覆盖。
            os.link(tmp_out, out_jpg)
        else:
            os.replace(tmp_out, out_jpg)
    finally:
        tmp_raw.unlink(missing_ok=True)
        tmp_out.unlink(missing_ok=True)

    rel_p = safe_rel_path(out_jpg)
    append_production_log(
        episode_name,
        f"生成自定义封面 `{out_jpg.name}`",
        (
            f"- **来源成片**：`{target_video.name}` @ `{ts:.2f}s`\n"
            f"- **叠字内容**：标题 `{clean_title or '无'}` / 副标题 `{clean_sub or '无'}` / 数据 `{metrics_text or '关闭'}`\n"
            f"- **输出路径**：`{rel_p}`"
        ),
    )
    return {
        "name": out_jpg.name,
        "filename": out_jpg.name,
        "rel_path": rel_p,
        "video_filename": target_video.name,
        "time_sec": round(ts, 3),
        "title": clean_title,
        "subtitle": clean_sub,
        "show_metrics": bool(show_metrics),
        "metrics_text": metrics_text,
        "width": w,
        "height": h,
        "created_at": now_iso(),
    }


def _probe_audio_info(audio_path: Path, default_sr: int = 48000) -> tuple[int, float | None]:
    """使用 ffprobe 一次性探测音频流采样率与真实时长（秒），失败时返回 (default_sr, None)。"""
    if not audio_path.is_file():
        return default_sr, None
    try:
        proc = subprocess.run(
            [
                FFPROBE_BIN,
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(audio_path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5.0,
            check=False,
        )
        if proc.returncode == 0 and (proc.stdout or "").strip():
            info = json.loads(proc.stdout)
            streams = info.get("streams") or []
            fmt = info.get("format") or {}
            as_ = next((s for s in streams if s.get("codec_type") == "audio"), {})
            sr_raw = as_.get("sample_rate")
            sr = int(float(sr_raw)) if sr_raw else default_sr
            if sr <= 0:
                sr = default_sr
            dur_raw = fmt.get("duration") or as_.get("duration")
            dur = float(dur_raw) if dur_raw not in (None, "", "N/A") else None
            if dur is not None and dur <= 0:
                dur = None
            return sr, dur
    except (OSError, ValueError, json.JSONDecodeError, subprocess.SubprocessError):
        pass
    return default_sr, None


def _probe_audio_sample_rate(audio_path: Path, default: int = 48000) -> int:
    """使用 ffprobe 检测音频流实际采样率，失败时回退至 default。"""
    sr, _ = _probe_audio_info(audio_path, default_sr=default)
    return sr


def _parse_fcpxml_overlap_frames(trans: str, fps: int) -> int:
    """解析转场字符串对应的重叠帧数，与 episode_store / renderer 的 xfade 规则严格对齐。"""
    low = str(trans or "").strip().lower()
    if not low or low.startswith("fade_in"):
        return 0
    if any(
        k in low
        for k in (
            "dissolve",
            "crossfade",
            "smoothleft",
            "smoothright",
            "smoothup",
            "smoothdown",
            "fadeblack",
            "wipeleft",
            "wiperight",
        )
    ):
        md = re.search(r"([0-9]+(?:\.[0-9]+)?)", low)
        dur_sec = min(0.8, max(0.12, float(md.group(1)) if md else 0.25))
        return max(2, int(round(dur_sec * fps)))
    return 0


def export_fcpxml(
    episode_name: str,
    shotlist: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """生成合规 FCPXML 1.10 工程文件至 03_export/timeline-vN.fcpxml（递增版本号）。"""
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name)
    raw_dir = Path(state.get("raw_dir") or (ep_dir / "00_raw" / "video"))
    raw_dirs = [raw_dir]

    if shotlist is None:
        shotlist, _ = load_shotlist(episode_name)
    if not isinstance(shotlist, dict) or not shotlist.get("shots"):
        raise ValueError("未找到有效分镜单，无法导出 FCPXML")

    shots = shotlist["shots"]
    fps = int(shotlist.get("target_fps", 24) or 24)
    res_str = str(shotlist.get("target_resolution_final") or "2560x1440")
    m_res = re.match(r"(\d+)x(\d+)", res_str)
    out_w, out_h = (int(m_res.group(1)), int(m_res.group(2))) if m_res else (2560, 1440)

    media_inv = load_json(ep_dir / "01_analysis" / "media_inventory.json", default=None)
    clip_lookup: dict[str, dict[str, Any]] = {}
    if isinstance(media_inv, dict):
        for c in media_inv.get("clips", []):
            clip_lookup[str(c.get("filename", ""))] = c
            if c.get("rel_path"):
                clip_lookup[str(c.get("rel_path"))] = c
            clip_lookup[str(c.get("id", ""))] = c

    # 收集唯一资源
    assets: dict[str, dict[str, Any]] = {}
    asset_id_counter = 2
    for s in shots:
        fname = str(s.get("filename") or "")
        if fname in assets:
            continue
        cinfo = clip_lookup.get(fname) or clip_lookup.get(str(s.get("clip_id", ""))) or {}
        abs_p = Path(cinfo["abs_path"]) if cinfo.get("abs_path") else (raw_dir / fname)
        dur_frames = max(fps, int(round(float(cinfo.get("duration_sec", 60.0)) * fps)))
        assets[fname] = {
            "id": f"r{asset_id_counter}",
            "name": fname,
            "src": "file://" + quote(str(abs_p.resolve())),
            "dur_frames": dur_frames,
            "has_audio": "1" if cinfo.get("acodec", "aac") else "0",
        }
        asset_id_counter += 1

    # 预先计算每镜帧数与转场重叠帧数，确保 sequence 与 BGM 音轨时长与成片严格一致
    shot_frames_plan: list[tuple[int, int, int]] = []  # (start_frames, n_frames, overlap_frames)
    calc_offset = 0
    for idx, s in enumerate(shots):
        start_frames = max(0, int(round(float(s.get("start_sec", 0.0)) * fps)))
        n_frames = int(
            s.get("n_frames")
            or max(fps, round(max(1.0, float(s.get("end_sec", 4.0)) - float(s.get("start_sec", 0.0))) * fps))
        )
        overlap = 0
        if idx > 0:
            raw_ov = _parse_fcpxml_overlap_frames(str(s.get("transition_in", "beat_cut")), fps)
            if raw_ov > 0:
                prev_n = shot_frames_plan[-1][1]
                max_ov = max(0, min(calc_offset, prev_n - 1, n_frames - 1))
                overlap = min(raw_ov, max_ov)
        calc_offset = max(0, calc_offset - overlap) + n_frames
        shot_frames_plan.append((start_frames, n_frames, overlap))
    total_frames = calc_offset

    disable_bgm = bool(state.get("disable_bgm", False))
    bgm_meta = shotlist.get("bgm") or {}
    bgm_asset: dict[str, Any] | None = None
    if not disable_bgm and bgm_meta.get("file"):
        bgm_p = Path(str(bgm_meta["file"]))
        if not bgm_p.is_file() and (BGM_DIR / bgm_p.name).is_file():
            bgm_p = BGM_DIR / bgm_p.name
        bgm_sr, probed_dur_sec = _probe_audio_info(bgm_p, default_sr=48000)
        if probed_dur_sec is None:
            beats_disk = load_json(ep_dir / "01_analysis" / "beats.json", default=None)
            if isinstance(beats_disk, dict) and beats_disk.get("duration_sec"):
                probed_dur_sec = float(beats_disk["duration_sec"])
        if probed_dur_sec is None:
            probed_dur_sec = max(1.0, total_frames / float(fps))
        bgm_dur_frames = max(fps, int(round(probed_dur_sec * fps)))
        bgm_asset = {
            "id": f"r{asset_id_counter}",
            "name": str(bgm_meta.get("track") or bgm_p.name),
            "src": "file://" + quote(str(bgm_p.resolve())),
            "dur_frames": bgm_dur_frames,
            "audio_rate": bgm_sr,
        }
        asset_id_counter += 1

    spine_lines: list[str] = []
    offset_frames = 0

    for idx, (s, (start_frames, n_frames, overlap)) in enumerate(zip(shots, shot_frames_plan)):
        fname = str(s.get("filename") or "")
        asset = assets[fname]
        if idx > 0 and overlap > 0:
            offset_frames = max(0, offset_frames - overlap)
            spine_lines.append(
                f'            <transition name="Cross Dissolve" offset="{offset_frames}/{fps}s" '
                f'duration="{overlap}/{fps}s">'
                f'<filter-video ref="r_dissolve" name="Cross Dissolve"/></transition>'
            )

        clip_name = xml_escape(f"{s.get('shot_id', f'C{idx+1:02d}')}_{s.get('act', '')}")
        note_text = xml_escape(str(s.get("notes", "")))
        clip_open = (
            f'            <asset-clip ref="{asset["id"]}" offset="{offset_frames}/{fps}s" '
            f'name="{clip_name}" start="{start_frames}/{fps}s" duration="{n_frames}/{fps}s" '
            f'format="r1" tcFormat="NDF">'
        )
        spine_lines.append(clip_open)
        if note_text:
            spine_lines.append(f"              <note>{note_text}</note>")
        if idx == 0 and bgm_asset is not None:
            eff_bgm_start_sec = (
                float(state["bgm_start_sec"])
                if state.get("bgm_start_sec") is not None
                else float(bgm_meta.get("bgm_start_sec", 0.0) or 0.0)
            )
            bgm_start_f = max(0, int(round(eff_bgm_start_sec * fps)))
            avail_bgm_f = max(fps, bgm_asset["dur_frames"] - bgm_start_f) if bgm_asset["dur_frames"] > bgm_start_f else total_frames
            bgm_clip_dur_f = min(total_frames, avail_bgm_f)
            spine_lines.append(
                f'              <asset-clip ref="{bgm_asset["id"]}" lane="-1" offset="{start_frames}/{fps}s" '
                f'name="{xml_escape(bgm_asset["name"])}" start="{bgm_start_f}/{fps}s" '
                f'duration="{bgm_clip_dur_f}/{fps}s" role="music"/>'
            )
        spine_lines.append("            </asset-clip>")
        offset_frames += n_frames

    res_lines = [
        f'    <format id="r1" name="FFVideoFormat{out_h}p{fps}" frameDuration="1/{fps}s" '
        f'width="{out_w}" height="{out_h}" colorSpace="1-1-1 (Rec. 709)"/>',
        '    <effect id="r_dissolve" name="Cross Dissolve" uid="FxPlug:4731E73A-8DAC-4113-9A30-AE85B1761265"/>',
    ]
    for a in assets.values():
        res_lines.append(
            f'    <asset id="{a["id"]}" name="{xml_escape(a["name"])}" start="0s" '
            f'duration="{a["dur_frames"]}/{fps}s" hasVideo="1" format="r1" '
            f'hasAudio="{a["has_audio"]}" audioSources="1" audioChannels="2" audioRate="48000">'
            f'<media-rep kind="original-media" src="{xml_escape(a["src"])}"/></asset>'
        )
    if bgm_asset is not None:
        res_lines.append(
            f'    <asset id="{bgm_asset["id"]}" name="{xml_escape(bgm_asset["name"])}" start="0s" '
            f'duration="{bgm_asset["dur_frames"]}/{fps}s" hasAudio="1" audioSources="1" audioChannels="2" audioRate="{bgm_asset["audio_rate"]}">'
            f'<media-rep kind="original-media" src="{xml_escape(bgm_asset["src"])}"/></asset>'
        )

    companion_notes: list[str] = []
    analysis_dir = ep_dir / "01_analysis"
    for srt_name in ("subtitles_timeline.srt", "subtitles.srt"):
        srt_p = analysis_dir / srt_name
        if srt_p.is_file():
            companion_notes.append(f"Subtitle: {safe_rel_path(srt_p)}")
    route_intro_dir = ep_dir / "02_work" / "route_intro"
    if route_intro_dir.is_dir():
        for ri_cand in sorted(route_intro_dir.glob("*.mp4")):
            if not ri_cand.name.startswith("."):
                companion_notes.append(f"Intro/Outro: {safe_rel_path(ri_cand)}")
    seq_note_lines = (
        [
            f"          <note>{xml_escape('Companion assets (subtitles / intro / outro — import alongside timeline): ' + ' | '.join(companion_notes))}</note>"
        ]
        if companion_notes
        else []
    )

    xml_content = "\n".join(
        [
            '<?xml version="1.0" encoding="UTF-8"?>',
            "<!DOCTYPE fcpxml>",
            '<fcpxml version="1.10">',
            "  <resources>",
            *res_lines,
            "  </resources>",
            "  <library>",
            f'    <event name="{xml_escape(episode_name)}">',
            f'      <project name="{xml_escape(episode_name)}_Timeline">',
            f'        <sequence format="r1" duration="{total_frames}/{fps}s" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">',
            *seq_note_lines,
            "          <spine>",
            *spine_lines,
            "          </spine>",
            "        </sequence>",
            "      </project>",
            "    </event>",
            "  </library>",
            "</fcpxml>",
            "",
        ]
    )

    export_dir = ep_dir / "03_export"
    export_dir.mkdir(parents=True, exist_ok=True)
    out_fcpxml = next_version_path(export_dir, "timeline", ".fcpxml")
    assert_not_raw_write(out_fcpxml, raw_dirs=raw_dirs)
    out_fcpxml.write_text(xml_content, encoding="utf-8")

    return {
        "filename": out_fcpxml.name,
        "abs_path": str(out_fcpxml.resolve()),
        "rel_path": safe_rel_path(out_fcpxml),
        "shot_count": len(shots),
        "fps": fps,
        "total_sec": round(total_frames / float(fps), 3),
    }


def _calc_entry_size_and_count(path: Path) -> tuple[float, int]:
    if path.is_file():
        return round(path.stat().st_size / (1024 * 1024), 2), 1
    total_b = 0
    cnt = 0
    for f in path.rglob("*"):
        if f.is_file():
            cnt += 1
            try:
                total_b += f.stat().st_size
            except OSError:
                continue
    return round(total_b / (1024 * 1024), 2), cnt


def plan_work_cleanup(episode_name: str) -> dict[str, Any]:
    """只读扫描 02_work/ 列出各中间子项体积与可安全清理建议，绝不触碰 00_raw/01_analysis/03_export。"""
    ep_dir = get_episode_dir(episode_name)
    work_dir = ep_dir / "02_work"
    items: list[dict[str, Any]] = []
    total_mb = 0.0
    reclaimable_mb = 0.0

    if work_dir.is_dir():
        for entry in sorted(work_dir.iterdir(), key=lambda p: p.name):
            if entry.name.startswith("."):
                continue
            size_mb, file_cnt = _calc_entry_size_and_count(entry)
            total_mb += size_mb

            name_l = entry.name.lower()
            if name_l == "segment_cache":
                safe = True
                reason = "增量分段渲染加速缓存（删除后不影响成片，下次渲染将重新编码缓存）"
            elif name_l.startswith(("segments", "nd_mask", "tmp", "cache")):
                safe = True
                reason = "渲染中间切片或历史废弃缓存，终版确认后可安全清理释放空间"
            elif name_l.startswith("qa_") or name_l == "hud_sync_check":
                safe = False
                reason = "质检截图 / HUD 同步核验归档证据，建议保留"
            elif name_l == "hud_overlay":
                safe = True
                reason = "HUD 透明叠层中间视频，可随时重新渲染，清理前请确认无需复用"
            else:
                safe = False
                reason = "未归类工作目录，请人工确认用途后再决定是否清理"

            if safe:
                reclaimable_mb += size_mb

            items.append(
                {
                    "name": entry.name,
                    "rel_path": safe_rel_path(entry),
                    "kind": "dir" if entry.is_dir() else "file",
                    "size_mb": size_mb,
                    "file_count": file_cnt,
                    "recommended_safe": safe,
                    "reason": reason,
                }
            )

    return {
        "episode_name": episode_name,
        "work_dir_rel": safe_rel_path(work_dir),
        "total_work_mb": round(total_mb, 2),
        "reclaimable_mb": round(reclaimable_mb, 2),
        "items": items,
    }


def execute_work_cleanup(episode_name: str, target_names: list[str]) -> dict[str, Any]:
    """仅删除 02_work/ 下明确指定的子项，严格防路径穿越且绝不触碰 00_raw/01_analysis/03_export。"""
    if not isinstance(target_names, list) or not target_names:
        raise ValueError("target_names 不能为空")

    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    work_dir = (ep_dir / "02_work").resolve()
    if not work_dir.is_dir():
        return {"episode_name": episode_name, "deleted": [], "skipped": target_names, "freed_mb": 0.0}

    deleted: list[dict[str, Any]] = []
    skipped: list[str] = []
    freed_mb = 0.0

    for raw_name in target_names:
        name = str(raw_name).strip()
        if not name or "/" in name or "\\" in name or ".." in name or name.startswith("."):
            raise PermissionError(f"安全拦截：非法清理目标名称：{raw_name!r}")
        target = (work_dir / name).resolve()
        if target.parent != work_dir:
            raise PermissionError(f"安全拦截：清理目标越界（必须位于 02_work 内）：{raw_name!r}")
        assert_not_raw_write(target, raw_dirs=raw_dirs)

        if not target.exists():
            skipped.append(name)
            continue

        sz, cnt = _calc_entry_size_and_count(target)
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        freed_mb += sz
        deleted.append({"name": name, "size_mb": sz, "file_count": cnt})

    if deleted:
        lines = [
            f"- **释放空间**：`{freed_mb:.2f} MB`（仅清理 `02_work/` 指定中间产物，未触碰 `00_raw/`、`01_analysis/`、`03_export/`）",
            "- **已删除项**：" + ", ".join(f"`{d['name']}` ({d['size_mb']} MB)" for d in deleted),
        ]
        append_production_log(episode_name, "工作目录 02_work 安全清理", "\n".join(lines))

    return {
        "episode_name": episode_name,
        "deleted": deleted,
        "skipped": skipped,
        "freed_mb": round(freed_mb, 2),
    }


# ---------------------------------------------------------------------------
# 03_export 导出版本管理：选定终版 + 旧版本移到废纸篓（可恢复）
# ---------------------------------------------------------------------------

_EXPORT_NAME_RE = re.compile(r"^(preview|final|vertical)-v(\d+)\.mp4$")
#: 旧版本移动的目标目录；默认 None（全平台走系统废纸篓/回收站 API，避开 macOS 14+ ~/.Trash TCC 拦截），测试中可覆盖为临时目录。
TRASH_DIR: Path | None = None


def _send_to_system_trash(path: Path) -> None:
    """跨平台移到系统废纸篓/回收站：优先 send2trash（macOS 走 NSFileManager/Finder），缺失时 macOS 回退 Finder AppleScript。"""
    resolved = path.resolve()
    try:
        from send2trash import send2trash
    except ImportError:
        send2trash = None  # type: ignore[assignment]

    if send2trash is not None:
        send2trash(str(path))
        return

    if sys.platform == "darwin":
        proc = subprocess.run(
            [
                "osascript",
                "-e",
                "on run argv",
                "-e",
                'tell application "Finder" to move (POSIX file (item 1 of argv) as alias) to trash',
                "-e",
                "end run",
                str(resolved),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode == 0 and not resolved.exists():
            return
        # 无 Finder 环境的最后回退（若触发 macOS TCC 权限错误给出明确提示）
        fallback_trash = Path.home() / ".Trash"
        try:
            fallback_trash.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            dest = fallback_trash / resolved.name
            if dest.exists():
                dest = fallback_trash / f"{resolved.stem}-{stamp}{resolved.suffix}"
            shutil.move(str(resolved), str(dest))
            return
        except OSError as exc:
            err_detail = (proc.stderr or "").strip() or str(exc)
            raise PermissionError(
                f"无法移到 macOS 废纸篓（请安装 send2trash 或授予访达自动化权限）：{err_detail}"
            ) from exc

    raise RuntimeError("缺少 send2trash 依赖，无法移到系统回收站（请安装 requirements-desktop.txt）")


def move_path_to_trash(path: Path, prefix: str = "") -> str:
    """将文件或目录移到系统废纸篓（支持 TRASH_DIR 测试隔离与 send2trash / macOS Finder 回退）。"""
    resolved = path.resolve()
    trash_dir = TRASH_DIR
    if trash_dir is None:
        _send_to_system_trash(resolved)
        return resolved.name
    trash_dir.mkdir(parents=True, exist_ok=True)
    base_name = f"{prefix}{resolved.name}" if prefix else resolved.name
    dest = trash_dir / base_name
    if dest.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        if resolved.is_dir():
            dest = trash_dir / f"{base_name}-{stamp}"
        else:
            dest = trash_dir / f"{prefix}{resolved.stem}-{stamp}{resolved.suffix}"
    shutil.move(str(resolved), str(dest))
    return dest.name


def _export_file(ep_dir: Path, filename: Any) -> Path:
    """校验并返回 03_export 下的成片路径（只接受直接位于 03_export 的 .mp4 文件名）。"""
    name = str(filename or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name or name.startswith(".") or not name.lower().endswith(".mp4"):
        raise PermissionError(f"安全拦截：非法成片文件名：{filename!r}")
    export_dir = (ep_dir / "03_export").resolve()
    target = (export_dir / name).resolve()
    if target.parent != export_dir:
        raise PermissionError(f"安全拦截：成片必须位于 03_export 内：{filename!r}")
    if not target.is_file():
        raise FileNotFoundError(f"成片不存在：{name}")
    return target


def select_final(episode_name: str, filename: Any, comment: str = "") -> dict[str, Any]:
    """把一个终版记为"已选定"。渲染新版本不会覆盖这条记录。"""
    ep_dir = get_episode_dir(episode_name)
    target = _export_file(ep_dir, filename)
    if not _EXPORT_NAME_RE.match(target.name) or target.name.startswith("preview-"):
        raise ValueError("只能把终版（final-vN / vertical-vN）设为选定版本")
    prev_holder: dict[str, Any] = {}

    def _select(latest: dict[str, Any]) -> None:
        prev_holder["filename"] = (latest.get("selected_final") or {}).get("filename")
        latest["selected_final"] = {"filename": target.name, "selected_at": now_iso(), "comment": str(comment or "").strip()}
        latest["final_status"] = "accepted"
        latest["latest_final"] = target.name

    state = update_episode_state(episode_name, _select)
    prev = prev_holder.get("filename")
    append_production_log(
        episode_name,
        "选定终版",
        "\n".join(
            [
                f"- **选定版本**：`{target.name}`" + (f"（原选定：`{prev}`）" if prev and prev != target.name else ""),
                f"- **备注**：{comment.strip() if comment else '（无）'}",
                "- **说明**：之后渲染新版本不会改变选定记录；选定版本在版本清理中受保护。",
            ]
        ),
    )
    return state["selected_final"]


def plan_export_cleanup(episode_name: str) -> dict[str, Any]:
    """只读列出 03_export 各成片版本与清理建议。未选定终版时不建议清理任何文件。"""
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name)
    selected = (state.get("selected_final") or {}).get("filename")
    gate = (state.get("gates") or {}).get("gate_2_preview") or {}
    gate2_version = gate.get("version")
    approved_versions = set(gate.get("approved_versions") or [])
    if gate.get("status") == "approved" and gate2_version:
        approved_versions.add(gate2_version)
    sel_match = _EXPORT_NAME_RE.match(selected or "")
    sel_kind, sel_ver = (sel_match.group(1), int(sel_match.group(2))) if sel_match else (None, None)

    items: list[dict[str, Any]] = []
    export_dir = ep_dir / "03_export"
    files = sorted(
        (p for p in export_dir.iterdir() if p.is_file() and p.suffix.lower() == ".mp4" and not p.name.startswith(".")),
        key=lambda p: p.name,
    ) if export_dir.is_dir() else []
    for fp in files:
        m = _EXPORT_NAME_RE.match(fp.name)
        kind, ver = (m.group(1), int(m.group(2))) if m else ("other", 0)
        protected = False
        removable = False
        if fp.name == selected:
            protected, reason = True, "已选定终版"
        elif fp.name in approved_versions:
            protected, reason = True, "闸门 2 已审批的预览（终版依据）"
        elif fp.name == gate2_version:
            protected, reason = True, "当前待审预览"
        elif not selected:
            reason = "尚未选定终版，暂不建议清理"
        elif kind == sel_kind and ver < (sel_ver or 0):
            removable, reason = True, "早于选定终版的旧终版"
        elif kind == sel_kind:
            reason = "晚于选定终版，可能仍待审看"
        elif kind == "preview":
            removable, reason = True, "选定终版之前的预览版"
        else:
            reason = "其他成片，请人工确认"
        items.append(
            {
                "filename": fp.name,
                "kind": kind,
                "version": ver,
                "size_mb": round(fp.stat().st_size / (1024 * 1024), 2),
                "protected": protected,
                "recommended": removable,
                "reason": reason,
            }
        )
    return {
        "episode_name": episode_name,
        "selected_final": selected,
        "gate2_version": gate2_version,
        "total_mb": round(sum(i["size_mb"] for i in items), 2),
        "reclaimable_mb": round(sum(i["size_mb"] for i in items if i["recommended"]), 2),
        "items": items,
    }


def trash_exports(episode_name: str, filenames: list[Any]) -> dict[str, Any]:
    """把指定旧版本移到废纸篓（可恢复），拒绝选定终版与闸门 2 审批版本。"""
    if not isinstance(filenames, list) or not filenames:
        raise ValueError("请选择要移到废纸篓的版本")
    ep_dir = get_episode_dir(episode_name)
    plan = plan_export_cleanup(episode_name)
    protected = {i["filename"] for i in plan["items"] if i["protected"]}
    targets = [_export_file(ep_dir, name) for name in filenames]
    for t in targets:
        if t.name in protected:
            raise PermissionError(f"安全拦截：{t.name} 是选定终版或闸门 2 审批版本，不能移走")

    trash_dir = TRASH_DIR
    if trash_dir is not None:
        trash_dir.mkdir(parents=True, exist_ok=True)
    moved: list[dict[str, Any]] = []
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    for t in targets:
        remember_export_version(ep_dir, t.name, raw_dirs=raw_dirs)
        size_mb = round(t.stat().st_size / (1024 * 1024), 2)
        if trash_dir is None:
            _send_to_system_trash(t)
            moved.append({"filename": t.name, "size_mb": size_mb, "trash_name": t.name})
            continue
        dest = trash_dir / f"{episode_name}__{t.name}"
        if dest.exists():
            dest = trash_dir / f"{episode_name}__{t.stem}-{stamp}{t.suffix}"
        shutil.move(str(t), str(dest))
        moved.append({"filename": t.name, "size_mb": size_mb, "trash_name": dest.name})
    freed = round(sum(m["size_mb"] for m in moved), 2)
    append_production_log(
        episode_name,
        "导出版本移到废纸篓",
        "\n".join(
            [
                f"- **选定终版**：`{plan['selected_final'] or '未选定'}`（受保护，未移动）",
                "- **已移到废纸篓**：" + ", ".join(f"`{m['filename']}` ({m['size_mb']} MB)" for m in moved),
                (
                    f"- **释放空间**：`{freed} MB`（清空废纸篓前可在访达中恢复，恢复时文件名带 `{episode_name}__` 前缀）"
                    if trash_dir is not None
                    else f"- **释放空间**：`{freed} MB`（清空回收站前可在回收站中原位还原）"
                ),
            ]
        ),
    )
    return {"episode_name": episode_name, "moved": moved, "freed_mb": freed}
