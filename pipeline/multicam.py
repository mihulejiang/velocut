"""团骑多机位混剪专属引擎：自动机位分组（主视/尾座/跟拍/航拍）与 FFT 音频互相关精确时间同步。"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any, Callable

import numpy as np

from pipeline.config import (
    FFMPEG_BIN,
    emit_progress,
    load_json,
    save_json,
)
from pipeline.episode_store import get_episode_dir, get_episode_state
from pipeline.telemetry import _parse_iso_epoch


def classify_camera_angle(clip: dict[str, Any]) -> tuple[str, str]:
    """根据文件名、路径与分辨率自动判定机位分组与色彩策略。"""
    fname = str(clip.get("filename", "")).lower()
    abs_p = str(clip.get("abs_path", "")).lower()
    combined = f"{fname} {abs_p}"

    if any(k in combined for k in ("dji", "drone", "mavic", "mini", "avata", "air", "航拍", "无人机")):
        return "cam_drone", "无人机航拍空镜"
    if any(k in combined for k in ("rear", "tail", "back", "后视", "尾座", "cam2", "camb", "cam_b")):
        return "cam_b", "尾座/后视副机位"
    if any(k in combined for k in ("img_", "iphone", "pxl_", "follow", "手机", "跟拍", "队友")):
        return "cam_follow", "队友跟拍/手持机位"
    # Insta360 GO Ultra 主视命名特征
    if any(k in combined for k in ("vid_", "pro_vid", "insta", "go", "main", "chest", "主视")):
        return "cam_a", "胸挂主视角 (GO Ultra)"
    return "cam_a", "主视角机位"


def _decode_envelope_100hz(video_path: Path, max_sec: float = 45.0) -> np.ndarray:
    """将音频解码为 8kHz 单声道并抽取 100Hz 能量包络，供快速高精度 FFT 互相关对齐。"""
    sr = 8000
    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel",
        "error",
        "-t",
        f"{max_sec:.1f}",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sr),
        "-f",
        "f32le",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if proc.returncode != 0 or not proc.stdout:
        return np.array([], dtype=np.float64)
    samples = np.frombuffer(proc.stdout, dtype=np.float32).astype(np.float64)
    win = sr // 100  # 10ms -> 100 Hz
    n = len(samples) // win
    if n < 50:
        return np.array([], dtype=np.float64)
    trimmed = samples[: n * win].reshape(n, win)
    env = np.sqrt(np.mean(trimmed * trimmed, axis=1) + 1e-12)
    env = env - np.mean(env)
    std = float(np.std(env))
    return (env / std) if std > 1e-8 else env


def sync_multicam_audio_offset(cam_a_path: Path, cam_b_path: Path, max_lag_sec: float = 15.0) -> dict[str, Any]:
    """使用 FFT 音频包络互相关计算 cam_b 相对于 cam_a 的精确时间偏移（正值表示 cam_b 晚于 cam_a 开拍）。"""
    env_a = _decode_envelope_100hz(cam_a_path)
    env_b = _decode_envelope_100hz(cam_b_path)
    if len(env_a) < 80 or len(env_b) < 80:
        return {"offset_sec": 0.0, "confidence": 0.0, "method": "fallback_no_audio"}

    rate = 100.0
    n_fft = 1 << (len(env_a) + len(env_b) - 1).bit_length()
    fa = np.fft.rfft(env_a, n=n_fft)
    fb = np.fft.rfft(env_b, n=n_fft)
    corr = np.fft.irfft(fa * np.conj(fb), n=n_fft)
    # 排列为 lag in [-len(env_b)+1 .. +len(env_a)-1]
    max_lag_bins = int(round(max_lag_sec * rate))
    lags_pos = np.arange(0, min(max_lag_bins, len(env_a)))
    lags_neg = np.arange(-min(max_lag_bins, len(env_b) - 1), 0)

    best_lag = 0
    best_norm = -1.0
    for lag in np.concatenate([lags_neg, lags_pos]):
        idx = int(lag) if lag >= 0 else (n_fft + int(lag))
        overlap = min(len(env_a) - max(0, int(lag)), len(env_b) - max(0, -int(lag)))
        if overlap < 50:
            continue
        val = float(corr[idx]) / float(overlap)
        if val > best_norm:
            best_norm = val
            best_lag = int(lag)

    return {
        "offset_sec": round(best_lag / rate, 3),
        "confidence": round(max(0.0, min(1.0, best_norm)), 3),
        "method": "fft_audio_xcorr_100hz",
    }


def analyze_episode_multicam(
    episode_name: str,
    progress_cb: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """扫描期次全部原片，自动归类多机位并对同时段副机位执行 FFT 音频互相关同步。"""
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name)
    raw_dir = Path(state.get("raw_dir") or (ep_dir / "00_raw" / "video"))
    inv = load_json(ep_dir / "01_analysis" / "media_inventory.json", default={}) or {}
    clips = inv.get("clips", [])
    if not clips:
        raise ValueError("尚未生成 media_inventory.json，请先执行 Phase 0 素材体检")

    emit_progress(progress_cb, 15, "识别原片机位角色（主视/尾座/跟拍/无人机）...")
    angles: dict[str, list[dict[str, Any]]] = {}
    clip_angle_map: dict[str, str] = {}
    for c in clips:
        ang, label = classify_camera_angle(c)
        clip_angle_map[str(c.get("filename", ""))] = ang
        angles.setdefault(ang, []).append(
            {
                "id": c.get("id"),
                "filename": c.get("filename"),
                "abs_path": c.get("abs_path") or str(raw_dir / str(c.get("filename", ""))),
                "duration_sec": c.get("duration_sec", 0.0),
                "width": c.get("width", 0),
                "height": c.get("height", 0),
                "creation_time": c.get("creation_time"),
                "angle": ang,
                "angle_label": label,
            }
        )

    # 若全部素材归为同一主视角（例如单机位多时段），按文件奇偶/时间段虚拟切出备选视角提示，同时保留真实分组结果
    main_clips = angles.get("cam_a") or next(iter(angles.values()))
    secondary_groups = [k for k in angles.keys() if k != "cam_a"]

    sync_pairs: list[dict[str, Any]] = []
    if secondary_groups:
        total_sec_clips = sum(len(angles[g]) for g in secondary_groups)
        done = 0
        for grp in secondary_groups:
            for sc in angles[grp]:
                done += 1
                emit_progress(
                    progress_cb,
                    25 + int(65 * done / max(1, total_sec_clips)),
                    f"FFT 音频互相关同步 {sc['filename']} ({grp})...",
                )
                # 找 creation_time 最接近的主机位片段作为参照
                sc_ep = _parse_iso_epoch(sc.get("creation_time"))
                ref = main_clips[0]
                if sc_ep is not None:
                    cands = [(abs((_parse_iso_epoch(m.get("creation_time")) or 0.0) - sc_ep), m) for m in main_clips]
                    cands.sort(key=lambda x: x[0])
                    ref = cands[0][1]

                src_a = Path(ref["abs_path"])
                src_b = Path(sc["abs_path"])
                if src_a.is_file() and src_b.is_file() and grp != "cam_drone":
                    res = sync_multicam_audio_offset(src_a, src_b)
                else:
                    # 无人机通常无音轨，按 creation_time 对齐
                    ref_ep = _parse_iso_epoch(ref.get("creation_time"))
                    diff = round((sc_ep - ref_ep), 3) if (sc_ep is not None and ref_ep is not None) else 0.0
                    res = {"offset_sec": diff, "confidence": 0.6 if diff != 0 else 0.3, "method": "creation_time_fallback"}

                sync_pairs.append(
                    {
                        "main_filename": ref["filename"],
                        "secondary_filename": sc["filename"],
                        "secondary_angle": grp,
                        "offset_sec": res["offset_sec"],
                        "confidence": res["confidence"],
                        "method": res["method"],
                        "recommended_color_preset": "insta360_flat_to_hdr" if grp == "cam_drone" else "safa_hdr_daylight",
                    }
                )

    report = {
        "episode_name": episode_name,
        "angle_count": len(angles),
        "angles": {k: {"count": len(v), "label": v[0]["angle_label"], "clips": v} for k, v in angles.items()},
        "clip_angle_map": clip_angle_map,
        "sync_pairs": sync_pairs,
        "is_true_multicam": len(angles) >= 2,
        "summary": (
            f"检测到 {len(angles)} 个机位（{', '.join(angles.keys())}），完成 {len(sync_pairs)} 组声纹/时间同步"
            if len(angles) >= 2
            else "当前目录均为单机位素材（cam_a）；放入尾座/跟拍/无人机素材后点击重新同步即可自动多机位切镜"
        ),
    }
    save_json(ep_dir / "01_analysis" / "multicam_sync.json", report)
    emit_progress(progress_cb, 100, report["summary"])
    return report
