"""BGM 曲库目录读取、波形节拍/能量 Drop 分析与分镜单整帧强拍对齐。"""

from __future__ import annotations

import copy
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

import numpy as np
from scipy.signal import find_peaks

from pipeline.config import (
    BGM_DIR,
    FFMPEG_BIN,
    emit_progress,
    load_json,
    safe_rel_path,
    save_json,
)

CATALOG_PATH: Path = BGM_DIR / "catalog.json"


def list_bgm_catalog() -> dict[str, Any]:
    """读取 assets/bgm/catalog.json，附带本地文件存在状态与推荐场景标签。"""
    raw = load_json(CATALOG_PATH, default={"schema_version": 1, "tracks": []})
    tracks_in = raw.get("tracks", []) if isinstance(raw, dict) else []
    enriched: list[dict[str, Any]] = []

    for item in tracks_in:
        if not isinstance(item, dict):
            continue
        rec = copy.deepcopy(item)
        fname = str(rec.get("filename", ""))
        fp = BGM_DIR / fname
        rec["exists"] = fp.is_file()
        rec["abs_path"] = str(fp)
        rec["rel_path"] = safe_rel_path(fp)

        tags: list[str] = []
        lic = str(rec.get("license", ""))
        if "CC0" in lic:
            tags.append("免署名 CC0")
        elif "CC BY" in lic:
            tags.append("需署名 CC-BY")
        scene_id = str(rec.get("scene_id", ""))
        if scene_id == "synthwave_night":
            tags.append("SAFA 电影速度感")
        elif scene_id == "dnb_sprint":
            tags.append("高速下坡/冲刺")
        elif scene_id == "electronic_house_trance":
            tags.append("电子律动巡航")
        elif scene_id == "scenic_ambient":
            tags.append("日出/风景收尾")
        elif scene_id == "sunny_indie_groove":
            tags.append("晴天城市漫游")

        bpm = rec.get("estimated_bpm")
        if isinstance(bpm, (int, float)):
            if bpm >= 130:
                tags.append("高燃快节奏")
            elif bpm >= 100:
                tags.append("中高速推进")
            else:
                tags.append("舒缓/半拍强律动")
        rec["recommended_tags"] = tags
        enriched.append(rec)

    return {
        "schema_version": raw.get("schema_version", 1) if isinstance(raw, dict) else 1,
        "total_tracks": len(enriched),
        "available_tracks": sum(1 for t in enriched if t["exists"]),
        "tracks": enriched,
    }


def _resolve_bgm_path(bgm_path: Path | str) -> Path:
    p = Path(bgm_path)
    if p.is_file():
        return p.resolve()
    cand = BGM_DIR / p.name
    if cand.is_file():
        return cand.resolve()
    raise FileNotFoundError(f"BGM 音频文件不存在：{bgm_path}")


def _decode_mono_pcm(audio_path: Path, sample_rate: int = 22050) -> np.ndarray:
    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(audio_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "f32le",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    if proc.returncode != 0 or not proc.stdout:
        err = proc.stderr.decode("utf-8", errors="ignore").strip()
        raise RuntimeError(f"解码 BGM 失败：{err or audio_path}")
    return np.frombuffer(proc.stdout, dtype=np.float32)


def _lookup_catalog_entry(bgm_file: Path) -> dict[str, Any] | None:
    cat = load_json(CATALOG_PATH, default={})
    for t in (cat or {}).get("tracks", []):
        if t.get("filename") == bgm_file.name:
            return t
    return None


def analyze_bgm_beats(
    bgm_path: Path | str,
    target_duration_sec: float = 92.0,
    episode_dir: Path | None = None,
    progress_cb: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """用 ffmpeg + numpy/scipy 分析 BGM 的 1s RMS、主 BPM（防半频误判）、强拍相位与 Drop 能量跃升点。"""
    audio_file = _resolve_bgm_path(bgm_path)
    sr = 22050
    emit_progress(progress_cb, 15, "解码 BGM 音频流...")
    samples = _decode_mono_pcm(audio_file, sample_rate=sr)
    duration_sec = float(len(samples)) / sr
    if duration_sec < 2.0:
        raise ValueError(f"BGM 时长过短：{duration_sec:.2f}s")

    emit_progress(progress_cb, 45, "计算 RMS 能量曲线与 onset 包络...")

    # 1. 每秒 RMS（dB）
    n_secs = max(1, int(duration_sec))
    rms_1s_db: list[float] = []
    for sec in range(n_secs):
        seg = samples[sec * sr : (sec + 1) * sr]
        rms = float(np.sqrt(np.mean(seg * seg) + 1e-12))
        rms_1s_db.append(round(20.0 * np.log10(max(rms, 1e-6)), 2))

    # 2. 短时能量差分 onset 包络（hop=512 ≈ 23.22ms）
    hop = 512
    frame_len = 2048
    n_frames = max(1, (len(samples) - frame_len) // hop)
    frames = np.lib.stride_tricks.sliding_window_view(samples, frame_len)[::hop][:n_frames]
    window = np.hanning(frame_len).astype(np.float32)
    spec = np.abs(np.fft.rfft(frames * window, axis=1))
    # 聚焦鼓点与低中频冲击能量（40Hz - 4000Hz）
    freqs = np.fft.rfftfreq(frame_len, d=1.0 / sr)
    band_mask = (freqs >= 40.0) & (freqs <= 4000.0)
    log_band = np.log1p(10.0 * spec[:, band_mask])
    flux = np.diff(log_band, axis=0, prepend=log_band[:1])
    onset_env = np.maximum(0.0, flux).mean(axis=1).astype(np.float64)
    # 减去局部平滑基线增强瞬态峰值
    if len(onset_env) > 15:
        k = np.ones(11, dtype=np.float64) / 11.0
        baseline = np.convolve(np.pad(onset_env, 5, mode="edge"), k, mode="valid")
        onset_env = np.maximum(0.0, onset_env - baseline * 0.75)

    frame_rate = sr / hop  # ~43.066 Hz

    emit_progress(progress_cb, 70, "估计主拍 BPM、强拍间隔与相位...")

    # 3. 自相关估计 BPM（搜索 62 - 188 BPM）
    centered = onset_env - float(np.mean(onset_env))
    n_fft = 1 << (len(centered) * 2 - 1).bit_length()
    fft_c = np.fft.rfft(centered, n=n_fft)
    ac = np.fft.irfft(fft_c * np.conj(fft_c), n=n_fft)[: len(centered)]
    if ac[0] > 0:
        ac = ac / ac[0]

    min_lag = max(2, int(round(frame_rate * 60.0 / 188.0)))
    max_lag = min(len(ac) - 2, int(round(frame_rate * 60.0 / 62.0)))

    raw_bpm = 120.0
    if max_lag > min_lag:
        search = ac[min_lag : max_lag + 1]
        best_rel = int(np.argmax(search))
        best_lag = min_lag + best_rel
        # 抛物线插值精化 lag
        if 0 < best_lag < len(ac) - 1:
            y0, y1, y2 = ac[best_lag - 1], ac[best_lag], ac[best_lag + 1]
            denom = 2.0 * (y0 - 2.0 * y1 + y2)
            delta = (y0 - y2) / denom if abs(denom) > 1e-12 else 0.0
            refined_lag = best_lag + max(-0.5, min(0.5, delta))
        else:
            refined_lag = float(best_lag)
        raw_bpm = 60.0 * frame_rate / refined_lag

    # 防半频误判：当估计 BPM < 95 且倍频落在合理区间（110..186）时，自动提升为主拍并记半拍强拍
    if raw_bpm < 95.0 and 110.0 <= raw_bpm * 2.0 <= 186.0:
        bpm = round(raw_bpm * 2.0, 1)
        half_time_strong_bpm = round(raw_bpm, 1)
        beat_interval = 60.0 / bpm
        strong_beat_interval = 60.0 / half_time_strong_bpm
    elif raw_bpm >= 135.0:
        bpm = round(raw_bpm, 1)
        half_time_strong_bpm = round(raw_bpm / 2.0, 1)
        beat_interval = 60.0 / bpm
        strong_beat_interval = beat_interval * 2.0
    else:
        bpm = round(raw_bpm, 1)
        half_time_strong_bpm = round(raw_bpm / 2.0, 1)
        beat_interval = 60.0 / bpm
        strong_beat_interval = beat_interval

    # 4. 相位估计：在 [0, beat_interval) 内按 5ms 网格最大化脉冲对齐能量
    t_env = np.arange(len(onset_env), dtype=np.float64) / frame_rate
    phase_grid = np.arange(0.0, beat_interval, 0.005)
    best_phase = 0.0
    best_score = -1.0
    # 取前 120s 估相位，兼顾速度与代表性
    max_phase_t = min(duration_sec, 120.0)
    for ph in phase_grid:
        beat_ts = np.arange(ph, max_phase_t, beat_interval)
        idxs = np.clip(np.round(beat_ts * frame_rate).astype(int), 0, len(onset_env) - 1)
        score = float(np.sum(onset_env[idxs]))
        if score > best_score:
            best_score = score
            best_phase = float(ph)
    phase_sec = round(best_phase, 3)

    # 5. 检测能量跃升点（Drop / 副歌切入点）
    drop_points: list[dict[str, Any]] = []
    if len(rms_1s_db) >= 12:
        rms_arr = np.array(rms_1s_db, dtype=np.float64)
        deltas = np.zeros(len(rms_arr), dtype=np.float64)
        for s in range(4, len(rms_arr) - 4):
            before = float(np.mean(rms_arr[max(0, s - 6) : s]))
            after = float(np.mean(rms_arr[s : min(len(rms_arr), s + 4)]))
            deltas[s] = after - before
        peaks, _ = find_peaks(deltas, height=2.8, distance=10)
        for pk in peaks:
            s_idx = int(pk)
            before = float(np.mean(rms_arr[max(0, s_idx - 6) : s_idx]))
            after = float(np.mean(rms_arr[s_idx : min(len(rms_arr), s_idx + 4)]))
            drop_points.append(
                {
                    "time_sec": round(float(s_idx), 2),
                    "delta_db": round(after - before, 2),
                    "rms_before_db": round(before, 2),
                    "rms_after_db": round(after, 2),
                }
            )
        drop_points.sort(key=lambda d: -d["delta_db"])
        drop_points = drop_points[:8]
        drop_points.sort(key=lambda d: d["time_sec"])

    # 6. 推荐选段起止
    eff_target = min(float(target_duration_sec), max(10.0, duration_sec - 1.0))
    early_drops = [d for d in drop_points if 6.0 <= d["time_sec"] <= 30.0]
    if early_drops and duration_sec >= eff_target + phase_sec:
        sel_start = phase_sec
        sel_reason = (
            f"从片头相位 {phase_sec:.3f}s 起用，保留自然前奏引入，并在 ~{early_drops[0]['time_sec']:.1f}s "
            f"处迎来能量跃升（+{early_drops[0]['delta_db']:.1f} dB），顺滑推进至结尾淡出。"
        )
    else:
        # 寻找能量均值高且有起伏的窗口
        win_sec = max(10, int(round(eff_target)))
        best_start_sec = 0
        if len(rms_1s_db) > win_sec + 2:
            rms_arr = np.array(rms_1s_db, dtype=np.float64)
            best_win_score = -1e9
            for st in range(0, len(rms_arr) - win_sec, 2):
                seg = rms_arr[st : st + win_sec]
                sc = float(np.mean(seg)) + 0.3 * float(np.std(seg))
                if sc > best_win_score:
                    best_win_score = sc
                    best_start_sec = st
        # 将起点吸附到最近强拍
        n_grids = round(max(0.0, best_start_sec - phase_sec) / strong_beat_interval)
        sel_start = round(phase_sec + n_grids * strong_beat_interval, 3)
        sel_start = min(sel_start, max(0.0, duration_sec - eff_target))
        sel_reason = (
            f"选取能量饱满且动态起伏均衡的 {sel_start:.2f}s–{sel_start + eff_target:.2f}s 段落（已对齐强拍相位）。"
        )

    # 7. 生成完整节拍序列
    max_env = float(np.max(onset_env)) if len(onset_env) > 0 and np.max(onset_env) > 0 else 1.0
    beats_list: list[dict[str, Any]] = []
    strong_step = 2 if abs(strong_beat_interval - 2.0 * beat_interval) < 0.05 else 1
    b_idx = 0
    t_cur = phase_sec
    while t_cur <= duration_sec:
        e_idx = min(len(onset_env) - 1, max(0, int(round(t_cur * frame_rate))))
        beats_list.append(
            {
                "beat_idx": b_idx,
                "time_sec": round(t_cur, 3),
                "is_strong_beat": (b_idx % strong_step == 0),
                "is_downbeat": (b_idx % 4 == 0),
                "strength": round(float(onset_env[e_idx] / max_env), 4),
            }
        )
        b_idx += 1
        t_cur = phase_sec + b_idx * beat_interval

    cat_entry = _lookup_catalog_entry(audio_file) or {}
    result: dict[str, Any] = {
        "track": cat_entry.get("title") or audio_file.stem,
        "artist": cat_entry.get("artist") or "Unknown",
        "url": cat_entry.get("download_url") or cat_entry.get("source_page") or "",
        "file": str(audio_file),
        "filename": audio_file.name,
        "license": cat_entry.get("license") or "Local / User Provided",
        "attribution": cat_entry.get("attribution") or "",
        "duration_sec": round(duration_sec, 3),
        "bpm": bpm,
        "half_time_strong_bpm": half_time_strong_bpm,
        "beat_interval_sec": round(beat_interval, 4),
        "strong_beat_interval_sec": round(strong_beat_interval, 4),
        "phase_sec": phase_sec,
        "selected_bgm_start_sec": round(sel_start, 3),
        "selected_bgm_duration_sec": round(eff_target, 2),
        "selection_reason": sel_reason,
        "drop_points": drop_points,
        "rms_1s_db": rms_1s_db,
        "beats": beats_list,
    }

    if episode_dir is not None:
        ep_path = Path(episode_dir)
        save_json(ep_path / "01_analysis" / "beats.json", result)

    emit_progress(progress_cb, 100, "BGM 节拍分析完成")
    return result


def align_shotlist_to_beats(shotlist: dict[str, Any], beats: dict[str, Any]) -> dict[str, Any]:
    """将分镜单所有镜头的出点/帧数按 target_fps 整帧量化至 strong_beat_interval_sec 网格。

    强制保持 speed=1.0 与 digital_nd=False，切点误差严格控制在 <= 1000/(2*fps) ms。
    """
    aligned = copy.deepcopy(shotlist)
    fps = int(aligned.get("target_fps", 24) or 24)
    aligned["target_fps"] = fps

    grid = float(
        (beats or {}).get("strong_beat_interval_sec")
        or (aligned.get("bgm") or {}).get("strong_beat_interval_sec")
        or 0.8
    )
    if grid <= 0.05:
        grid = 0.8

    # 同步刷新 BGM 元数据
    if isinstance(beats, dict) and beats:
        bgm_meta = aligned.setdefault("bgm", {})
        if beats.get("track"):
            bgm_meta["track"] = beats["track"]
        if beats.get("artist"):
            bgm_meta["artist"] = beats["artist"]
        if beats.get("license"):
            bgm_meta["license"] = beats["license"]
        if beats.get("file"):
            bgm_meta["file"] = beats["file"]
        if beats.get("selected_bgm_start_sec") is not None:
            bgm_meta["bgm_start_sec"] = float(beats["selected_bgm_start_sec"])
        elif beats.get("phase_sec") is not None:
            bgm_meta["bgm_start_sec"] = float(beats["phase_sec"])
        if beats.get("bpm") is not None:
            bgm_meta["bpm"] = float(beats["bpm"])
        bgm_meta["strong_beat_interval_sec"] = round(grid, 4)

    shots = aligned.get("shots", []) or []
    prev_out = 0.0
    total_frames = 0

    for idx, shot in enumerate(shots):
        # 红线锁定：全原速 1.0x，禁止后期数字 ND
        shot["speed"] = 1.0
        shot["digital_nd"] = False

        start_sec = float(shot.get("start_sec", 0.0))
        end_sec = float(shot.get("end_sec", start_sec + 4.0))
        raw_dur = max(grid, end_sec - start_sec)

        trans = str(shot.get("transition_in", "beat_cut"))
        dissolve_dur = 0.0
        if idx > 0 and "dissolve" in trans:
            m = re.search(r"([0-9]+(?:\.[0-9]+)?)", trans)
            dissolve_dur = float(m.group(1)) if m else 0.25

        timeline_in = max(0.0, prev_out - dissolve_dur)
        ideal_out = timeline_in + raw_dur

        # 吸附到最近强拍网格，并确保镜头时长至少 1 个强拍周期
        grid_idx = max(1, int(round(ideal_out / grid)))
        target_out = grid_idx * grid
        while target_out - timeline_in < max(1.0, grid * 0.9):
            grid_idx += 1
            target_out = grid_idx * grid

        n_frames = max(fps, int(round((target_out - timeline_in) * fps)))
        out_dur_sec = n_frames / float(fps)
        timeline_out = timeline_in + out_dur_sec

        # 复核切点与最近强拍网格的毫秒误差（理论 <= 1000/(2*fps) ms）
        nearest_grid = round(timeline_out / grid) * grid
        err_ms = (timeline_out - nearest_grid) * 1000.0
        max_allowed_ms = 1000.0 / (2.0 * fps) + 0.5
        if abs(err_ms) > max_allowed_ms:
            # 微调 +/-1 帧确保最优贴合
            cand_frames = [f for f in (n_frames - 1, n_frames, n_frames + 1) if f >= fps]
            best_f = min(
                cand_frames,
                key=lambda f: abs((timeline_in + f / float(fps)) - round((timeline_in + f / float(fps)) / grid) * grid),
            )
            n_frames = best_f
            out_dur_sec = n_frames / float(fps)
            timeline_out = timeline_in + out_dur_sec
            nearest_grid = round(timeline_out / grid) * grid
            err_ms = (timeline_out - nearest_grid) * 1000.0

        shot["start_sec"] = round(start_sec, 3)
        shot["end_sec"] = round(start_sec + out_dur_sec, 3)
        shot["n_frames"] = n_frames
        shot["out_dur_sec"] = round(out_dur_sec, 6)
        shot["timeline_in_sec"] = round(timeline_in, 4)
        shot["timeline_out_sec"] = round(timeline_out, 4)
        shot["nearest_beat_err_ms"] = round(err_ms, 1)

        prev_out = timeline_out
        total_frames += n_frames

    aligned["actual_total_sec"] = round(prev_out, 3)
    aligned["total_frames"] = total_frames
    return aligned
