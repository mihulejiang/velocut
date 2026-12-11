"""BGM 曲库目录读取、波形节拍/能量 Drop 分析与分镜单整帧强拍对齐。"""

from __future__ import annotations

import copy
import math
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

import numpy as np
from scipy.signal import find_peaks

from pipeline.config import (
    BGM_DIR,
    FFMPEG_BIN,
    FFPROBE_BIN,
    emit_progress,
    load_json,
    safe_rel_path,
    save_json,
)

CATALOG_PATH: Path = BGM_DIR / "catalog.json"
ALLOWED_BGM_EXTENSIONS: frozenset[str] = frozenset({".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg"})
MAX_BGM_UPLOAD_BYTES: int = 40 * 1024 * 1024  # 40 MB


def is_custom_bgm_track(track: dict[str, Any] | None) -> bool:
    """判断曲目是否为用户上传的自定义 BGM（严格区分于内置合规曲库）。"""
    if not isinstance(track, dict):
        return False
    return bool(track.get("is_local_upload") or track.get("scene_id") == "user_local")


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
        rec["is_custom"] = is_custom_bgm_track(rec)

        tags: list[str] = []
        lic = str(rec.get("license", ""))
        if "CC0" in lic:
            tags.append("免署名 CC0")
        elif "NCS" in lic:
            tags.append("NCS 创作者免费")
        elif "CC BY" in lic:
            tags.append("需署名 CC-BY")
        elif "Local" in lic or "本地" in lic:
            tags.append("本地导入")
        scene_id = str(rec.get("scene_id", ""))
        if scene_id == "china_hot_ncs":
            tags.append("国内热门骑行破风")
        elif scene_id == "user_local":
            tags.append("自定义导入")
        elif scene_id == "synthwave_night":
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


def _resolve_bgm_path(bgm_path: Path | str, *, restrict_to_bgm_dir: bool = False) -> Path:
    raw = str(bgm_path or "").strip()
    if not raw or "\x00" in raw:
        raise ValueError(f"非法 BGM 路径：{bgm_path!r}")
    p = Path(raw)
    if ".." in p.parts:
        raise ValueError(f"非法 BGM 路径（禁止路径穿越）：{bgm_path!r}")
    bgm_root = BGM_DIR.resolve()
    if restrict_to_bgm_dir:
        if p.is_absolute():
            cand = p.resolve()
        else:
            cand = (bgm_root / p).resolve()
        try:
            cand.relative_to(bgm_root)
        except ValueError as exc:
            raise ValueError(f"BGM 文件必须位于曲库目录内：{bgm_path}") from exc
        if cand.suffix.lower() not in ALLOWED_BGM_EXTENSIONS:
            raise ValueError(f"不支持的 BGM 音频格式：{cand.suffix}")
        if cand.is_file():
            return cand
        raise FileNotFoundError(f"BGM 音频文件不存在：{bgm_path}")
    if p.is_absolute():
        resolved = p.resolve()
        if resolved.is_file():
            if resolved.suffix.lower() not in ALLOWED_BGM_EXTENSIONS:
                raise ValueError(f"不支持的 BGM 音频格式：{resolved.suffix}")
            return resolved
    cand = (bgm_root / p).resolve()
    try:
        cand.relative_to(bgm_root)
    except ValueError as exc:
        raise ValueError(f"非法 BGM 路径（越出曲库目录）：{bgm_path}") from exc
    if cand.suffix.lower() not in ALLOWED_BGM_EXTENSIONS:
        raise ValueError(f"不支持的 BGM 音频格式：{cand.suffix}")
    if cand.is_file():
        return cand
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


def import_local_bgm_file(
    filename: str,
    raw_bytes: bytes,
    *,
    title: str | None = None,
    artist: str | None = None,
    license_str: str | None = None,
) -> dict[str, Any]:
    """导入用户本地音频文件至 assets/bgm/，通过 ffprobe 合法性校验与节拍测量后写入 catalog.json。"""
    import json as _json
    import uuid as _uuid

    if not raw_bytes:
        raise ValueError("上传的音频内容为空")
    if len(raw_bytes) > MAX_BGM_UPLOAD_BYTES:
        raise ValueError(f"音频文件超过上限（最大 {MAX_BGM_UPLOAD_BYTES // (1024 * 1024)} MB）")

    raw_name = Path(str(filename or "").strip()).name
    if not raw_name or raw_name in (".", ".."):
        raise ValueError("缺少有效音频文件名")
    ext = Path(raw_name).suffix.lower()
    if ext not in ALLOWED_BGM_EXTENSIONS:
        raise ValueError(f"不支持的音频格式：{ext}（支持 {', '.join(sorted(ALLOWED_BGM_EXTENSIONS))}）")

    stem_clean = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", Path(raw_name).stem).strip("._")
    if not stem_clean:
        stem_clean = f"local_bgm_{_uuid.uuid4().hex[:6]}"

    BGM_DIR.mkdir(parents=True, exist_ok=True)
    target = BGM_DIR / f"{stem_clean}{ext}"
    ver = 2
    while target.exists():
        target = BGM_DIR / f"{stem_clean}-v{ver}{ext}"
        ver += 1

    tmp_file = BGM_DIR / f".tmp_upload_{_uuid.uuid4().hex[:8]}{ext}"
    try:
        tmp_file.write_bytes(raw_bytes)
        probe_proc = subprocess.run(
            [
                FFPROBE_BIN,
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(tmp_file),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if probe_proc.returncode != 0 or not probe_proc.stdout.strip():
            raise ValueError("音频文件无法解析，请确认是有效的音频格式")
        probe = _json.loads(probe_proc.stdout)
        audio_streams = [s for s in probe.get("streams", []) if s.get("codec_type") == "audio"]
        if not audio_streams:
            raise ValueError("未检测到有效音轨流，无法作为 BGM 导入")

        fmt = probe.get("format") or {}
        st0 = audio_streams[0]
        dur_sec = float(fmt.get("duration") or st0.get("duration") or 0.0)
        if dur_sec < 1.0:
            raise ValueError(f"音频时长过短（{dur_sec:.2f}s），至少需 >= 1.0 秒")

        pcm = _decode_mono_pcm(tmp_file, sample_rate=16000)
        rms_db = round(float(20.0 * np.log10(np.sqrt(np.mean(pcm ** 2) + 1e-12))), 2)
        peak_db = round(float(20.0 * np.log10(np.max(np.abs(pcm)) + 1e-12)), 2)

        tmp_file.replace(target)
    except Exception:
        try:
            if tmp_file.exists():
                tmp_file.unlink()
        except OSError:
            pass
        raise

    # 尝试估计 BPM（允许极短测试音轨平滑回退）
    est_bpm = 120.0
    try:
        b_info = analyze_bgm_beats(target)
        est_bpm = round(float(b_info.get("bpm") or 120.0), 1)
    except Exception:
        est_bpm = 120.0

    bitrate_raw = float(fmt.get("bit_rate") or st0.get("bit_rate") or 0.0)
    bitrate_kbps = round(bitrate_raw / 1000.0, 1) if bitrate_raw > 0 else round((len(raw_bytes) * 8.0 / max(1.0, dur_sec)) / 1000.0, 1)
    clean_title = (title or "").strip() or stem_clean.replace("_", " ")
    clean_artist = (artist or "").strip() or "本地导入"
    clean_license = (license_str or "").strip() or "User Local Audio（仅限个人/已授权使用）"

    entry: dict[str, Any] = {
        "scene_id": "user_local",
        "scene_name": "本地导入 / 自定义曲库",
        "filename": target.name,
        "title": clean_title,
        "artist": clean_artist,
        "style_tag": "Local Upload / 自定义音频",
        "scene_fit": "用户自行导入的本地 BGM（已校验音轨并测算 BPM，可用于任意期次强拍对齐）",
        "source_page": "",
        "download_url": "",
        "license": clean_license,
        "attribution": f"Music: {clean_title} — {clean_artist} ({clean_license})",
        "is_preexisting": False,
        "is_local_upload": True,
        "duration_sec": round(dur_sec, 2),
        "bitrate_kbps": bitrate_kbps,
        "codec": str(st0.get("codec_name") or ext.lstrip(".")),
        "sample_rate_hz": int(st0.get("sample_rate") or 44100),
        "channels": int(st0.get("channels") or 2),
        "size_bytes": len(raw_bytes),
        "rms_db": rms_db,
        "peak_db": peak_db,
        "clip_ratio": 0.0,
        "estimated_bpm": est_bpm,
    }

    cat = load_json(CATALOG_PATH, default={"schema_version": 1, "tracks": []})
    if not isinstance(cat, dict):
        cat = {"schema_version": 1, "tracks": []}
    tracks = [t for t in cat.get("tracks", []) if isinstance(t, dict) and t.get("filename") != target.name]
    tracks.insert(0, entry)
    cat["tracks"] = tracks
    cat["total_tracks"] = len(tracks)
    cat["new_tracks_added"] = sum(1 for t in tracks if not t.get("is_preexisting"))
    save_json(CATALOG_PATH, cat)

    return {
        **entry,
        "exists": True,
        "is_custom": True,
        "abs_path": str(target.resolve()),
        "rel_path": safe_rel_path(target),
    }


def delete_custom_bgm_file(filename: str) -> dict[str, Any]:
    """删除用户上传的自定义 BGM；严格禁止删除内置合规曲目。"""
    raw_name = str(filename or "").strip()
    if (
        not raw_name
        or "\x00" in raw_name
        or "/" in raw_name
        or "\\" in raw_name
        or ".." in raw_name
        or raw_name.startswith(".")
    ):
        raise ValueError(f"非法 BGM 文件名：{filename!r}")

    bgm_root = BGM_DIR.resolve()
    target = (bgm_root / raw_name).resolve()
    if target.parent != bgm_root:
        raise ValueError(f"非法 BGM 路径越界：{filename!r}")

    cat = load_json(CATALOG_PATH, default={"schema_version": 1, "tracks": []})
    if not isinstance(cat, dict):
        cat = {"schema_version": 1, "tracks": []}
    tracks = [t for t in cat.get("tracks", []) if isinstance(t, dict)]
    matched = next((t for t in tracks if t.get("filename") == raw_name), None)
    if matched is None:
        raise FileNotFoundError(f"曲库中未找到曲目：{raw_name}")
    if not is_custom_bgm_track(matched):
        raise PermissionError(f"禁止删除内置合规 BGM 曲目：{raw_name}（仅允许删除用户上传的自定义音频）")

    if target.is_file():
        target.unlink()

    remaining = [t for t in tracks if t.get("filename") != raw_name]
    cat["tracks"] = remaining
    cat["total_tracks"] = len(remaining)
    cat["new_tracks_added"] = sum(1 for t in remaining if not t.get("is_preexisting"))
    save_json(CATALOG_PATH, cat)
    return {
        "deleted": raw_name,
        "title": matched.get("title") or raw_name,
    }


def analyze_bgm_beats(
    bgm_path: Path | str,
    target_duration_sec: float = 92.0,
    episode_dir: Path | None = None,
    progress_cb: Callable[[str, float], None] | None = None,
    *,
    restrict_to_bgm_dir: bool = False,
) -> dict[str, Any]:
    """用 ffmpeg + numpy/scipy 分析 BGM 的 1s RMS、主 BPM（防半频误判）、强拍相位与 Drop 能量跃升点。"""
    audio_file = _resolve_bgm_path(bgm_path, restrict_to_bgm_dir=restrict_to_bgm_dir)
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

    # 5. 检测能量跃升点（Drop / 副歌切入点）与 Intro/Build-up/Drop/Outro 段落结构
    drop_points: list[dict[str, Any]] = []
    if len(rms_1s_db) >= 12:
        rms_arr = np.array(rms_1s_db, dtype=np.float64)
        deltas = np.zeros(len(rms_arr), dtype=np.float64)
        for s in range(4, len(rms_arr) - 4):
            before = float(np.mean(rms_arr[max(0, s - 6) : s]))
            after = float(np.mean(rms_arr[s : min(len(rms_arr), s + 4)]))
            deltas[s] = after - before
        peaks, _ = find_peaks(deltas, height=2.5, distance=10)
        for pk in peaks:
            s_idx = int(pk)
            before = float(np.mean(rms_arr[max(0, s_idx - 6) : s_idx]))
            after = float(np.mean(rms_arr[s_idx : min(len(rms_arr), s_idx + 4)]))
            # 精确吸附到最近的强拍网格点（相位于 phase_sec）
            n_g = max(1, int(round((float(s_idx) - phase_sec) / strong_beat_interval)))
            q_sec = round(phase_sec + n_g * strong_beat_interval, 3)
            drop_points.append(
                {
                    "time_sec": round(float(s_idx), 2),
                    "quantized_sec": q_sec,
                    "delta_db": round(after - before, 2),
                    "rms_before_db": round(before, 2),
                    "rms_after_db": round(after, 2),
                }
            )
        drop_points.sort(key=lambda d: -d["delta_db"])
        drop_points = drop_points[:8]
        drop_points.sort(key=lambda d: d["time_sec"])

    sections = _derive_bgm_sections(rms_1s_db, drop_points, phase_sec, strong_beat_interval, duration_sec)
    breakdowns, silent_pauses, natural_outro_sec = _analyze_musical_structure(
        samples=samples,
        sr=sr,
        rms_1s_db=rms_1s_db,
        duration_sec=duration_sec,
        target_duration_sec=float(target_duration_sec),
        phase_sec=phase_sec,
        strong_beat_interval=strong_beat_interval,
    )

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
        "sections": sections,
        "breakdowns": breakdowns,
        "silent_pauses": silent_pauses,
        "natural_outro_sec": natural_outro_sec,
        "rms_1s_db": rms_1s_db,
        "beats": beats_list,
    }

    if episode_dir is not None:
        ep_path = Path(episode_dir)
        save_json(ep_path / "01_analysis" / "beats.json", result)

    emit_progress(progress_cb, 100, "BGM 节拍分析完成")
    return result


def _derive_bgm_sections(
    rms_1s_db: list[float],
    drop_points: list[dict[str, Any]],
    phase_sec: float,
    strong_beat_interval: float,
    duration_sec: float,
) -> dict[str, Any]:
    """根据 1s 能量曲线与 Drop 峰推导 Intro / Build-up / Primary Drop / Outro 段落结构。"""
    grid = max(0.2, float(strong_beat_interval or 0.8))
    enriched_drops: list[dict[str, Any]] = []
    for d in drop_points or []:
        t_raw = float(d.get("time_sec", 0.0))
        q = float(d.get("quantized_sec") or (phase_sec + max(1, round((t_raw - phase_sec) / grid)) * grid))
        enriched_drops.append(
            {
                "raw_sec": round(t_raw, 2),
                "quantized_sec": round(q, 3),
                "delta_db": round(float(d.get("delta_db", 0.0)), 2),
            }
        )

    # 若 drop_points 缺失（兼容旧 beats.json），从 rms_1s_db 现场检测
    if not enriched_drops and len(rms_1s_db) >= 12:
        rms_arr = np.array(rms_1s_db, dtype=np.float64)
        deltas = np.zeros(len(rms_arr), dtype=np.float64)
        for s in range(4, len(rms_arr) - 4):
            before = float(np.mean(rms_arr[max(0, s - 6) : s]))
            after = float(np.mean(rms_arr[s : min(len(rms_arr), s + 4)]))
            deltas[s] = after - before
        peaks, _ = find_peaks(deltas, height=2.5, distance=10)
        for pk in peaks:
            t_raw = float(pk)
            q = phase_sec + max(1, round((t_raw - phase_sec) / grid)) * grid
            enriched_drops.append({"raw_sec": round(t_raw, 2), "quantized_sec": round(q, 3), "delta_db": round(float(deltas[pk]), 2)})
        enriched_drops.sort(key=lambda x: x["raw_sec"])

    early = [d for d in enriched_drops if 6.0 <= d["quantized_sec"] <= 48.0]
    primary = max(early, key=lambda d: d["delta_db"]) if early else (max(enriched_drops, key=lambda d: d["delta_db"]) if enriched_drops else None)
    primary_drop_sec = primary["quantized_sec"] if primary else round(phase_sec + round(16.0 / grid) * grid, 3)

    # 检测尾奏衰减点
    outro_start = round(max(0.0, duration_sec - 16.0), 1)
    if len(rms_1s_db) >= 20:
        tail_ref = float(np.percentile(rms_1s_db, 65))
        for sec in range(len(rms_1s_db) - 1, max(10, len(rms_1s_db) - 45), -1):
            if rms_1s_db[sec] >= tail_ref - 2.5:
                outro_start = float(min(len(rms_1s_db), sec + 2))
                break

    return {
        "intro_end_sec": primary_drop_sec,
        "build_up_start_sec": round(max(phase_sec, primary_drop_sec - 4.0 * grid), 3),
        "primary_drop_sec": primary_drop_sec,
        "climax_drops": enriched_drops[:6],
        "outro_start_sec": outro_start,
    }


def _analyze_musical_structure(
    samples: np.ndarray,
    sr: int,
    rms_1s_db: list[float],
    duration_sec: float,
    target_duration_sec: float,
    phase_sec: float,
    strong_beat_interval: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], float | None]:
    """基于 1s 与 0.25s RMS 能量包络检测：
    - breakdowns: 连续 >= 3s 且低于曲目活跃中位 RMS >= 4.0 dB 的舒缓呼吸段落
    - silent_pauses: 高能爆发前 0.5s–3.0s、低于邻近 RMS >= 8.0 dB 的悬念静音停顿
    - natural_outro_sec: target_duration_sec 附近 [max(30, T-15), T+20] 内的最佳自然收尾衰减点
    """
    breakdowns: list[dict[str, Any]] = []
    silent_pauses: list[dict[str, Any]] = []
    natural_outro_sec: float | None = None

    if len(rms_1s_db) < 4:
        return breakdowns, silent_pauses, natural_outro_sec

    rms_arr = np.array(rms_1s_db, dtype=np.float64)
    peak_1s = float(np.max(rms_arr))
    active_floor = max(-55.0, peak_1s - 25.0)
    active_vals = rms_arr[rms_arr >= active_floor]
    active_median_db = float(np.median(active_vals)) if len(active_vals) >= 3 else float(np.median(rms_arr))

    # 1. Breakdowns: 连续 >= 3s 且比活跃中位 RMS 低 >= 4.0 dB（排除纯数字静音 < -65 dB）
    is_calm = (active_median_db - rms_arr >= 4.0) & (rms_arr > -65.0)
    run_start: int | None = None
    n_secs = len(rms_arr)
    for sec in range(n_secs + 1):
        in_run = sec < n_secs and bool(is_calm[sec])
        if in_run:
            if run_start is None:
                run_start = sec
        elif run_start is not None:
            run_end = sec
            run_dur = run_end - run_start
            if run_dur >= 3:
                seg_vals = rms_arr[run_start:run_end]
                avg_db = float(np.mean(seg_vals))
                drop_below = active_median_db - avg_db
                if drop_below >= 4.0:
                    breakdowns.append(
                        {
                            "start_sec": round(float(run_start), 2),
                            "end_sec": round(min(duration_sec, float(run_end)), 2),
                            "duration_sec": round(min(duration_sec, float(run_end)) - float(run_start), 2),
                            "avg_db": round(avg_db, 2),
                            "drop_below_median_db": round(drop_below, 2),
                        }
                    )
            run_start = None

    # 2. Silent pauses: 0.25s 分辨率下检测高能爆发前 0.5s–3.0s、低于邻近 RMS >= 8.0 dB 的悬念停顿
    step_sec = 0.25
    win_samples = max(1, int(round(sr * step_sec)))
    n_bins = len(samples) // win_samples
    if n_bins >= 16:
        trimmed = samples[: n_bins * win_samples].reshape(n_bins, win_samples)
        rms_q = np.sqrt(np.mean(trimmed.astype(np.float64) ** 2, axis=1) + 1e-12)
        rms_q_db = 20.0 * np.log10(np.maximum(rms_q, 1e-6))

        # 局部 ±5s（41 格 = 10.25s）75 分位参考能量：不受 0.5–3.0s 短暂停顿拖累
        half_w = 20
        local_ref = np.empty(n_bins, dtype=np.float64)
        for i in range(n_bins):
            lo = max(0, i - half_w)
            hi = min(n_bins, i + half_w + 1)
            local_ref[i] = float(np.percentile(rms_q_db[lo:hi], 75))

        is_dip = (local_ref - rms_q_db) >= 8.0
        dip_start: int | None = None
        for b in range(n_bins + 1):
            in_dip = b < n_bins and bool(is_dip[b])
            if in_dip:
                if dip_start is None:
                    dip_start = b
            elif dip_start is not None:
                dip_end = b
                dur_s = (dip_end - dip_start) * step_sec
                if 0.5 <= dur_s <= 3.0 and dip_start >= 4 and dip_end <= n_bins - 4:
                    before_slice = rms_q_db[max(0, dip_start - 8) : dip_start]
                    after_slice = rms_q_db[dip_end : min(n_bins, dip_end + 12)]
                    dip_slice = rms_q_db[dip_start:dip_end]
                    before_db = float(np.mean(before_slice))
                    after_db = float(np.mean(after_slice))
                    adj_db = 0.5 * (before_db + after_db)
                    dip_avg_db = float(np.mean(dip_slice))
                    min_db = float(np.min(dip_slice))
                    if (
                        before_db > -45.0
                        and (adj_db - dip_avg_db) >= 8.0
                        and (after_db - dip_avg_db) >= 8.0
                        and after_db >= active_median_db - 2.0
                        and after_db >= before_db - 2.0
                    ):
                        silent_pauses.append(
                            {
                                "start_sec": round(dip_start * step_sec, 2),
                                "end_sec": round(dip_end * step_sec, 2),
                                "duration_sec": round(dur_s, 2),
                                "min_db": round(min_db, 2),
                            }
                        )
                dip_start = None

    # 3. Natural outro: 在 [max(30, target_duration_sec - 15), target_duration_sec + 20] 内寻找 2–3s 能量骤降 >= 4.0 dB 的自然收尾点
    win_lo = max(30.0, float(target_duration_sec) - 15.0)
    win_hi = min(duration_sec - 2.0, float(target_duration_sec) + 20.0)
    if win_hi >= win_lo and n_secs >= 6:
        s_lo = max(3, int(math.ceil(win_lo)))
        s_hi = min(n_secs - 2, int(math.floor(win_hi)))
        best_score = -1e9
        best_sec: float | None = None
        grid = max(0.2, float(strong_beat_interval or 0.8))

        for s in range(s_lo, s_hi + 1):
            before_3s = float(np.mean(rms_arr[max(0, s - 3) : s]))
            before_2s = float(np.mean(rms_arr[max(0, s - 2) : s]))
            after_2s = float(np.mean(rms_arr[s : min(n_secs, s + 2)]))
            after_3s = float(np.mean(rms_arr[s : min(n_secs, s + 3)]))
            drop_db = max(before_3s - after_3s, before_2s - after_2s, before_3s - after_2s)
            if drop_db >= 4.0 and max(before_3s, before_2s) >= active_median_db - 6.0:
                score = drop_db - 0.15 * abs(float(s) - float(target_duration_sec))
                if score > best_score:
                    best_score = score
                    best_sec = float(s)

        if best_sec is not None:
            q_sec = round(phase_sec + round((best_sec - phase_sec) / grid) * grid, 3)
            if win_lo <= q_sec <= min(duration_sec, float(target_duration_sec) + 20.0):
                natural_outro_sec = q_sec
            else:
                natural_outro_sec = round(best_sec, 3)

    return breakdowns, silent_pauses, natural_outro_sec


def _score_climax_shot(shot: dict[str, Any], idx: int, total_shots: int) -> float:
    """启发式评估镜头的高潮强度，用于自动锁定撞向音乐 Drop 的关键动作镜。"""
    if shot.get("is_climax"):
        return 1000.0
    text = f"{shot.get('act', '')} {shot.get('notes', '')}".lower()
    score = 0.0
    for kw, w in (
        ("最高潮", 40.0),
        ("高潮", 32.0),
        ("冲出", 22.0),
        ("大左弯", 18.0),
        ("压弯", 16.0),
        ("下坡", 16.0),
        ("冲刺", 16.0),
        ("落日", 14.0),
        ("长堤", 14.0),
        ("追击", 12.0),
        ("极速", 18.0),
    ):
        if kw in text:
            score += w
    dur = float(shot.get("end_sec", 0.0)) - float(shot.get("start_sec", 0.0))
    score += min(12.0, max(0.0, dur))
    # 避免选首镜和收尾镜撞 Drop
    if idx == 0 or idx >= total_shots - 1:
        score -= 50.0
    return score


def _quantize_pass(
    shots: list[dict[str, Any]],
    fps: int,
    grid: float,
    clip_max_dur: dict[str, float] | None = None,
) -> tuple[float, int]:
    """将镜头序列按整帧量化到强拍网格，就地更新 timeline_in/out/n_frames/nearest_beat_err_ms，并防超原片 EOF。"""
    prev_out = 0.0
    total_frames = 0
    for idx, shot in enumerate(shots):
        shot["speed"] = 1.0
        shot["digital_nd"] = False
        start_sec = float(shot.get("start_sec", 0.0))
        end_sec = float(shot.get("end_sec", start_sec + 4.0))
        raw_dur = max(grid, end_sec - start_sec)

        trans = str(shot.get("transition_in", "beat_cut")).lower()
        dissolve_dur = 0.0
        if idx > 0 and not trans.startswith("fade_in") and any(
            k in trans for k in ("dissolve", "crossfade", "smoothleft", "smoothright", "smoothup", "smoothdown", "fadeblack", "wipeleft", "wiperight")
        ):
            m = re.search(r"([0-9]+(?:\.[0-9]+)?)", trans)
            dissolve_dur = min(0.8, max(0.12, float(m.group(1)) if m else 0.25))

        timeline_in = max(0.0, prev_out - dissolve_dur)
        ideal_out = timeline_in + raw_dur

        grid_idx = max(1, int(round(ideal_out / grid)))
        target_out = grid_idx * grid
        while target_out - timeline_in < max(1.0, grid * 0.9):
            grid_idx += 1
            target_out = grid_idx * grid

        n_frames = max(fps, int(round((target_out - timeline_in) * fps)))
        out_dur_sec = n_frames / float(fps)
        timeline_out = timeline_in + out_dur_sec

        nearest_grid = round(timeline_out / grid) * grid
        err_ms = (timeline_out - nearest_grid) * 1000.0
        max_allowed_ms = 1000.0 / (2.0 * fps) + 0.5
        if abs(err_ms) > max_allowed_ms:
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

        # 防止量化后出点超出源片 EOF：优先沿强拍网格向下回退，确保永不超界
        if clip_max_dur:
            max_clip_d = clip_max_dur.get(str(shot.get("filename", "")))
            if max_clip_d and max_clip_d > 0 and (start_sec + out_dur_sec > max_clip_d - 0.05):
                max_frames = max(fps, int(math.floor((max_clip_d - 0.05 - start_sec) * fps)))
                clamped_nf: int | None = None
                step_idx = int(round((timeline_in + max_frames / float(fps)) / grid))
                while step_idx >= 1:
                    cand_target = step_idx * grid
                    raw_cand_nf = int(round((cand_target - timeline_in) * fps))
                    if raw_cand_nf < fps:
                        break
                    cand_choices = [
                        f for f in (raw_cand_nf - 1, raw_cand_nf, raw_cand_nf + 1) if fps <= f <= max_frames
                    ]
                    if cand_choices:
                        best_cand = min(
                            cand_choices,
                            key=lambda f: abs((timeline_in + f / float(fps)) - cand_target),
                        )
                        if start_sec + best_cand / float(fps) <= max_clip_d - 0.05 + 1e-6:
                            clamped_nf = best_cand
                            break
                    step_idx -= 1
                n_frames = clamped_nf if clamped_nf is not None else max_frames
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
    return round(prev_out, 3), total_frames


def _enforce_duration_bounds(
    shots: list[dict[str, Any]],
    fps: int,
    grid: float,
    clip_max_dur: dict[str, float],
    min_duration_sec: float | None,
    max_duration_sec: float | None,
    min_shot_sec: float,
    max_shot_sec: float,
    locked_target_idx: int | None = None,
) -> tuple[float, int, int, bool]:
    """在强拍网格步长（grid）上迭代微调各镜时长，使总时长落入 [min_duration_sec, max_duration_sec]，
    严格遵守每个素材的原始 duration_sec、单镜 [min_shot_sec, max_shot_sec] 与 1.0x 原速红线。

    返回 (actual_total_sec, total_frames, steps_applied, pre_drop_touched)。
    """
    if not shots:
        return 0.0, 0, 0, False

    eff_min_shot = max(float(min_shot_sec), grid, 1.0)
    eff_max_shot = max(float(max_shot_sec), eff_min_shot)
    tol = 1e-3
    steps_applied = 0
    pre_drop_touched = False

    def _current_total() -> tuple[float, int]:
        return _quantize_pass(shots, fps, grid, clip_max_dur=clip_max_dur)

    total_sec, total_frames = _current_total()

    # 优先调整 Drop 锁定镜头及其之后的镜头，尽量保持高潮撞 Drop 不偏移；耗尽后再调整前序镜头
    if locked_target_idx is not None and 0 < locked_target_idx < len(shots):
        tiers: list[list[int]] = [
            list(range(locked_target_idx, len(shots))),
            list(range(locked_target_idx - 1, -1, -1)),
        ]
    else:
        tiers = [list(range(len(shots)))]

    max_iters = max(40, len(shots) * 24)
    for _ in range(max_iters):
        need_expand = min_duration_sec is not None and total_sec < float(min_duration_sec) - tol
        need_shrink = max_duration_sec is not None and total_sec > float(max_duration_sec) + tol
        if not need_expand and not need_shrink:
            break

        if need_expand:
            # 若扩大一拍会越过 max_duration_sec，停止避免反向超界
            if max_duration_sec is not None and (total_sec + grid) > float(max_duration_sec) + tol:
                break
            progressed = False
            for tier_indices in tiers:
                # 优先拉长当前较短的镜头，使节奏均匀
                order = sorted(
                    tier_indices,
                    key=lambda idx: (float(shots[idx]["end_sec"]) - float(shots[idx]["start_sec"]), idx),
                )
                for idx in order:
                    s = shots[idx]
                    st = float(s["start_sec"])
                    en = float(s["end_sec"])
                    cur_dur = en - st
                    new_dur = cur_dur + grid
                    if new_dur > eff_max_shot + 1e-6:
                        continue
                    max_clip_d = clip_max_dur.get(str(s.get("filename", ""))) or clip_max_dur.get(str(s.get("clip_id", "")))
                    new_st = st
                    new_en = st + new_dur
                    if max_clip_d and max_clip_d > 0:
                        limit_end = max_clip_d - 0.06 - (1.5 / float(fps))
                        if new_en > limit_end + 1e-6:
                            # 尝试向左回退 start_sec 以利用片段前段余量，预留整帧量化缓冲且严格不超 EOF
                            shifted_st = limit_end - new_dur
                            if shifted_st < -1e-6:
                                continue
                            new_st = max(0.0, shifted_st)
                            new_en = new_st + new_dur
                            if new_en > max_clip_d - 0.05 + 1e-6:
                                continue

                    old_st, old_en = s["start_sec"], s["end_sec"]
                    s["start_sec"] = round(new_st, 3)
                    s["end_sec"] = round(new_en, 3)
                    cand_total, cand_frames = _current_total()
                    if cand_total > total_sec + 1e-3 and (
                        max_duration_sec is None or cand_total <= float(max_duration_sec) + tol
                    ):
                        total_sec, total_frames = cand_total, cand_frames
                        steps_applied += 1
                        if locked_target_idx is not None and idx < locked_target_idx:
                            pre_drop_touched = True
                        progressed = True
                        break
                    else:
                        s["start_sec"], s["end_sec"] = old_st, old_en
                        total_sec, total_frames = _current_total()
                if progressed:
                    break
            if not progressed:
                break

        elif need_shrink:
            # 若缩短一拍会跌破 min_duration_sec，停止避免反向超界
            if min_duration_sec is not None and (total_sec - grid) < float(min_duration_sec) - tol:
                break
            progressed = False
            for tier_indices in tiers:
                # 优先缩短当前较长的镜头，保持节奏均衡
                order = sorted(
                    tier_indices,
                    key=lambda idx: (-(float(shots[idx]["end_sec"]) - float(shots[idx]["start_sec"])), -idx),
                )
                for idx in order:
                    s = shots[idx]
                    st = float(s["start_sec"])
                    en = float(s["end_sec"])
                    cur_dur = en - st
                    new_dur = cur_dur - grid
                    if new_dur < eff_min_shot - 1e-6:
                        continue

                    old_en = s["end_sec"]
                    s["end_sec"] = round(st + new_dur, 3)
                    cand_total, cand_frames = _current_total()
                    if cand_total < total_sec - 1e-3 and (
                        min_duration_sec is None or cand_total >= float(min_duration_sec) - tol
                    ):
                        total_sec, total_frames = cand_total, cand_frames
                        steps_applied += 1
                        if locked_target_idx is not None and idx < locked_target_idx:
                            pre_drop_touched = True
                        progressed = True
                        break
                    else:
                        s["end_sec"] = old_en
                        total_sec, total_frames = _current_total()
                if progressed:
                    break
            if not progressed:
                break

    return total_sec, total_frames, steps_applied, pre_drop_touched


def align_shotlist_to_beats(
    shotlist: dict[str, Any],
    beats: dict[str, Any],
    lock_climax_to_drop: bool = True,
    climax_shot_id: str | None = None,
    media_inventory: dict[str, Any] | None = None,
    min_duration_sec: float | None = None,
    max_duration_sec: float | None = None,
    min_shot_sec: float = 2.0,
    max_shot_sec: float = 12.0,
) -> dict[str, Any]:
    """将分镜单所有镜头的出点/帧数按 target_fps 整帧量化至 strong_beat_interval_sec 网格，
    可选将高潮镜头入点精确锁定撞击音乐主 Drop 第一拍，并可选按 [min_duration_sec, max_duration_sec]
    在强拍网格步长上迭代收敛总时长（严格遵守素材 EOF 与单镜时长上下界）。

    强制保持 speed=1.0 与 digital_nd=False，切点误差严格控制在 <= 1000/(2*fps) ms。
    """
    if (
        min_duration_sec is not None
        and max_duration_sec is not None
        and float(min_duration_sec) > float(max_duration_sec)
    ):
        raise ValueError(f"min_duration_sec ({min_duration_sec}) 不能大于 max_duration_sec ({max_duration_sec})")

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

    bgm_start_sec = float(
        (beats or {}).get("selected_bgm_start_sec")
        if (beats or {}).get("selected_bgm_start_sec") is not None
        else (beats or {}).get("phase_sec", (aligned.get("bgm") or {}).get("bgm_start_sec", 0.0))
        or 0.0
    )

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
        bgm_meta["bgm_start_sec"] = round(bgm_start_sec, 3)
        if beats.get("bpm") is not None:
            bgm_meta["bpm"] = float(beats["bpm"])
        bgm_meta["strong_beat_interval_sec"] = round(grid, 4)

    # 源片可用时长边界表（防止量化或微调前序镜头时超过原片结尾）
    clip_max_dur: dict[str, float] = {}
    if isinstance(media_inventory, dict):
        for c in media_inventory.get("clips", []):
            d_val = float(c.get("duration_sec", 0.0) or 0.0)
            if d_val > 0:
                if c.get("filename"):
                    clip_max_dur[str(c["filename"])] = d_val
                if c.get("rel_path"):
                    clip_max_dur[str(c["rel_path"])] = d_val
                if c.get("id"):
                    clip_max_dur[str(c["id"])] = d_val

    shots = aligned.get("shots", []) or []
    total_sec, total_frames = _quantize_pass(shots, fps, grid, clip_max_dur=clip_max_dur)

    drop_lock_report: dict[str, Any] = {
        "enabled": bool(lock_climax_to_drop),
        "locked": False,
        "reason": "未开启或未检测到有效音乐 Drop",
    }
    locked_target_idx: int | None = None
    locked_target_drop: dict[str, Any] | None = None

    if lock_climax_to_drop and len(shots) >= 3 and isinstance(beats, dict):
        sections = beats.get("sections") or _derive_bgm_sections(
            beats.get("rms_1s_db") or [],
            beats.get("drop_points") or [],
            float(beats.get("phase_sec", 0.0) or 0.0),
            grid,
            float(beats.get("duration_sec", total_sec) or total_sec),
        )
        raw_drops = sections.get("climax_drops") or []
        tl_drops = [
            {
                "tl_sec": round(float(d["quantized_sec"]) - bgm_start_sec, 3),
                "delta_db": float(d.get("delta_db", 0.0)),
            }
            for d in raw_drops
            if 4.0 <= (float(d["quantized_sec"]) - bgm_start_sec) <= max(6.0, total_sec - 4.0)
        ]

        if tl_drops:
            # 1. 选定高潮镜与目标 Drop
            target_idx: int | None = None
            target_drop: dict[str, Any] | None = None

            if climax_shot_id:
                for i, s in enumerate(shots):
                    if s.get("shot_id") == climax_shot_id and i >= 1:
                        target_idx = i
                        break
            if target_idx is None:
                for i, s in enumerate(shots):
                    if s.get("is_climax") and i >= 1:
                        target_idx = i
                        break

            if target_idx is not None:
                cur_in = float(shots[target_idx]["timeline_in_sec"])
                target_drop = min(tl_drops, key=lambda d: abs(d["tl_sec"] - cur_in))
            else:
                # 综合“距 Drop 近（<= 5.6s）+ 高潮语义分”自动匹配最契合的一镜
                best_pair: tuple[float, int, dict[str, Any]] | None = None
                for d in tl_drops:
                    for i in range(1, len(shots) - 1):
                        dist = abs(float(shots[i]["timeline_in_sec"]) - d["tl_sec"])
                        if dist <= max(4.8, grid * 6.5):
                            sc = _score_climax_shot(shots[i], i, len(shots)) + d["delta_db"] * 3.0 - dist * 5.0
                            if best_pair is None or sc > best_pair[0]:
                                best_pair = (sc, i, d)
                if best_pair is not None:
                    _, target_idx, target_drop = best_pair
                else:
                    # 退回：选主 Drop 附近最近的镜头
                    primary_d = max(tl_drops, key=lambda d: d["delta_db"])
                    target_idx = min(range(1, len(shots) - 1), key=lambda i: abs(float(shots[i]["timeline_in_sec"]) - primary_d["tl_sec"]))
                    target_drop = primary_d

            if target_idx is not None and target_drop is not None:
                cur_in = float(shots[target_idx]["timeline_in_sec"])
                delta_sec = target_drop["tl_sec"] - cur_in
                delta_beats = int(round(delta_sec / grid))
                max_shift_beats = min(8, target_idx * 2)
                clamped_beats = max(-max_shift_beats, min(max_shift_beats, delta_beats))

                adjusted: list[dict[str, Any]] = []
                remaining = clamped_beats
                # 从高潮镜紧前方的镜头逆序向前均匀分配每镜最多 +-2 拍微调
                per_shot_used = [0] * target_idx
                for _round in range(2):
                    if remaining == 0:
                        break
                    step = 1 if remaining > 0 else -1
                    for j in range(target_idx - 1, -1, -1):
                        if remaining == 0:
                            break
                        if abs(per_shot_used[j] + step) > 2:
                            continue
                        s = shots[j]
                        cur_dur = float(s["end_sec"]) - float(s["start_sec"])
                        new_dur = cur_dur + step * grid
                        if new_dur < max(2.2, grid * 2.0):
                            continue
                        max_clip_d = clip_max_dur.get(str(s.get("filename", "")))
                        if max_clip_d and float(s["start_sec"]) + new_dur > max_clip_d - 0.1:
                            continue
                        s["end_sec"] = round(float(s["start_sec"]) + new_dur, 3)
                        per_shot_used[j] += step
                        remaining -= step

                for j, used in enumerate(per_shot_used):
                    if used != 0:
                        adjusted.append({"shot_id": shots[j].get("shot_id"), "delta_beats": used, "delta_sec": round(used * grid, 2)})

                total_sec, total_frames = _quantize_pass(shots, fps, grid, clip_max_dur=clip_max_dur)
                new_in = float(shots[target_idx]["timeline_in_sec"])
                err_to_drop_ms = round((new_in - target_drop["tl_sec"]) * 1000.0, 1)
                # 标记命中的高潮镜
                for i, s in enumerate(shots):
                    s["drop_locked"] = (i == target_idx and abs(err_to_drop_ms) <= 120.0)
                locked_target_idx = target_idx if abs(err_to_drop_ms) <= 120.0 else None
                locked_target_drop = target_drop if locked_target_idx is not None else None
                drop_lock_report = {
                    "enabled": True,
                    "locked": abs(err_to_drop_ms) <= 120.0,
                    "climax_shot_id": shots[target_idx].get("shot_id"),
                    "target_drop_sec": target_drop["tl_sec"],
                    "actual_in_sec": round(new_in, 3),
                    "error_ms": err_to_drop_ms,
                    "delta_beats_applied": clamped_beats - remaining,
                    "adjusted_shots": adjusted,
                    "reason": (
                        f"{shots[target_idx].get('shot_id')} 已精确撞入 {target_drop['tl_sec']:.2f}s 音乐 Drop（误差 {err_to_drop_ms:+.1f}ms）"
                        if abs(err_to_drop_ms) <= 120.0
                        else f"受前序镜头源片长度限制，已逼近至 {new_in:.2f}s（目标 Drop {target_drop['tl_sec']:.2f}s）"
                    ),
                }

    # 可选总时长上下界收敛（在强拍网格步长上迭代扩/缩，绝不越过素材 EOF）
    if (min_duration_sec is not None or max_duration_sec is not None) and shots:
        total_sec, total_frames, _steps_applied, pre_drop_touched = _enforce_duration_bounds(
            shots=shots,
            fps=fps,
            grid=grid,
            clip_max_dur=clip_max_dur,
            min_duration_sec=min_duration_sec,
            max_duration_sec=max_duration_sec,
            min_shot_sec=min_shot_sec,
            max_shot_sec=max_shot_sec,
            locked_target_idx=locked_target_idx,
        )
        if pre_drop_touched and locked_target_idx is not None and locked_target_drop is not None:
            new_in = float(shots[locked_target_idx]["timeline_in_sec"])
            err_to_drop_ms = round((new_in - locked_target_drop["tl_sec"]) * 1000.0, 1)
            is_still_locked = abs(err_to_drop_ms) <= 120.0
            for i, s in enumerate(shots):
                s["drop_locked"] = (i == locked_target_idx and is_still_locked)
            drop_lock_report["locked"] = is_still_locked
            drop_lock_report["actual_in_sec"] = round(new_in, 3)
            drop_lock_report["error_ms"] = err_to_drop_ms

    tol = 1e-3
    ok_min = (min_duration_sec is None) or (total_sec >= float(min_duration_sec) - tol)
    ok_max = (max_duration_sec is None) or (total_sec <= float(max_duration_sec) + tol)
    duration_bounds_report: dict[str, Any] = {
        "min_duration_sec": round(float(min_duration_sec), 3) if min_duration_sec is not None else None,
        "max_duration_sec": round(float(max_duration_sec), 3) if max_duration_sec is not None else None,
        "actual_total_sec": total_sec,
        "satisfied": bool(ok_min and ok_max),
    }

    aligned["actual_total_sec"] = total_sec
    aligned["total_frames"] = total_frames
    aligned["drop_lock_report"] = drop_lock_report
    aligned["duration_bounds_report"] = duration_bounds_report
    return aligned
