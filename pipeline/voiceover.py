"""口播骑行日记 / 路线攻略专属引擎：零依赖人声活跃段检测（VAD）、可选 faster-whisper 字幕生成与极简 SRT 压制。"""

from __future__ import annotations

import errno
import math
import re
import subprocess
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy.signal import butter, sosfiltfilt

from pipeline import config as _config
from pipeline.config import (
    system_font_candidates,
    FFMPEG_BIN,
    VENV_DIR,
    assert_not_raw_write,
    emit_progress,
    load_hud_config,
    load_json,
    safe_rel_path,
    save_json,
)
from pipeline.episode_store import get_episode_dir, get_episode_state


def _decode_pcm_16k(video_path: Path, episode_name: str | None = None) -> np.ndarray:
    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "f32le",
        "pipe:1",
    ]
    proc = _config.run_cancellable_subprocess(cmd, episode_name=episode_name, text=False)
    if proc.returncode != 0 or not proc.stdout:
        return np.array([], dtype=np.float32)
    return np.frombuffer(proc.stdout, dtype=np.float32)


def detect_speech_segments(
    video_path: Path,
    frame_sec: float = 0.25,
    min_speech_sec: float = 1.2,
    merge_gap_sec: float = 0.65,
    episode_name: str | None = None,
) -> dict[str, Any]:
    """零依赖语音活跃段检测（VAD）：利用 300–3400Hz 语音带通能量占比与过零率区分人声讲解 vs 低频风噪/静音。"""
    sr = 16000
    samples = _decode_pcm_16k(video_path, episode_name=episode_name)
    if len(samples) < sr:
        return {"has_speech": False, "speech_ratio": 0.0, "segments": [], "duration_sec": 0.0}

    dur = len(samples) / float(sr)
    # 语音主频带（300-3400Hz）vs 低频风噪带（<260Hz）
    sos_voice = butter(4, [300.0, 3400.0], btype="bandpass", fs=sr, output="sos")
    sos_wind = butter(4, 260.0, btype="lowpass", fs=sr, output="sos")
    v_sig = sosfiltfilt(sos_voice, samples.astype(np.float64))
    w_sig = sosfiltfilt(sos_wind, samples.astype(np.float64))

    step = max(1, int(round(sr * frame_sec)))
    n_win = max(1, len(samples) // step)
    v_db_list: list[float] = []
    voice_flags: list[bool] = []

    for i in range(n_win):
        s0 = i * step
        s1 = min(len(samples), s0 + step)
        seg_v = v_sig[s0:s1]
        seg_w = w_sig[s0:s1]
        seg_all = samples[s0:s1]
        e_v = float(np.mean(seg_v * seg_v) + 1e-12)
        e_w = float(np.mean(seg_w * seg_w) + 1e-12)
        e_all = float(np.mean(seg_all * seg_all) + 1e-12)
        v_db = 10.0 * math.log10(e_v)
        v_db_list.append(v_db)
        # 人声判定：语音带能量高于底噪阈值、且语音带占比高于风噪主导区
        voice_ratio = e_v / (e_v + e_w)
        is_loud = v_db > -36.0 and (e_all > 1e-5)
        voice_flags.append(bool(is_loud and voice_ratio >= 0.36))

    # 自适应二遍阈值，过滤恒定环境背景胎噪
    if v_db_list:
        floor_db = float(np.percentile(v_db_list, 25))
        adapt_thresh = max(-36.0, floor_db + 4.5)
        for i, v_db in enumerate(v_db_list):
            if v_db < adapt_thresh:
                voice_flags[i] = False

    # 合并连续与短间隔人声区间
    raw_segs: list[tuple[float, float]] = []
    in_seg = False
    seg_start = 0.0
    for i, flag in enumerate(voice_flags):
        t = i * frame_sec
        if flag and not in_seg:
            in_seg = True
            seg_start = t
        elif not flag and in_seg:
            in_seg = False
            raw_segs.append((seg_start, t))
    if in_seg:
        raw_segs.append((seg_start, dur))

    merged: list[list[float]] = []
    for st, en in raw_segs:
        if merged and st - merged[-1][1] <= merge_gap_sec:
            merged[-1][1] = en
        else:
            merged.append([st, en])

    final_segs = [
        {
            "start_sec": round(max(0.0, st - 0.15), 2),
            "end_sec": round(min(dur, en + 0.2), 2),
            "duration_sec": round(min(dur, en + 0.2) - max(0.0, st - 0.15), 2),
        }
        for st, en in merged
        if (en - st) >= min_speech_sec
    ]
    speech_total = sum(s["duration_sec"] for s in final_segs)
    return {
        "has_speech": len(final_segs) > 0,
        "speech_ratio": round(speech_total / max(0.1, dur), 3),
        "speech_duration_sec": round(speech_total, 2),
        "duration_sec": round(dur, 2),
        "segments": final_segs,
    }


def _try_transcribe_with_venv_whisper(
    video_path: Path,
    language: str = "zh",
    episode_name: str | None = None,
) -> list[dict[str, Any]] | None:
    """若工作区 .venv 已安装 faster-whisper，则通过子进程调用输出带时间戳的字幕条；未安装时返回 None。"""
    venv_py = _config.venv_python_path(VENV_DIR)
    if not venv_py.is_file():
        return None
    script = (
        "import json, sys\n"
        "try:\n"
        "  from faster_whisper import WhisperModel\n"
        "except Exception:\n"
        "  sys.exit(2)\n"
        "model = WhisperModel('base', device='cpu', compute_type='int8')\n"
        "segs, _ = model.transcribe(sys.argv[1], language=sys.argv[2], vad_filter=True)\n"
        "out = [{'start_sec': round(s.start, 2), 'end_sec': round(s.end, 2), 'text': s.text.strip()} for s in segs if s.text.strip()]\n"
        "print(json.dumps(out, ensure_ascii=False))\n"
    )
    proc = _config.run_cancellable_subprocess(
        [str(venv_py), "-c", script, str(video_path), language],
        episode_name=episode_name,
        text=True,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        import json

        data = json.loads(proc.stdout.strip())
        return data if isinstance(data, list) else None
    except Exception:
        return None


def _fmt_srt_ts(sec: float) -> str:
    ms_total = max(0, int(round(sec * 1000)))
    h = ms_total // 3600000
    m = (ms_total % 3600000) // 60000
    s = (ms_total % 60000) // 1000
    ms = ms_total % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt_file(cues: list[dict[str, Any]], out_srt: Path, raw_dirs: list[Path] | None = None) -> Path:
    assert_not_raw_write(out_srt, raw_dirs=raw_dirs)
    out_srt.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for idx, c in enumerate(cues, start=1):
        txt = str(c.get("text", "")).strip()
        if not txt:
            continue
        lines.append(str(idx))
        lines.append(f"{_fmt_srt_ts(float(c['start_sec']))} --> {_fmt_srt_ts(float(c['end_sec']))}")
        lines.append(txt)
        lines.append("")
    out_srt.write_text("\n".join(lines), encoding="utf-8")
    return out_srt


def build_timeline_srt(
    episode_name: str,
    shotlist: dict[str, Any],
    intro_offset_sec: float = 0.0,
) -> Path | None:
    """将各源片的 whisper_cues 按分镜裁剪窗精确映射至渲染成片时间轴，输出 01_analysis/subtitles_timeline.srt。"""
    ep_dir = get_episode_dir(episode_name)
    vo_data = load_json(ep_dir / "01_analysis" / "voiceover_analysis.json", default=None)
    if not isinstance(vo_data, dict):
        return None
    per_clip = vo_data.get("per_clip")
    if not isinstance(per_clip, dict) or not per_clip:
        return None

    by_filename: dict[str, dict[str, Any]] = {}
    for cid_key, entry in per_clip.items():
        if isinstance(entry, dict) and entry.get("filename"):
            by_filename[str(entry["filename"])] = entry

    shots = shotlist.get("shots", []) if isinstance(shotlist, dict) else []
    if not shots:
        return None

    mapped_cues: list[dict[str, Any]] = []
    cursor = 0.0
    intro_off = float(intro_offset_sec or 0.0)

    for shot in shots:
        if not isinstance(shot, dict):
            continue
        cid = str(shot.get("clip_id", "") or "")
        fname = str(shot.get("filename", "") or "")
        start_sec = float(shot.get("start_sec", 0.0) or 0.0)
        end_raw = shot.get("end_sec")
        out_dur_raw = shot.get("out_dur_sec")
        if out_dur_raw is not None:
            shot_dur = max(0.0, float(out_dur_raw))
            end_sec = start_sec + shot_dur
        elif end_raw is not None:
            end_sec = float(end_raw)
            shot_dur = max(0.0, end_sec - start_sec)
        else:
            shot_dur = 0.0
            end_sec = start_sec

        if shot.get("timeline_in_sec") is not None:
            timeline_in = float(shot["timeline_in_sec"])
        else:
            timeline_in = cursor
        cursor = timeline_in + shot_dur

        if shot_dur <= 0.05:
            continue

        clip_vo = per_clip.get(cid) or by_filename.get(fname)
        if not isinstance(clip_vo, dict):
            continue
        cues = clip_vo.get("whisper_cues") or []
        if not isinstance(cues, list) or not cues:
            continue

        for cue in cues:
            if not isinstance(cue, dict):
                continue
            txt = str(cue.get("text", "")).strip()
            if not txt:
                continue
            cue_st = float(cue.get("start_sec", 0.0) or 0.0)
            cue_en = float(cue.get("end_sec", 0.0) or 0.0)
            if cue_en <= start_sec or cue_st >= end_sec:
                continue
            tl_st = intro_off + timeline_in + max(0.0, cue_st - start_sec)
            tl_en = intro_off + timeline_in + min(shot_dur, cue_en - start_sec)
            if tl_en - tl_st >= 0.08:
                mapped_cues.append(
                    {
                        "start_sec": round(tl_st, 3),
                        "end_sec": round(tl_en, 3),
                        "text": txt,
                    }
                )

    if not mapped_cues:
        return None

    mapped_cues.sort(key=lambda c: (float(c["start_sec"]), float(c["end_sec"])))
    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    out_srt = ep_dir / "01_analysis" / "subtitles_timeline.srt"
    return write_srt_file(mapped_cues, out_srt, raw_dirs=raw_dirs)


def analyze_episode_voiceover(
    episode_name: str,
    run_whisper: bool = False,
    progress_cb: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """对期次所有原片执行零依赖人声 VAD 切段，并在 .venv 具备 faster-whisper 时可选生成 SRT 字幕草案。"""
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name)
    raw_dir = Path(state.get("raw_dir") or (ep_dir / "00_raw" / "video"))
    inv = load_json(ep_dir / "01_analysis" / "media_inventory.json", default={}) or {}
    clips = inv.get("clips", [])
    if not clips:
        raise ValueError("尚未生成 media_inventory.json，请先执行 Phase 0 素材体检")

    per_clip: dict[str, Any] = {}
    speech_clips: list[str] = []
    total_speech_sec = 0.0
    whisper_available = False
    all_cues: list[dict[str, Any]] = []

    for idx, c in enumerate(clips):
        if _config.is_cancelled(episode_name):
            raise RuntimeError("任务已被用户中止")
        cid = str(c.get("id") or idx)
        fname = str(c.get("filename", ""))
        src = Path(c.get("abs_path") or (raw_dir / fname))
        emit_progress(progress_cb, 10 + int(80 * idx / max(1, len(clips))), f"人声 VAD 分析 {idx + 1}/{len(clips)}: {fname}")
        if not src.is_file():
            continue
        vad = detect_speech_segments(src, episode_name=episode_name)
        cues = None
        if run_whisper and vad["has_speech"]:
            cues = _try_transcribe_with_venv_whisper(src, episode_name=episode_name)
            if cues is not None:
                whisper_available = True
                for item in cues:
                    all_cues.append({"clip_id": cid, "filename": fname, **item})

        vad["filename"] = fname
        vad["clip_id"] = cid
        vad["whisper_cues"] = cues
        per_clip[cid] = vad
        if vad["has_speech"]:
            speech_clips.append(fname)
            total_speech_sec += float(vad["speech_duration_sec"])

    srt_rel: str | None = None
    if all_cues:
        srt_path = ep_dir / "01_analysis" / "subtitles_draft.srt"
        write_srt_file(all_cues, srt_path, raw_dirs=[raw_dir])
        srt_rel = safe_rel_path(srt_path)

    report = {
        "episode_name": episode_name,
        "clip_count": len(clips),
        "speech_clip_count": len(speech_clips),
        "speech_clips": speech_clips,
        "total_speech_sec": round(total_speech_sec, 2),
        "whisper_used": whisper_available,
        "whisper_hint": (
            "已使用 .venv faster-whisper 生成字幕"
            if whisper_available
            else "已完成零依赖人声 VAD 切段；如需自动语音转文字，可按 requirements-optional.txt 在 .venv 安装 faster-whisper，或直接上传/编辑 01_analysis/subtitles.srt"
        ),
        "srt_rel_path": srt_rel,
        "per_clip": per_clip,
    }
    save_json(ep_dir / "01_analysis" / "voiceover_analysis.json", report)
    emit_progress(progress_cb, 100, f"口播分析完成：检出 {len(speech_clips)} 段含人声素材（累计 {total_speech_sec:.1f}s）")
    return report


def _parse_srt_ts(ts: str) -> float:
    m = re.match(r"^\s*(\d+):(\d+):(\d+)[,.](\d+)\s*$", ts)
    if not m:
        return 0.0
    h, mn, s, ms = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
    return h * 3600.0 + mn * 60.0 + s + ms / 1000.0


def parse_srt_file(srt_path: Path) -> list[dict[str, Any]]:
    """解析标准 UTF-8 .srt 字幕文件为 [{start_sec, end_sec, text}]。"""
    raw = srt_path.read_text(encoding="utf-8-sig", errors="ignore")
    blocks = re.split(r"\r?\n\s*\r?\n", raw.strip())
    cues: list[dict[str, Any]] = []
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        ts_idx = 0 if "-->" in lines[0] else (1 if len(lines) > 1 and "-->" in lines[1] else -1)
        if ts_idx < 0:
            continue
        parts = lines[ts_idx].split("-->")
        if len(parts) != 2:
            continue
        st = _parse_srt_ts(parts[0])
        en = _parse_srt_ts(parts[1])
        txt = "\n".join(lines[ts_idx + 1 :]).strip()
        if txt and en > st:
            cues.append({"start_sec": st, "end_sec": en, "text": txt})
    return cues


def _load_subtitle_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    cfg = load_hud_config().get("fonts", {})
    cands = [
        cfg.get("cjk"),
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        cfg.get("fallback"),
        *system_font_candidates("cjk"),
    ]
    for p in cands:
        if p and Path(p).is_file():
            try:
                return ImageFont.truetype(p, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _render_subtitle_cue_bytes(text: str, width: int, height: int, font: ImageFont.FreeTypeFont | ImageFont.ImageFont) -> bytes:
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()][:2]
    if not lines:
        return layer.tobytes()
    line_gap = max(6, int(height * 0.01))
    bboxes = [draw.textbbox((0, 0), ln, font=font) for ln in lines]
    widths = [b[2] - b[0] for b in bboxes]
    heights = [b[3] - b[1] for b in bboxes]
    box_w = max(widths) + int(width * 0.036)
    box_h = sum(heights) + line_gap * max(0, len(lines) - 1) + int(height * 0.024)
    bx0 = (width - box_w) // 2
    by0 = int(height * 0.885) - box_h
    draw.rounded_rectangle(
        [(bx0, by0), (bx0 + box_w, by0 + box_h)],
        radius=max(8, height // 80),
        fill=(10, 12, 18, 168),
        outline=(255, 255, 255, 36),
        width=1,
    )
    cy = by0 + int(height * 0.012)
    for ln, bb, w_ln, h_ln in zip(lines, bboxes, widths, heights):
        tx = (width - w_ln) // 2 - bb[0]
        ty = cy - bb[1]
        draw.text((tx + 1, ty + 1), ln, font=font, fill=(0, 0, 0, 180))
        draw.text((tx, ty), ln, font=font, fill=(252, 253, 255, 248))
        cy += h_ln + line_gap
    return layer.tobytes()


def render_srt_overlay_video(
    srt_path: Path,
    total_dur: float,
    width: int,
    height: int,
    fps: int,
    out_mov: Path,
    raw_dirs: list[Path] | None = None,
    intro_offset_sec: float = 0.0,
    episode_name: str | None = None,
) -> Path | None:
    """零 libass 依赖：将 .srt 渲染为带 Alpha 通道的极简电影字幕叠层视频（4Hz PIL -> qtrle/png）。"""
    cues = parse_srt_file(srt_path)
    if not cues:
        return None
    shift = float(intro_offset_sec or 0.0)
    if abs(shift) > 1e-6:
        cues = [
            {
                **c,
                "start_sec": max(0.0, float(c["start_sec"]) + shift),
                "end_sec": max(0.0, float(c["end_sec"]) + shift),
            }
            for c in cues
            if float(c["end_sec"]) + shift > 0.0
        ]
        if not cues:
            return None
    assert_not_raw_write(out_mov, raw_dirs=raw_dirs)
    out_mov.parent.mkdir(parents=True, exist_ok=True)

    is_cancel_fn = getattr(_config, "is_cancelled", None)
    reg_fn = getattr(_config, "register_subprocess", None)
    unreg_fn = getattr(_config, "unregister_subprocess", None)
    drain_fn = getattr(_config, "start_pipe_drainer", None)

    sub_fps = 4
    n_steps = max(1, int(math.ceil(max(0.5, total_dur) * sub_fps)))
    font = _load_subtitle_font(max(20, int(round(height * 0.034))))
    blank = bytes(width * height * 4)
    cue_cache: dict[int, bytes] = {}
    for idx, c in enumerate(cues):
        cue_cache[idx] = _render_subtitle_cue_bytes(c["text"], width, height, font)

    def _pipe(codec_args: list[str]) -> tuple[int, str]:
        if episode_name and callable(is_cancel_fn) and is_cancel_fn(episode_name):
            raise RuntimeError("任务已被用户中止")
        cmd = [
            FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "rgba",
            "-s", f"{width}x{height}", "-r", str(sub_fps), "-i", "pipe:0",
            "-vf", f"fps={fps}",
            *codec_args,
            str(out_mov),
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        drain_thread, stderr_chunks = drain_fn(proc.stderr) if callable(drain_fn) else (None, [])
        if episode_name and callable(reg_fn):
            reg_fn(episode_name, proc)
        assert proc.stdin is not None
        try:
            try:
                for step in range(n_steps):
                    if episode_name and callable(is_cancel_fn) and is_cancel_fn(episode_name):
                        try:
                            proc.terminate()
                        except OSError:
                            pass
                        raise RuntimeError("任务已被用户中止")
                    t = step / float(sub_fps)
                    hit_idx = -1
                    for idx, c in enumerate(cues):
                        if c["start_sec"] <= t < c["end_sec"]:
                            hit_idx = idx
                            break
                    try:
                        proc.stdin.write(cue_cache[hit_idx] if hit_idx >= 0 else blank)
                    except OSError as exc:
                        if isinstance(exc, BrokenPipeError) or exc.errno in (errno.EPIPE, errno.EINVAL):
                            break
                        raise
            finally:
                if proc.stdin is not None:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass
                    proc.stdin = None
            proc.wait()
            if drain_thread is not None:
                drain_thread.join(timeout=2.0)
        finally:
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.5)
                except (OSError, subprocess.SubprocessError):
                    try:
                        proc.kill()
                        proc.wait(timeout=1.0)
                    except (OSError, subprocess.SubprocessError):
                        pass
            if episode_name and callable(unreg_fn):
                unreg_fn(episode_name, proc)
        if episode_name and callable(is_cancel_fn) and is_cancel_fn(episode_name):
            out_mov.unlink(missing_ok=True)
            raise RuntimeError("任务已被用户中止")
        return proc.returncode, b"".join(stderr_chunks).decode("utf-8", errors="ignore")

    rc, err = _pipe(["-c:v", "qtrle", "-pix_fmt", "argb"])
    if rc != 0 or not out_mov.is_file():
        rc, err = _pipe(["-c:v", "png", "-pix_fmt", "rgba"])
        if rc != 0 or not out_mov.is_file():
            raise RuntimeError(f"极简电影字幕透明层渲染失败：{err}")
    return out_mov
