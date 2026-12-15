"""核心 HDR 调色、全原速切片拼接、可选片头、调色后叠加透明 HUD、风噪抑制混音与两遍 EBU R128 响度渲染引擎。"""

from __future__ import annotations

import hashlib
import inspect
import json
import math
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageFont

from pipeline import config as _config, segment
from pipeline.config import (
    system_font_candidates,
    BGM_DIR,
    FFMPEG_BIN,
    FFPROBE_BIN,
    WORKSPACE_ROOT,
    assert_not_raw_write,
    detect_environment,
    emit_progress,
    get_video_mode,
    h264_hw_args,
    preferred_h264_hw_encoder,
    load_audio_profiles,
    load_color_presets,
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
    get_export_music,
    get_export_ambient_source,
    load_shotlist,
    reserve_export_path,
    record_export_music,
    record_export_plan,
    record_preview_ready,
    update_episode_state,
)
from pipeline.hud_renderer import _resolve_athlete_profile, render_hud_overlay_video, segment_scorecard
from pipeline.route_intro import render_route_intro_clip, render_summary_outro_clip
from pipeline.telemetry import _parse_iso_epoch, lookup_telemetry_at, parse_telemetry_file
from pipeline.velotrace_film import FILM_BGM_DUCK_DB, prepare_film_segment, resolve_film_intro, resolve_film_options
from pipeline.voiceover import build_timeline_srt, render_srt_overlay_video

FORBIDDEN_FILTERS = ("tmix", "tblend", "minterpolate", "zoompan", "boxblur", "gblur", "avgblur")


def build_hdr_vf(
    preset: dict[str, Any],
    src_w: int,
    src_h: int,
    out_w: int,
    out_h: int,
    fps: int,
) -> str:
    """构造通透高动态 HDR 滤镜链：精确 16:9 裁切 -> 全范围 bt709 规范 -> curves/eq/vibrance/clarity/cas -> fps。

    红线保障：严禁包含任何 tmix / 模糊 / 插帧滤镜。
    """
    filters: list[str] = []

    # 1. 精确 16:9 居中裁切（如 2688x1520 -> 2688x1512）
    if src_w > 0 and src_h > 0:
        if src_w == 2688 and src_h == 1520:
            filters.append("crop=2688:1512:0:4")
        else:
            src_aspect = src_w / float(src_h)
            target_aspect = 16.0 / 9.0
            if abs(src_aspect - target_aspect) > 0.0015:
                if src_aspect < target_aspect:
                    cw = src_w - (src_w % 2)
                    ch = int(round(cw * 9.0 / 16.0))
                    ch -= ch % 2
                    y = max(0, (src_h - ch) // 2)
                    filters.append(f"crop={cw}:{ch}:0:{y}")
                else:
                    ch = src_h - (src_h % 2)
                    cw = int(round(ch * 16.0 / 9.0))
                    cw -= cw % 2
                    x = max(0, (src_w - cw) // 2)
                    filters.append(f"crop={cw}:{ch}:{x}:0")

    # 2. 缩放 + 全范围 yuvj420p -> tv range bt709 + SAR 1:1
    filters.append(
        f"scale={out_w}:{out_h}:flags=lanczos:"
        "in_range=full:out_range=tv:in_color_matrix=bt709:out_color_matrix=bt709"
    )
    filters.append("setsar=1:1")
    filters.append("format=yuv420p")

    # 3. 通透 HDR 曲线、对比饱和、选择性增艳、可选暖金平衡、Clarity 微反差、CAS 自适应锐化
    curves = str(preset.get("curves") or "").strip()
    if curves:
        filters.append(f"curves={curves}")

    eq_c = float(preset.get("eq_contrast", 1.03))
    eq_s = float(preset.get("eq_saturation", 1.04))
    eq_b = float(preset.get("eq_brightness", 0.01))
    filters.append(f"eq=contrast={eq_c:.3f}:saturation={eq_s:.3f}:brightness={eq_b:.3f}")

    vib = float(preset.get("vibrance", 0.18))
    vbal = str(preset.get("vibrance_balance") or "rbal=1.0:gbal=1.02:bbal=1.04").strip()
    if abs(vib) > 1e-4:
        filters.append(f"vibrance=intensity={vib:.3f}:{vbal}")

    cbal = str(preset.get("colorbalance") or "").strip()
    if cbal:
        filters.append(f"colorbalance={cbal}")

    unsharp = str(preset.get("clarity_unsharp") or "").strip()
    if unsharp:
        filters.append(f"unsharp={unsharp}")

    cas = float(preset.get("cas_strength", 0.22))
    if cas > 0:
        filters.append(f"cas=strength={cas:.3f}")

    filters.append(f"fps={int(fps)}")
    vf = ",".join(filters)

    # 红线自检：确保绝不混入禁用滤镜
    lower_vf = vf.lower()
    for bad in FORBIDDEN_FILTERS:
        if re.search(rf"\b{re.escape(bad)}\b", lower_vf):
            raise ValueError(f"红线拦截：滤镜链禁止包含 {bad}：{vf}")

    return vf


def _check_cancelled(episode_name: str | None) -> None:
    if not episode_name:
        return
    is_cancel_fn = getattr(_config, "is_cancelled", None)
    if callable(is_cancel_fn) and is_cancel_fn(episode_name):
        raise RuntimeError("任务已被用户中止")


def _run_ffmpeg(
    cmd: list[str],
    err_prefix: str = "FFmpeg 执行失败",
    episode_name: str | None = None,
) -> str:
    _check_cancelled(episode_name)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    reg_fn = getattr(_config, "register_subprocess", None)
    unreg_fn = getattr(_config, "unregister_subprocess", None)
    if episode_name and callable(reg_fn):
        reg_fn(episode_name, proc)
    try:
        _, stderr_text = proc.communicate()
    finally:
        if episode_name and callable(unreg_fn):
            unreg_fn(episode_name, proc)
    _check_cancelled(episode_name)
    if proc.returncode != 0:
        tail = "\n".join((stderr_text or "").splitlines()[-15:])
        raise RuntimeError(f"{err_prefix}（rc={proc.returncode}）：\n{tail}")
    return stderr_text or ""


def _probe_vcodec(path: Path) -> str:
    cmd = [
        FFPROBE_BIN,
        "-v",
        "quiet",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=codec_name",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    return (proc.stdout or "").strip().lower() if proc.returncode == 0 else ""


def _resolve_custom_hud_path(raw_val: Any, ep_dir: Path) -> Path | None:
    if not raw_val or not isinstance(raw_val, (str, Path)):
        return None
    s = str(raw_val).strip()
    if not s:
        return None
    cand = Path(s)
    if not cand.is_absolute():
        if (ep_dir / cand).is_file():
            cand = ep_dir / cand
        elif (WORKSPACE_ROOT / cand).is_file():
            cand = WORKSPACE_ROOT / cand
    if cand.is_file() and cand.suffix.lower() in (".mov", ".webm"):
        return cand
    return None


def _source_sig(path: str | None) -> str:
    try:
        return hashlib.sha256(Path(str(path)).read_bytes()).hexdigest()[:12]
    except OSError:
        return "unknown"


#: 代码版本参与时间线 / 混音 / HUD 缓存指纹：渲染逻辑一改，旧缓存自动失效。
_RENDERER_SRC_SIG = _source_sig(__file__)
_HUD_SRC_SIG = _source_sig(inspect.getsourcefile(render_hud_overlay_video))


def _cache_key(kind: str, payload: dict[str, Any]) -> str:
    """计算派生产物缓存指纹（kind 区分产物类型，payload 为全部输入）。"""
    raw = json.dumps(
        {"schema": kind, "code": _RENDERER_SRC_SIG, **payload}, sort_keys=True, ensure_ascii=False, default=str
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _path_sig(path: Path | None) -> list[Any] | None:
    if path is None:
        return None
    return [str(Path(path).resolve()), *(_file_stat_sig(Path(path)) or [])]


def _cache_usable(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 1024


def _store_in_cache(src: Path, dest: Path) -> None:
    """把刚生成的派生产物复制进缓存（先写临时文件再改名，避免半成品被复用）。"""
    if src.resolve() == dest.resolve():
        return
    tmp = dest.with_name(f".tmp_{dest.name}")
    shutil.copy2(src, tmp)
    tmp.replace(dest)


def _file_stat_sig(path: Path) -> list[int] | None:
    if not path.is_file():
        return None
    try:
        st = path.stat()
        return [int(st.st_size), int(st.st_mtime_ns)]
    except OSError:
        return None


_XFADE_NAME_MAP: dict[str, str] = {
    "dissolve": "fade",
    "crossfade": "fade",
    "smoothleft": "smoothleft",
    "smoothright": "smoothright",
    "smoothup": "smoothup",
    "smoothdown": "smoothdown",
    "fadeblack": "fadeblack",
    "wipeleft": "wipeleft",
    "wiperight": "wiperight",
}


def _parse_xfade_transition(trans: str | None) -> tuple[str, float] | None:
    """解析克制电影转场字符串（如 dissolve_0.40s / smoothleft_0.28s），返回 (xfade_name, duration_sec)。"""
    raw = str(trans or "").strip().lower()
    if not raw or raw in ("cut", "beat_cut") or raw.startswith("fade_in"):
        return None
    for key, xf_name in _XFADE_NAME_MAP.items():
        if key in raw:
            m = re.search(r"([0-9]+(?:\.[0-9]+)?)", raw)
            dur = float(m.group(1)) if m else 0.30
            return xf_name, round(min(0.8, max(0.12, dur)), 3)
    return None


def _compute_card_fingerprint(
    kind: str,
    episode_name: str,
    width: int,
    height: int,
    fps: int,
    duration_sec: float,
    title: str | None,
    subtitle: str | None,
    bgm_credit: str,
    ep_dir: Path,
    use_vt: bool,
    edge_fade: bool = True,
    use_basemap: bool = True,
    extra_tag: str = "",
) -> str:
    """计算动态 GPS 片头 / 数据卡片的 SHA-256 缓存指纹。"""
    analysis_dir = ep_dir / "01_analysis"
    payload = {
        "schema": "card_cache_v4",
        "kind": kind,
        "episode_name": episode_name,
        "width": int(width),
        "height": int(height),
        "fps": int(fps),
        "duration_sec": round(float(duration_sec), 4),
        "title": str(title or ""),
        "subtitle": str(subtitle or ""),
        "bgm_credit": str(bgm_credit or ""),
        "edge_fade": bool(edge_fade),
        "use_basemap": bool(use_basemap),
        "extra_tag": str(extra_tag or ""),
        "telemetry_summary": _file_stat_sig(analysis_dir / "telemetry_summary.json"),
        "telemetry_points": _file_stat_sig(analysis_dir / "telemetry_points.json"),
        "shotlist_active": _file_stat_sig(analysis_dir / "shotlist_active.json") if kind == "summary_outro" else None,
        "media_inventory": _file_stat_sig(analysis_dir / "media_inventory.json") if kind == "summary_outro" else None,
        "use_vt": bool(use_vt),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _probe_dims_and_audio(path: Path) -> tuple[int, int, bool]:
    cmd = [
        FFPROBE_BIN,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_streams",
        str(path),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    if proc.returncode != 0 or not proc.stdout:
        return 1920, 1080, True
    data = json.loads(proc.stdout)
    streams = data.get("streams", [])
    vs = next((s for s in streams if s.get("codec_type") == "video"), {})
    has_a = any(s.get("codec_type") == "audio" for s in streams)
    return int(vs.get("width") or 1920), int(vs.get("height") or 1080), has_a


_RESOLUTION_PRESETS: dict[str, tuple[int, int]] = {
    "720p": (1280, 720),
    "1080p": (1920, 1080),
    "fhd": (1920, 1080),
    "2k": (2560, 1440),
    "1440p": (2560, 1440),
    "qhd": (2560, 1440),
    "4k": (3840, 2160),
    "2160p": (3840, 2160),
    "uhd": (3840, 2160),
}

_BITRATE_TIERS_FINAL: dict[str, dict[str, str]] = {
    "1080p": {"standard": "16M", "high": "24M", "ultra": "36M"},
    "2k": {"standard": "24M", "high": "35M", "ultra": "50M"},
    "4k": {"standard": "45M", "high": "65M", "ultra": "85M"},
}

_BITRATE_TIERS_PREVIEW: dict[str, str] = {
    "standard": "8M",
    "high": "14M",
    "ultra": "22M",
}


def _parse_resolution(res_str: str | None, fallback: tuple[int, int]) -> tuple[int, int]:
    if not res_str:
        return fallback
    cleaned = str(res_str).strip().lower()
    if cleaned in _RESOLUTION_PRESETS:
        return _RESOLUTION_PRESETS[cleaned]
    m = re.match(r"^\s*(\d+)\s*[xX×]\s*(\d+)\s*$", cleaned)
    if not m:
        return fallback
    w, h = int(m.group(1)), int(m.group(2))
    if w < 160 or h < 90 or w > 7680 or h > 4320:
        raise ValueError(f"分辨率超出允许范围：{res_str!r}")
    return w - (w % 2), h - (h % 2)


def _normalize_bitrate(raw_bitrate: Any, mode: str, out_w: int) -> str:
    default_br = "8M" if mode == "preview" else "30M"
    if raw_bitrate is None:
        return default_br
    text = str(raw_bitrate).strip()
    if not text or text.lower() in ("auto", "default"):
        return default_br
    low = text.lower()
    if low in ("standard", "high", "ultra"):
        if mode == "preview":
            return _BITRATE_TIERS_PREVIEW[low]
        bucket = "4k" if out_w >= 3840 else ("2k" if out_w >= 2560 else "1080p")
        return _BITRATE_TIERS_FINAL[bucket][low]
    # 支持纯数字（视为 Mbps）或 24M / 24000k
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        mbps = float(text)
        if not (1.0 <= mbps <= 200.0):
            raise ValueError(f"自定义码率需在 1–200 Mbps 之间：{raw_bitrate!r}")
        return f"{int(round(mbps))}M" if abs(mbps - round(mbps)) < 1e-6 else f"{mbps:.1f}M"
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([mMkK])", text)
    if not m:
        raise ValueError(f"无法识别的码率规格：{raw_bitrate!r}（支持 standard/high/ultra 或 20M/30）")
    val = float(m.group(1))
    unit = m.group(2).upper()
    mbps = val if unit == "M" else (val / 1000.0)
    if not (0.5 <= mbps <= 200.0):
        raise ValueError(f"码率超出合理范围（0.5M–200M）：{raw_bitrate!r}")
    return f"{m.group(1)}{unit}"


def _bitrate_to_mbps(br: str) -> float:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([mMkK])", str(br or "").strip())
    if not m:
        return 18.0
    v = float(m.group(1))
    return v if m.group(2).upper() == "M" else (v / 1000.0)


def _parse_finite_number(raw: Any, field: str) -> float:
    """严格解析有限数值，拒绝 bool / NaN / Inf。"""
    if isinstance(raw, bool):
        raise ValueError(f"{field} 不能为布尔值：{raw!r}")
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} 必须为有效数值：{raw!r}") from exc
    if not math.isfinite(val):
        raise ValueError(f"{field} 必须为有限数值：{raw!r}")
    return val


def _resolve_render_spec(mode: str, shotlist: dict[str, Any], opts: dict[str, Any]) -> tuple[int, int, int, str, str]:
    """解析渲染输出规格（分辨率、帧率、目标码率与切片中间码率），兼容旧默认行为。"""
    raw_fps = opts.get("fps")
    if raw_fps is not None and str(raw_fps).strip() != "" and str(raw_fps).strip().lower() not in ("auto", "default"):
        fps_num = _parse_finite_number(raw_fps, "fps")
        fps_val = int(round(fps_num))
        if not (15 <= fps_val <= 120):
            raise ValueError(f"帧率需在 15–120 fps 之间：{raw_fps!r}")
        fps = fps_val
    else:
        fps = int(shotlist.get("target_fps", 24) or 24)

    raw_res = opts.get("resolution")
    has_res_override = raw_res is not None and str(raw_res).strip() != "" and str(raw_res).strip().lower() not in ("auto", "default")
    if has_res_override:
        cleaned_res = str(raw_res).strip().lower()
        if cleaned_res not in _RESOLUTION_PRESETS and not re.match(r"^\s*\d+\s*[xX×]\s*\d+\s*$", cleaned_res):
            raise ValueError(f"无法识别的分辨率规格：{raw_res!r}（可选 1080p / 2K / 4K 或 WxH）")
        out_w, out_h = _parse_resolution(cleaned_res, (1920, 1080))
    elif mode == "preview":
        out_w, out_h = _parse_resolution(shotlist.get("target_resolution_preview"), (1280, 720))
    else:
        out_w, out_h = _parse_resolution(shotlist.get("target_resolution_final"), (2560, 1440))

    raw_br = opts.get("bitrate")
    if isinstance(raw_br, bool):
        raise ValueError(f"码率不能为布尔值：{raw_br!r}")
    target_bitrate = _normalize_bitrate(raw_br, mode, out_w)
    base_seg_mbps = 18.0 if mode == "preview" else (65.0 if out_w >= 3840 else 45.0)
    eff_seg_mbps = max(base_seg_mbps, math.ceil(_bitrate_to_mbps(target_bitrate) * 1.35))
    seg_bitrate = f"{int(round(eff_seg_mbps))}M"
    return out_w, out_h, fps, target_bitrate, seg_bitrate


def _build_shot_audio_filter(
    shot: dict[str, Any],
    audio_groups: dict[str, Any],
    dur_sec: float,
    *,
    default_hp: int = 240,
    default_lp: int = 12000,
    default_amb_db: float = -12.0,
    outro_fade_sec: float | None = None,
) -> tuple[str, bool, float]:
    """构建单镜头音轨 FFmpeg 滤镜链，支持单镜静音（mute）与音量微调（volume_db）。"""
    is_muted = bool(shot.get("mute", False))
    raw_vol = shot.get("volume_db")
    if raw_vol is not None and str(raw_vol).strip() != "":
        vol_num = _parse_finite_number(raw_vol, "volume_db")
        vol_db = round(max(-24.0, min(12.0, vol_num)), 2)
    else:
        vol_db = 0.0

    if is_muted:
        af = (
            f"atrim=0:{dur_sec:.6f},asetpts=PTS-STARTPTS,"
            f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"volume=0,"
            f"apad=whole_dur={dur_sec:.6f},atrim=0:{dur_sec:.6f}"
        )
        return af, True, vol_db

    ag_name = str(shot.get("audio_group") or "wind")
    ag = audio_groups.get(ag_name) or audio_groups.get("wind") or {
        "highpass_hz": default_hp,
        "lowpass_hz": default_lp,
        "ambient_gain_db": default_amb_db,
    }
    hp = int(ag.get("highpass_hz", default_hp))
    lp = int(ag.get("lowpass_hz", default_lp))
    amb_db = float(ag.get("ambient_gain_db", default_amb_db))
    vol_stage = f"volume={amb_db:.2f}dB"
    if abs(vol_db) > 1e-4:
        vol_stage += f",volume={vol_db:+.2f}dB"
    af = (
        f"atrim=0:{dur_sec:.6f},asetpts=PTS-STARTPTS,"
        f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
        f"highpass=f={hp},lowpass=f={lp},{vol_stage},"
        f"apad=whole_dur={dur_sec:.6f},atrim=0:{dur_sec:.6f}"
    )
    if outro_fade_sec is not None and outro_fade_sec > 0:
        eff_outro_fade = min(max(0.6, outro_fade_sec), max(0.6, dur_sec * 0.45))
        af += f",afade=t=out:st={max(0.0, dur_sec - eff_outro_fade):.3f}:d={eff_outro_fade:.3f}"
    return af, False, vol_db


def _pick_preset_for_shot(
    shot: dict[str, Any],
    presets_map: dict[str, Any],
    default_daylight: str,
    default_golden: str,
) -> tuple[str, dict[str, Any]]:
    explicit = shot.get("color_preset")
    if explicit and explicit in presets_map:
        return explicit, presets_map[explicit]

    text = f"{shot.get('act', '')} {shot.get('notes', '')} {shot.get('audio_group', '')}"
    if any(k in text for k in ("Act4", "落日", "黄昏", "夕阳", "暮色", "sunset", "golden")):
        if default_golden in presets_map:
            return default_golden, presets_map[default_golden]

    if default_daylight in presets_map:
        return default_daylight, presets_map[default_daylight]

    first_key = next(iter(presets_map.keys()))
    return first_key, presets_map[first_key]


def _render_title_card_png(
    title: str,
    subtitle: str,
    width: int,
    height: int,
    out_png: Path,
    raw_dirs: list[Path] | None = None,
) -> Path:
    assert_not_raw_write(out_png, raw_dirs=raw_dirs)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    hud_cfg = load_hud_config()
    fonts_cfg = hud_cfg.get("fonts", {})

    def _font(sz: int, is_cjk: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        cands = (
            [fonts_cfg.get("cjk"), "/System/Library/Fonts/STHeiti Medium.ttc", fonts_cfg.get("fallback"), *system_font_candidates("cjk")]
            if is_cjk
            else [fonts_cfg.get("primary"), fonts_cfg.get("fallback"), fonts_cfg.get("cjk"), *system_font_candidates("primary")]
        )
        for p in cands:
            if p and Path(p).is_file():
                try:
                    return ImageFont.truetype(p, size=sz)
                except OSError:
                    continue
        return ImageFont.load_default()

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    f_title = _font(max(26, int(round(height * 0.056))))
    f_sub = _font(max(14, int(round(height * 0.022))))

    tb = draw.textbbox((0, 0), title, font=f_title)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    tx = (width - tw) // 2
    ty = int(round(height * 0.40)) - th // 2

    # 极简半透明暗晕，无僵硬边框
    draw.text((tx + 2, ty + 2), title, font=f_title, fill=(0, 0, 0, 145))
    draw.text((tx, ty), title, font=f_title, fill=(255, 255, 255, 245))

    # 极细橙色分割线
    line_w = min(width // 4, max(80, tw // 3))
    ly = ty + th + int(round(height * 0.022))
    draw.rectangle(
        [((width - line_w) // 2, ly), ((width + line_w) // 2, ly + max(2, height // 360))],
        fill=(249, 115, 22, 235),
    )

    if subtitle.strip():
        sb = draw.textbbox((0, 0), subtitle.strip(), font=f_sub)
        sw = sb[2] - sb[0]
        sx = (width - sw) // 2
        sy = ly + int(round(height * 0.024))
        draw.text((sx + 1, sy + 1), subtitle.strip(), font=f_sub, fill=(0, 0, 0, 135))
        draw.text((sx, sy), subtitle.strip(), font=f_sub, fill=(226, 232, 240, 225))

    img.save(out_png, format="PNG")
    return out_png


def _build_bgm_duck_volume_expr(
    shots: list[dict[str, Any]],
    audio_groups: dict[str, Any],
    base_db: float,
    extra_windows: list[tuple[float, float, float]] | None = None,
) -> str:
    """构造分段平滑包络的 FFmpeg volume 表达式（dB -> 线性增益），在 bgm_duck_db < 0 的镜头段压低 BGM。

    ``extra_windows`` 为镜头以外需要压低配乐的时间段 ``(起, 止, duck_db)``，如保留原声的 VeloTrace 实况段。
    """
    base_lin = 10.0 ** (base_db / 20.0)
    duck_windows: list[tuple[float, float, float]] = []
    for t0, t1, duck_db in extra_windows or []:
        if duck_db < -0.1 and t1 > t0:
            duck_windows.append((float(t0), float(t1), 10.0 ** (float(duck_db) / 20.0)))
    for s in shots:
        if s.get("mute"):
            continue
        ag_name = str(s.get("audio_group") or "wind")
        ag = audio_groups.get(ag_name) or {}
        duck_db = float(ag.get("bgm_duck_db", 0.0) or 0.0)
        if duck_db < -0.1:
            t_in = float(s.get("timeline_in_sec", 0.0))
            t_out = float(s.get("timeline_out_sec", t_in + float(s.get("out_dur_sec", 0.0))))
            duck_lin = 10.0 ** (duck_db / 20.0)
            duck_windows.append((t_in, t_out, duck_lin))

    if not duck_windows:
        return f"{base_lin:.6f}"

    # 每个 duck 区间在入点 0.25s 平滑压低、出点 0.35s 平滑恢复
    factors: list[str] = []
    for t0, t1, d_lin in duck_windows:
        ramp_in = min(0.25, max(0.05, (t1 - t0) * 0.15))
        ramp_out = min(0.35, max(0.05, (t1 - t0) * 0.2))
        t_hold_start = t0 + ramp_in
        t_hold_end = max(t_hold_start, t1 - ramp_out)
        delta = 1.0 - d_lin
        expr = (
            f"if(lt(t,{t0:.3f}),1,"
            f"if(lt(t,{t_hold_start:.3f}),1-{delta:.5f}*(t-{t0:.3f})/{ramp_in:.3f},"
            f"if(lt(t,{t_hold_end:.3f}),{d_lin:.5f},"
            f"if(lt(t,{t1:.3f}),{d_lin:.5f}+{delta:.5f}*(t-{t_hold_end:.3f})/{ramp_out:.3f},1))))"
        )
        factors.append(f"({expr})")

    return f"{base_lin:.6f}*{'*'.join(factors)}"


def _measure_bgm_slice_lufs(
    bgm_file: Path,
    start_sec: float,
    duration_sec: float,
    target_lufs: float = -14.0,
    episode_name: str | None = None,
) -> tuple[float | None, float]:
    """测算 BGM 截取片段的 EBU R128 综合响度，并返回使 BGM 预对齐至 target_lufs 的前置增益（dB）。"""
    _check_cancelled(episode_name)
    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-i",
        str(bgm_file),
        "-af",
        (
            f"atrim=start={max(0.0, start_sec):.3f}:duration={max(1.0, duration_sec):.4f},"
            f"asetpts=PTS-STARTPTS,"
            f"loudnorm=I={target_lufs:.1f}:TP=-1.0:LRA=7.0:print_format=json"
        ),
        "-f",
        "null",
        "-",
    ]
    try:
        stderr_out = _run_ffmpeg(cmd, "BGM 响度预测量失败", episode_name=episode_name)
        m = re.search(r"\{\s*\"input_i\"[\s\S]*?\}", stderr_out)
        if not m:
            return None, 0.0
        data = json.loads(m.group(0))
        measured_i = float(data.get("input_i"))
        if not math.isfinite(measured_i) or measured_i < -60.0 or measured_i > 0.0:
            return None, 0.0
        # 将高响度流行/EDM（如 -6 LUFS）与低响度氛围曲（如 -18 LUFS）预平衡到统一参考响度，
        # 避免高响度曲目淹没骑行破风环境音或导致总混音被 Pass 2 过度压低
        pre_gain = max(-14.0, min(8.0, target_lufs - measured_i))
        return round(measured_i, 2), round(pre_gain, 2)
    except Exception:
        return None, 0.0


def _two_pass_loudnorm(
    mix_raw_wav: Path,
    out_m4a: Path,
    target_lufs: float,
    target_tp: float,
    target_lra: float,
    raw_dirs: list[Path] | None = None,
    episode_name: str | None = None,
) -> dict[str, Any]:
    assert_not_raw_write(out_m4a, raw_dirs=raw_dirs)
    _check_cancelled(episode_name)
    pass1_cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-i",
        str(mix_raw_wav),
        "-af",
        f"loudnorm=I={target_lufs:.1f}:TP={target_tp:.1f}:LRA={target_lra:.1f}:print_format=json",
        "-f",
        "null",
        "-",
    ]
    stderr_p1 = _run_ffmpeg(pass1_cmd, "EBU R128 Pass 1 响度测量失败", episode_name=episode_name)
    m = re.search(r"\{\s*\"input_i\"[\s\S]*?\}", stderr_p1)
    if not m:
        raise RuntimeError("未能解析 loudnorm Pass 1 JSON 测量结果")
    measured = json.loads(m.group(0))

    def _try_finite(val: Any) -> float | None:
        try:
            f = float(val)
        except (TypeError, ValueError):
            return None
        return f if math.isfinite(f) else None

    in_i = _try_finite(measured.get("input_i"))
    in_tp = _try_finite(measured.get("input_tp"))
    in_lra = _try_finite(measured.get("input_lra"))
    in_thresh = _try_finite(measured.get("input_thresh"))
    t_off = _try_finite(measured.get("target_offset"))

    # 仅对真正全静音或极低电平（input_i 非有限数或 < -70 LUFS）走静音直通；
    # 过载超响（如 input_i > 0 或 input_tp > 0）绝不旁路，改走单遍动态 loudnorm 限幅归一。
    is_silent_or_below_gate = in_i is None or in_i < -70.0
    if is_silent_or_below_gate:
        measured["loudnorm_bypassed"] = "silent_or_below_gate"
        direct_cmd = [
            FFMPEG_BIN,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(mix_raw_wav),
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "aac",
            "-b:a",
            "320k",
            str(out_m4a),
        ]
        _run_ffmpeg(direct_cmd, "静音/极低电平音轨封装失败", episode_name=episode_name)
        return measured

    can_linear_pass2 = (
        (-99.0 <= in_i <= 0.0)
        and (in_tp is not None and -99.0 <= in_tp <= 0.0)
        and (in_lra is not None and 0.0 <= in_lra <= 50.0)
        and (in_thresh is not None and -99.0 <= in_thresh <= 0.0)
        and (t_off is not None and -99.0 <= t_off <= 99.0)
    )
    if can_linear_pass2:
        measured["loudnorm_mode"] = "linear_2pass"
        pass2_af = (
            f"loudnorm=I={target_lufs:.1f}:TP={target_tp:.1f}:LRA={target_lra:.1f}:"
            f"measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:"
            f"measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}:"
            f"offset={measured['target_offset']}:linear=true:print_format=summary"
        )
    else:
        measured["loudnorm_mode"] = "dynamic_fallback"
        pass2_af = f"loudnorm=I={target_lufs:.1f}:TP={target_tp:.1f}:LRA={target_lra:.1f}:print_format=summary"
    pass2_cmd = [
        FFMPEG_BIN,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(mix_raw_wav),
        "-af",
        pass2_af,
        "-ar",
        "48000",
        "-ac",
        "2",
        "-c:a",
        "aac",
        "-b:a",
        "320k",
        str(out_m4a),
    ]
    _run_ffmpeg(pass2_cmd, "EBU R128 Pass 2 线性响度归一失败", episode_name=episode_name)
    return measured


def _build_timeline_hud_samples(
    shots: list[dict[str, Any]],
    total_dur: float,
    points: list[dict[str, Any]],
    clip_lookup: dict[str, dict[str, Any]],
    offset_sec: float,
    hud_fps: int = 4,
) -> list[dict[str, Any]]:
    tel_start_epoch = points[0].get("epoch_sec") if points else None
    tel_dur = max(1.0, float(points[-1]["t_rel_sec"])) if points else 1.0
    n_steps = max(1, int(math.ceil(total_dur * hud_fps)) + 2)
    samples_out: list[dict[str, Any]] = []

    for step in range(n_steps):
        t_tl = step / float(hud_fps)
        # 查找当前时间线所属镜头（叠化重叠段优先取后一个新入画镜头）
        active_shot: dict[str, Any] | None = None
        for s in shots:
            tin = float(s.get("timeline_in_sec", 0.0))
            tout = float(s.get("timeline_out_sec", tin + float(s.get("out_dur_sec", 0.0))))
            if tin <= t_tl < tout:
                active_shot = s
        if active_shot is None:
            # 轨迹开场动画或片尾账单卡期间自动隐藏 HUD
            samples_out.append({"t_timeline_sec": round(t_tl, 3), "hud_enabled": False})
            continue

        if active_shot.get("hud_enabled", True) is False:
            samples_out.append({"t_timeline_sec": round(t_tl, 3), "hud_enabled": False})
            continue

        tin = float(active_shot.get("timeline_in_sec", 0.0))
        local_t = max(0.0, t_tl - tin)
        video_t = float(active_shot.get("start_sec", 0.0)) + local_t

        cinfo = (
            clip_lookup.get(str(active_shot.get("filename", "")))
            or clip_lookup.get(str(active_shot.get("clip_id", "")))
            or {}
        )
        c_epoch = _parse_iso_epoch(cinfo.get("creation_time"))
        if c_epoch is not None and tel_start_epoch is not None:
            tel_t = (c_epoch - float(tel_start_epoch)) + video_t + float(offset_sec)
        else:
            tel_t = video_t + float(offset_sec)

        sample = lookup_telemetry_at(points, tel_t)
        pr = max(0.0, min(1.0, tel_t / tel_dur))
        samples_out.append(
            {
                "t_timeline_sec": round(t_tl, 3),
                "hud_enabled": True,
                "sample": sample,
                "progress_ratio": pr,
            }
        )

    return samples_out


def _compute_segment_fingerprint(
    src_path: Path,
    start_sec: float,
    n_frames: int,
    fps: int,
    out_w: int,
    out_h: int,
    vf: str,
    af: str,
    has_audio: bool,
    vcodec: str,
    seg_bitrate: str,
    use_vt: bool,
    mute: bool = False,
    volume_db: float = 0.0,
) -> str:
    """计算单镜头切片参数指纹（任一源文件、裁切时间、调色滤镜或音轨参数变化即自动失效）。"""
    st = src_path.stat()
    payload = {
        "schema": "seg_cache_v2",
        "src": str(src_path.resolve()),
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "start_sec": round(start_sec, 4),
        "n_frames": int(n_frames),
        "fps": int(fps),
        "out_w": int(out_w),
        "out_h": int(out_h),
        "vf": vf,
        "af": af if has_audio else "__null_audio__",
        "mute": bool(mute),
        "volume_db": round(float(volume_db or 0.0), 2),
        "vcodec": vcodec,
        "seg_bitrate": seg_bitrate,
        "use_vt": bool(use_vt),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _render_scorecard(episode_name: str, selection: dict, profile: dict, width: int, height: int,
                      fps: int, duration: float, target: Path, raw_dirs: list, enc_args: list) -> float:
    png = target.with_suffix(".png")
    assert_not_raw_write(png, raw_dirs=raw_dirs)
    segment_scorecard(selection, profile, width, height).save(png)
    frames = round(duration * fps)
    _run_ffmpeg([
        FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
        "-loop", "1", "-framerate", str(fps), "-i", str(png),
        "-f", "lavfi", "-t", f"{frames / fps:.6f}", "-i", "anullsrc=r=48000:cl=stereo",
        "-frames:v", str(frames), "-vf", "scale=out_color_matrix=bt709,format=yuv420p,setsar=1",
        "-video_track_timescale", str(fps * 1000), *enc_args, "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2", str(target),
    ], "成绩卡渲染失败", episode_name=episode_name)
    return frames / fps


def render_episode(
    episode_name: str,
    mode: str = "preview",
    shotlist: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
    progress_cb: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """渲染递增版本的 720p 预览版（preview-vN.mp4）或高码率终版（final-vN.mp4），默认启用增量分段缓存。"""
    t0_render = time.time()
    if mode not in ("preview", "final"):
        raise ValueError(f"mode 仅支持 'preview' 或 'final'，收到：{mode!r}")

    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")

    opts = dict(options or {})
    state = get_episode_state(episode_name)
    raw_dir_path = Path(state.get("raw_dir") or (ep_dir / "00_raw" / "video"))
    raw_dirs = [raw_dir_path]

    climb = state.get("workflow") == "climb"
    selection = None
    if climb:
        selection = segment.validate_selection(episode_name)
        gates = state["gates"]
        if gates["gate_1_shotlist"]["status"] != "approved":
            raise ValueError("请先批准闸门 1 的赛段与分镜")
        preview = gates["gate_2_preview"]
        if mode == "final" and (preview["status"] != "approved" or not preview.get("version")
                               or preview["version"] != selection.get("preview_version")):
            raise ValueError("请先批准闸门 2 的本次赛段预览")
        if shotlist is not None and shotlist != load_shotlist(episode_name)[0]:
            raise ValueError("爬坡挑战仅能使用已审批的赛段分镜")
        # 复用主渲染链，选段以外的传参不能换掉已批音轨、覆盖核验偏移或关闭 HUD。
        opts = {k: v for k, v in opts.items() if k in ("encoder", "resolution", "bitrate", "color_preset", "use_cache")}
        opts.update(use_hud=True, hud_style="climb", enable_route_intro=False, enable_summary_outro=True,
                    summary_position="outro", summary_outro_sec=3.5, outro_transition="cut",
                    disable_bgm=not selection.get("bgm_filename"), bgm_base_db=-18.0, bgm_start_sec=0,
                    burn_subtitles=False, title_card={"enabled": False})

    if shotlist is None:
        shotlist, _ = load_shotlist(episode_name)
    if not isinstance(shotlist, dict) or not shotlist.get("shots"):
        raise ValueError("未找到有效分镜单（shots 为空），请先完成 Phase 1 分镜单编排")

    beats = load_json(ep_dir / "01_analysis" / "beats.json", default={}) or {}
    shots: list[dict[str, Any]] = shotlist["shots"]
    out_w, out_h, fps, target_bitrate, seg_bitrate = _resolve_render_spec(mode, shotlist, opts)

    # 版本递增输出路径（严禁覆盖历史成片）
    export_dir = ep_dir / "03_export"
    export_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = reserve_export_path(ep_dir, mode, raw_dirs=raw_dirs)
    stem_tag = out_mp4.stem.replace("-", "_")
    seg_dir = ep_dir / "02_work" / f"segments_{stem_tag}"
    assert_not_raw_write(seg_dir, raw_dirs=raw_dirs)
    seg_dir.mkdir(parents=True, exist_ok=True)

    # 加载预设与视频模式参数
    video_mode = str(opts.get("video_mode") or state.get("video_mode") or shotlist.get("video_mode") or "safa_cinema")
    mode_meta = get_video_mode(video_mode)
    hud_style = str(opts.get("hud_style") or state.get("hud_style") or mode_meta.get("hud_style") or "safa_minimal")
    hud_scale = (
        float(opts["hud_scale"])
        if opts.get("hud_scale") is not None
        else (float(state["hud_scale"]) if state.get("hud_scale") is not None else None)
    )
    hud_opacity = (
        float(opts["hud_opacity"])
        if opts.get("hud_opacity") is not None
        else (float(state["hud_opacity"]) if state.get("hud_opacity") is not None else None)
    )
    enable_route_intro = (
        bool(opts["enable_route_intro"])
        if opts.get("enable_route_intro") is not None
        else (
            bool(state["enable_route_intro"])
            if state.get("enable_route_intro") is not None
            else bool(mode_meta.get("enable_route_intro", False))
        )
    )
    # 开场来源：内置 2D 轨迹开场，或导入的 VeloTrace 骑行实况。实况位置为开场时替代 2D 开场（选了即启用开场）；
    # 为片尾时开场按原逻辑走（视频模式 / 渲染参数决定是否有 2D 轨迹开场），实况接在正片之后。
    film_path = None if climb else resolve_film_intro(state, opts.get("intro_source") or state.get("intro_source"))
    film_position, film_keep_audio = resolve_film_options(state, opts) if film_path is not None else ("intro", False)
    film_intro = film_path if film_position == "intro" else None
    film_outro = film_path if film_position == "outro" else None
    film_seg_dur = 0.0
    # 保留实况原声时，实况段在配乐里的闪避窗口（起, 止, dB），与镜头按音频分组闪避同一套包络
    film_duck_windows: list[tuple[float, float, float]] = []
    if film_intro is not None:
        enable_route_intro = True
    enable_summary_outro = (
        bool(opts["enable_summary_outro"])
        if opts.get("enable_summary_outro") is not None
        else bool(mode_meta.get("enable_summary_outro", False))
    )
    disable_bgm = (
        bool(opts["disable_bgm"])
        if opts.get("disable_bgm") is not None
        else bool(state.get("disable_bgm", False))
    )
    burn_subtitles = (
        bool(opts["burn_subtitles"])
        if opts.get("burn_subtitles") is not None
        else (
            bool(state["burn_subtitles"])
            if state.get("burn_subtitles") is not None
            else (video_mode == "voiceover_guide")
        )
    )

    color_data = load_color_presets()
    presets_map = color_data.get("presets", {})
    default_daylight = str(
        opts.get("color_preset")
        or mode_meta.get("default_color_preset")
        or color_data.get("default_preset")
        or "safa_hdr_daylight"
    )
    default_golden = str(opts.get("golden_preset") or "safa_hdr_golden_hour")
    audio_cfg = load_audio_profiles()
    audio_master = audio_cfg.get("master", {})
    audio_groups = audio_cfg.get("groups", {})

    # 确定 HUD 开关、可选外部透明 HUD 叠层与内置 HUD 硬红线同步核验
    _check_cancelled(episode_name)
    use_hud = bool(opts.get("use_hud") if opts.get("use_hud") is not None else shotlist.get("use_hud", state.get("use_hud", False)))
    custom_hud_path = None if climb else _resolve_custom_hud_path(opts.get("custom_hud_mov") or state.get("custom_hud_mov"), ep_dir)
    custom_hud_used = bool(use_hud and custom_hud_path is not None)
    hud_offset_sec: float | None = None
    telemetry_points: list[dict[str, Any]] = []
    if use_hud and not custom_hud_used:
        sync_info = load_json(ep_dir / "01_analysis" / "hud_sync_verified.json", default=None)
        if not isinstance(sync_info, dict) or not sync_info.get("verified") or len(sync_info.get("events", [])) < 2:
            raise ValueError(
                "红线拦截：启用 HUD 叠层前必须先通过 >=2 个视觉物理事件点完成时间同步核验（hud_sync_verified.json）"
            )
        hud_offset_sec = float(
            opts["verified_offset_sec"]
            if opts.get("verified_offset_sec") is not None
            else sync_info["offset_sec"]
        )
        pts_cache = load_json(ep_dir / "01_analysis" / "telemetry_points.json", default=None)
        if isinstance(pts_cache, dict) and pts_cache.get("points"):
            telemetry_points = pts_cache["points"]
        elif state.get("telemetry_file") and Path(state["telemetry_file"]).is_file():
            telemetry_points = parse_telemetry_file(state["telemetry_file"])["points"]
        else:
            raise FileNotFoundError("启用 HUD 但未找到遥测轨迹点文件")

    profile = segment.hud_profile(telemetry_points, selection) if climb else None

    # 编码器探测：指定的 encoder 可用则用之，否则按平台优先级选硬件编码器，都不可用回退 libx264
    env = detect_environment()
    hw_encoders = env.get("ffmpeg", {}).get("hw_encoders", [])
    requested_enc = str(opts.get("encoder") or "").strip()
    hw_enc = requested_enc if requested_enc in hw_encoders else preferred_h264_hw_encoder(hw_encoders)
    if climb and requested_enc == "libx264":
        hw_enc = None
    use_vt = hw_enc is not None
    vcodec = hw_enc if use_vt else "libx264"

    # 素材查找表
    media_inv = load_json(ep_dir / "01_analysis" / "media_inventory.json", default=None)
    clip_lookup: dict[str, dict[str, Any]] = {}
    if isinstance(media_inv, dict):
        for c in media_inv.get("clips", []):
            clip_lookup[str(c.get("filename", ""))] = c
            if c.get("rel_path"):
                clip_lookup[str(c.get("rel_path"))] = c
            clip_lookup[str(c.get("id", ""))] = c

    # Step 1: 逐镜头精确 1.0x 原速切片 + HDR 调色 + 环境音风噪低切/增益（支持增量指纹缓存）
    use_cache = bool(opts.get("use_cache", True))
    cache_dir = ep_dir / "02_work" / "segment_cache"
    if use_cache:
        assert_not_raw_write(cache_dir, raw_dirs=raw_dirs)
        cache_dir.mkdir(parents=True, exist_ok=True)
    cache_hits = 0
    cache_misses = 0
    card_cache_hits = 0
    card_cache_misses = 0

    seg_files: list[Path] = []
    seg_durs: list[float] = []
    seg_transitions: list[str] = []
    timeline_cursor = 0.0
    normalized_shots: list[dict[str, Any]] = []
    route_intro_included = False
    summary_outro_included = False

    summary_position = str(opts.get("summary_position") or state.get("summary_position") or "outro").strip().lower()
    if summary_position == "none":
        summary_at_intro = False
        summary_at_outro = False
    else:
        summary_at_intro = bool(opts.get("enable_intro_summary")) or (enable_summary_outro and summary_position == "after_intro")
        summary_at_outro = bool(enable_summary_outro and not summary_at_intro)

    intro_transition = str(opts.get("intro_transition") or "dissolve_0.50s") if (enable_route_intro or summary_at_intro) else "cut"
    intro_xfade = _parse_xfade_transition(intro_transition) if (enable_route_intro or summary_at_intro) else None
    intro_summary_transition = str(opts.get("intro_summary_transition") or "dissolve_0.45s") if (enable_route_intro and summary_at_intro) else "cut"
    intro_summary_xfade = _parse_xfade_transition(intro_summary_transition) if (enable_route_intro and summary_at_intro) else None
    outro_transition = str(opts.get("outro_transition") or "dissolve_0.50s") if summary_at_outro else "cut"
    outro_xfade = _parse_xfade_transition(outro_transition) if summary_at_outro else None
    use_basemap = bool(opts.get("use_basemap", True))
    outro_fade_sec = float(
        opts["outro_fade_sec"]
        if opts.get("outro_fade_sec") is not None
        else (state.get("outro_fade_sec") if state.get("outro_fade_sec") is not None else 2.0)
    )
    intro_dur_actual = 0.0
    # 片尾实况与片尾账单卡共存时的顺序：正片 -> 实况 -> 账单卡。账单卡带配乐署名，适合作为最后一帧收尾；
    # 实况属于内容，放在账单卡之前。正片最后一镜接实况用 outro_transition（默认 0.5 秒叠化，不再整段渐黑），
    # 实况结尾：后面有账单卡且是叠化就不淡出，否则淡出到黑。
    tail_after_shots = bool(summary_at_outro or film_outro is not None)
    film_enc_args = (
        h264_hw_args(vcodec, seg_bitrate)
        if use_vt
        else ["-c:v", "libx264", "-preset", "fast", "-crf", "16"]
    )

    def _run_film_cmd(cmd: list[str]) -> None:
        _run_ffmpeg(cmd, "VeloTrace 实况规格化失败", episode_name=episode_name)

    if film_intro is not None:
        _check_cancelled(episode_name)
        film_fade_out = (intro_summary_xfade is None) if summary_at_intro else (intro_xfade is None)
        emit_progress(progress_cb, 4, "规格化 VeloTrace 实况开场...")
        intro_mp4, intro_dur_actual, film_hit, film_has_audio = prepare_film_segment(
            film_intro,
            cache_dir=cache_dir if use_cache else None,
            fallback_path=seg_dir / "velotrace_film_intro.mp4",
            out_w=out_w,
            out_h=out_h,
            fps=fps,
            fade_in=False,
            fade_out=film_fade_out,
            keep_audio=film_keep_audio,
            enc_args=film_enc_args,
            raw_dirs=raw_dirs,
            run=_run_film_cmd,
        )
        if film_hit:
            card_cache_hits += 1
            emit_progress(progress_cb, 4, "⚡ 复用缓存的 VeloTrace 实况开场...")
        else:
            card_cache_misses += 1
        film_seg_dur = intro_dur_actual
        if film_has_audio:
            film_duck_windows.append((0.0, intro_dur_actual, FILM_BGM_DUCK_DB))
        seg_files.append(intro_mp4)
        seg_durs.append(intro_dur_actual)
        seg_transitions.append("cut")
        timeline_cursor += intro_dur_actual
        route_intro_included = True
    elif enable_route_intro:
        _check_cancelled(episode_name)
        intro_dur_req = float(
            opts["route_intro_sec"]
            if opts.get("route_intro_sec") is not None
            else (state.get("route_intro_sec") if state.get("route_intro_sec") is not None else 4.5)
        )
        intro_title = opts.get("route_intro_title")
        intro_sub = opts.get("route_intro_subtitle")
        intro_fade_out = (intro_summary_xfade is None) if summary_at_intro else (intro_xfade is None)
        intro_show_metrics = bool(opts.get("route_intro_show_metrics", not summary_at_intro))
        intro_hash = _compute_card_fingerprint(
            kind="route_intro",
            episode_name=episode_name,
            width=out_w,
            height=out_h,
            fps=fps,
            duration_sec=intro_dur_req,
            title=intro_title,
            subtitle=intro_sub,
            bgm_credit="",
            ep_dir=ep_dir,
            use_vt=use_vt,
            edge_fade=intro_fade_out,
            use_basemap=use_basemap,
            extra_tag=f"metrics={int(intro_show_metrics)}|tiles=full_v2",
        )
        cached_intro = cache_dir / f"intro_{intro_hash}.mp4"
        if use_cache and cached_intro.is_file() and cached_intro.stat().st_size > 1024:
            card_cache_hits += 1
            intro_mp4 = cached_intro
            intro_dur_actual = round(max(fps, int(round(intro_dur_req * fps))) / float(fps), 3)
            emit_progress(progress_cb, 4, "⚡ 复用缓存的动态底图 GPS 轨迹开场动画...")
        else:
            card_cache_misses += 1
            emit_progress(progress_cb, 4, f"渲染 {intro_dur_req:.1f} 秒动态底图 GPS 轨迹开场动画...")
            target_intro = cached_intro if use_cache else (seg_dir / "route_intro.mp4")
            tmp_intro = target_intro.with_name(f".tmp_{target_intro.name}")
            assert_not_raw_write(tmp_intro, raw_dirs=raw_dirs)
            intro_res = render_route_intro_clip(
                episode_name=episode_name,
                width=out_w,
                height=out_h,
                fps=fps,
                out_mp4=tmp_intro,
                duration_sec=intro_dur_req,
                title=intro_title,
                subtitle=intro_sub,
                fade_out=intro_fade_out,
                use_basemap=use_basemap,
                show_metrics=intro_show_metrics,
            )
            tmp_intro.replace(target_intro)
            tmp_intro_png = tmp_intro.with_suffix(".png")
            if tmp_intro_png.is_file():
                tmp_intro_png.replace(target_intro.with_suffix(".png"))
            intro_mp4 = target_intro
            intro_dur_actual = float(intro_res["duration_sec"])
        seg_files.append(intro_mp4)
        seg_durs.append(intro_dur_actual)
        seg_transitions.append("cut")
        timeline_cursor += intro_dur_actual
        route_intro_included = True

    if summary_at_intro:
        _check_cancelled(episode_name)
        sum_dur_req = float(opts.get("intro_summary_sec") or opts.get("summary_outro_sec") or 3.5)
        sum_heading = str(opts.get("intro_summary_heading") or "RIDE OVERVIEW")
        sum_fade_in = (intro_summary_xfade is None) if route_intro_included else True
        sum_fade_out = intro_xfade is None
        sum_hash = _compute_card_fingerprint(
            kind="summary_outro",
            episode_name=episode_name,
            width=out_w,
            height=out_h,
            fps=fps,
            duration_sec=sum_dur_req,
            title=None,
            subtitle=None,
            bgm_credit="",
            ep_dir=ep_dir,
            use_vt=use_vt,
            edge_fade=sum_fade_in,
            use_basemap=use_basemap,
            extra_tag=f"pos=intro|fout={int(sum_fade_out)}|h={sum_heading}",
        )
        cached_sum = cache_dir / f"intro_sum_{sum_hash}.mp4"
        if use_cache and cached_sum.is_file() and cached_sum.stat().st_size > 1024:
            card_cache_hits += 1
            sum_mp4 = cached_sum
            sum_dur_actual = round(max(fps, int(round(sum_dur_req * fps))) / float(fps), 3)
            emit_progress(progress_cb, 5, "⚡ 复用缓存的片头骑行数据概览动画...")
        else:
            card_cache_misses += 1
            emit_progress(progress_cb, 5, f"渲染 {sum_dur_req:.1f} 秒片头骑行数据概览动画...")
            target_sum = cached_sum if use_cache else (seg_dir / "intro_summary.mp4")
            tmp_sum = target_sum.with_name(f".tmp_{target_sum.name}")
            assert_not_raw_write(tmp_sum, raw_dirs=raw_dirs)
            sum_res = render_summary_outro_clip(
                episode_name=episode_name,
                width=out_w,
                height=out_h,
                fps=fps,
                out_mp4=tmp_sum,
                duration_sec=sum_dur_req,
                bgm_credit="",
                fade_in=sum_fade_in,
                fade_out=sum_fade_out,
                use_basemap=use_basemap,
                heading_suffix=sum_heading,
            )
            tmp_sum.replace(target_sum)
            tmp_sum_png = tmp_sum.with_suffix(".png")
            if tmp_sum_png.is_file():
                tmp_sum_png.replace(target_sum.with_suffix(".png"))
            sum_mp4 = target_sum
            sum_dur_actual = float(sum_res["duration_sec"])
        seg_files.append(sum_mp4)
        seg_durs.append(sum_dur_actual)
        seg_transitions.append(intro_summary_transition if (route_intro_included and intro_summary_xfade is not None) else "cut")
        ov_is = intro_summary_xfade[1] if (route_intro_included and intro_summary_xfade is not None) else 0.0
        timeline_cursor = max(0.0, timeline_cursor - ov_is) + sum_dur_actual
        route_intro_included = True
        summary_outro_included = True

    for idx, raw_shot in enumerate(shots):
        _check_cancelled(episode_name)
        shot = dict(raw_shot)
        # 硬红线：任何时刻强制 1.0x 原速、禁止后期假 ND
        shot["speed"] = 1.0
        shot["digital_nd"] = False

        shot_label = str(shot.get("shot_id", f"C{idx + 1:02d}"))

        cinfo = (
            clip_lookup.get(str(shot.get("filename", "")))
            or clip_lookup.get(str(shot.get("clip_id", "")))
            or {}
        )
        src_path = Path(cinfo["abs_path"]) if cinfo.get("abs_path") else (raw_dir_path / str(shot.get("filename", "")))
        if not src_path.is_file():
            raise FileNotFoundError(f"镜头 {shot_label} 源视频不存在：{src_path}")

        src_w = int(cinfo.get("width") or 0)
        src_h = int(cinfo.get("height") or 0)
        has_audio = bool(cinfo.get("acodec")) if cinfo else True
        if src_w <= 0 or src_h <= 0:
            src_w, src_h, has_audio = _probe_dims_and_audio(src_path)

        start_sec = float(shot.get("start_sec", 0.0))
        end_sec = float(shot.get("end_sec", start_sec + 4.0))
        span_sec = max(1 / fps if climb else 0.5, end_sec - start_sec)
        shotlist_fps = int(shotlist.get("target_fps", 24) or 24)
        raw_fps_opt = opts.get("fps")
        fps_overridden = (
            raw_fps_opt is not None
            and str(raw_fps_opt).strip() != ""
            and str(raw_fps_opt).strip().lower() not in ("auto", "default")
        )
        raw_nf = int(shot.get("n_frames") or 0)
        if (not fps_overridden) and fps == shotlist_fps and raw_nf > 0:
            n_frames = max(1, raw_nf)
        else:
            n_frames = max(1, int(round(span_sec * fps)))
        dur_sec = n_frames / float(fps)

        _, preset_dict = _pick_preset_for_shot(shot, presets_map, default_daylight, default_golden)
        vf = build_hdr_vf(preset_dict, src_w, src_h, out_w, out_h, fps)

        trans_in = str(shot.get("transition_in") or ("fade_in_black_0.5s" if idx == 0 else "beat_cut"))
        if idx == 0 and "fade_in" in trans_in and not route_intro_included:
            m_fi = re.search(r"([0-9]+(?:\.[0-9]+)?)", trans_in)
            fi_d = float(m_fi.group(1)) if m_fi else 0.5
            vf += f",fade=t=in:st=0:d={fi_d:.3f}"
        if idx == len(shots) - 1 and not tail_after_shots:
            eff_outro_fade = min(max(0.6, outro_fade_sec), max(0.6, dur_sec * 0.45))
            vf += f",fade=t=out:st={max(0.0, dur_sec - eff_outro_fade):.3f}:d={eff_outro_fade:.3f}"

        af, shot_muted, shot_vol_db = _build_shot_audio_filter(
            shot,
            audio_groups,
            dur_sec,
            default_hp=240,
            default_lp=12000,
            default_amb_db=-12.0,
            outro_fade_sec=outro_fade_sec if (idx == len(shots) - 1 and not tail_after_shots) else None,
        )

        fp_hash = _compute_segment_fingerprint(
            src_path=src_path,
            start_sec=start_sec,
            n_frames=n_frames,
            fps=fps,
            out_w=out_w,
            out_h=out_h,
            vf=vf,
            af=af,
            has_audio=has_audio,
            vcodec=vcodec,
            seg_bitrate=seg_bitrate,
            use_vt=use_vt,
            mute=shot_muted,
            volume_db=shot_vol_db,
        )
        cached_path = cache_dir / f"seg_{fp_hash}.mp4"

        if use_cache and cached_path.is_file() and cached_path.stat().st_size > 1024:
            cache_hits += 1
            seg_path = cached_path
            emit_progress(
                progress_cb,
                0.05 + 0.45 * ((idx + 1) / max(1, len(shots))),
                f"⚡ 复用缓存 {idx + 1}/{len(shots)}: {shot_label}（已命中 {cache_hits} 镜）",
            )
        else:
            cache_misses += 1
            emit_progress(
                progress_cb,
                0.05 + 0.45 * (idx / max(1, len(shots))),
                f"切片与 HDR 调色 {idx + 1}/{len(shots)}: {shot_label}（需编码）",
            )
            target_path = cached_path if use_cache else (seg_dir / f"seg_{idx + 1:02d}_{shot_label}.mp4")
            tmp_target = target_path.with_name(f".tmp_{target_path.name}")
            assert_not_raw_write(tmp_target, raw_dirs=raw_dirs)

            enc_args = (
                h264_hw_args(vcodec, seg_bitrate)
                if use_vt
                else ["-c:v", "libx264", "-preset", "fast", "-crf", "16"]
            )

            if has_audio:
                cmd = [
                    FFMPEG_BIN,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    f"{start_sec:.3f}",
                    "-i",
                    str(src_path),
                    "-frames:v",
                    str(n_frames),
                    "-vf",
                    vf,
                    "-af",
                    af,
                    "-video_track_timescale",
                    str(fps * 1000),
                    *enc_args,
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "256k",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    str(tmp_target),
                ]
            else:
                cmd = [
                    FFMPEG_BIN,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    f"{start_sec:.3f}",
                    "-i",
                    str(src_path),
                    "-f",
                    "lavfi",
                    "-t",
                    f"{dur_sec:.6f}",
                    "-i",
                    "anullsrc=r=48000:cl=stereo",
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-frames:v",
                    str(n_frames),
                    "-vf",
                    vf,
                    "-video_track_timescale",
                    str(fps * 1000),
                    *enc_args,
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "256k",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    str(tmp_target),
                ]

            _run_ffmpeg(cmd, f"镜头 {shot_label} 切片调色失败", episode_name=episode_name)
            tmp_target.replace(target_path)
            seg_path = target_path

        seg_files.append(seg_path)
        seg_durs.append(dur_sec)
        eff_seg_trans = intro_transition if (idx == 0 and route_intro_included and intro_xfade is not None) else trans_in
        seg_transitions.append(eff_seg_trans)

        xf_parsed = _parse_xfade_transition(eff_seg_trans) if (idx > 0 or route_intro_included) else None
        dissolve_d = xf_parsed[1] if xf_parsed is not None else 0.0
        tin = max(0.0, timeline_cursor - dissolve_d)
        tout = tin + dur_sec
        shot["timeline_in_sec"] = round(tin, 4)
        shot["timeline_out_sec"] = round(tout, 4)
        shot["out_dur_sec"] = round(dur_sec, 6)
        shot["n_frames"] = n_frames
        normalized_shots.append(shot)
        timeline_cursor = tout

    if film_outro is not None:
        _check_cancelled(episode_name)
        film_in_transition = str(opts.get("outro_transition") or "dissolve_0.50s")
        film_in_xfade = _parse_xfade_transition(film_in_transition)
        emit_progress(progress_cb, 52, "规格化 VeloTrace 实况片尾...")
        outro_film_mp4, film_seg_dur, film_hit, film_has_audio = prepare_film_segment(
            film_outro,
            cache_dir=cache_dir if use_cache else None,
            fallback_path=seg_dir / "velotrace_film_outro.mp4",
            out_w=out_w,
            out_h=out_h,
            fps=fps,
            fade_in=film_in_xfade is None,
            fade_out=(outro_xfade is None) if summary_at_outro else True,
            keep_audio=film_keep_audio,
            enc_args=film_enc_args,
            raw_dirs=raw_dirs,
            run=_run_film_cmd,
        )
        if film_hit:
            card_cache_hits += 1
            emit_progress(progress_cb, 52, "⚡ 复用缓存的 VeloTrace 实况片尾...")
        else:
            card_cache_misses += 1
        seg_files.append(outro_film_mp4)
        seg_durs.append(film_seg_dur)
        seg_transitions.append(film_in_transition if film_in_xfade is not None else "cut")
        film_start = max(0.0, timeline_cursor - (film_in_xfade[1] if film_in_xfade is not None else 0.0))
        timeline_cursor = film_start + film_seg_dur
        if film_has_audio:
            film_duck_windows.append((film_start, timeline_cursor, FILM_BGM_DUCK_DB))

    if summary_at_outro:
        _check_cancelled(episode_name)
        outro_dur_req = float(opts.get("summary_outro_sec", 4.0))
        bgm_info = shotlist.get("bgm") or {}
        bgm_credit = ""
        if bgm_info.get("track") and not disable_bgm:
            bgm_credit = f"Music: {bgm_info.get('track')} by {bgm_info.get('artist', '')} ({bgm_info.get('license', 'CC-BY')})"
        outro_fade_in = outro_xfade is None
        outro_hash = _compute_card_fingerprint(
            kind="climb" if climb else "summary_outro",
            extra_tag=_cache_key("climb", {"stats": selection["stats"], "name": selection["name"],
                                            "profile": profile, "code": _HUD_SRC_SIG}) if climb else "",
            episode_name=episode_name,
            width=out_w,
            height=out_h,
            fps=fps,
            duration_sec=outro_dur_req,
            title=None,
            subtitle=None,
            bgm_credit=bgm_credit,
            ep_dir=ep_dir,
            use_vt=use_vt,
            edge_fade=outro_fade_in,
            use_basemap=use_basemap,
        )
        card_title = "赛段成绩卡" if climb else "动态片尾骑行数据总结账单卡"
        cached_outro = cache_dir / f"outro_{outro_hash}.mp4"
        if use_cache and cached_outro.is_file() and cached_outro.stat().st_size > 1024:
            card_cache_hits += 1
            outro_mp4 = cached_outro
            outro_dur_actual = round(max(fps, int(round(outro_dur_req * fps))) / float(fps), 3)
            emit_progress(progress_cb, 53, f"⚡ 复用缓存的{card_title}...")
        else:
            card_cache_misses += 1
            emit_progress(progress_cb, 53, f"渲染 {outro_dur_req:.1f} 秒{card_title}...")
            target_outro = cached_outro if use_cache else (seg_dir / "summary_outro.mp4")
            tmp_outro = target_outro.with_name(f".tmp_{target_outro.name}")
            assert_not_raw_write(tmp_outro, raw_dirs=raw_dirs)
            if climb:
                card_encoder = h264_hw_args(vcodec, seg_bitrate) if use_vt else ["-c:v", "libx264", "-preset", "fast", "-crf", "16"]
                outro_dur_actual = _render_scorecard(episode_name, selection, profile, out_w, out_h, fps,
                                                      outro_dur_req, tmp_outro, raw_dirs, card_encoder)
            else:
                outro_res = render_summary_outro_clip(
                    episode_name=episode_name,
                    width=out_w,
                    height=out_h,
                    fps=fps,
                    out_mp4=tmp_outro,
                    duration_sec=outro_dur_req,
                    bgm_credit=bgm_credit,
                    fade_in=outro_fade_in,
                    use_basemap=use_basemap,
                )
                outro_dur_actual = float(outro_res["duration_sec"])
            tmp_outro.replace(target_outro)
            tmp_outro_png = tmp_outro.with_suffix(".png")
            if tmp_outro_png.is_file():
                tmp_outro_png.replace(target_outro.with_suffix(".png"))
            outro_mp4 = target_outro
        seg_files.append(outro_mp4)
        seg_durs.append(outro_dur_actual)
        seg_transitions.append(outro_transition if outro_xfade is not None else "cut")
        outro_overlap = outro_xfade[1] if outro_xfade is not None else 0.0
        timeline_cursor = max(0.0, timeline_cursor - outro_overlap) + outro_dur_actual
        summary_outro_included = True

    total_dur = round(timeline_cursor, 4)

    # Step 2: 拼接视频与环境音（支持硬切 + 克制电影 xfade/acrossfade 转场）
    _check_cancelled(episode_name)
    emit_progress(progress_cb, 56, "拼接视频时间线与环境音轨...")

    video_assembled = seg_dir / "video_graded.mp4"
    ambient_wav = seg_dir / "ambient_mix.wav"
    assert_not_raw_write(video_assembled, raw_dirs=raw_dirs)

    # 把连续硬切分组，再在转场边界做 xfade / acrossfade
    groups: list[tuple[list[int], str, float]] = []  # ([seg_indices], xfade_name, xfade_dur)
    cur_group: list[int] = [0]
    cur_xf_name = "fade"
    cur_xf_dur = 0.0
    for idx in range(1, len(seg_files)):
        tr = seg_transitions[idx]
        parsed_xf = _parse_xfade_transition(tr)
        if parsed_xf is not None:
            groups.append((cur_group, cur_xf_name, cur_xf_dur))
            cur_xf_name, cur_xf_dur = parsed_xf
            cur_group = [idx]
        else:
            cur_group.append(idx)
    groups.append((cur_group, cur_xf_name, cur_xf_dur))

    timeline_key = _cache_key(
        "climb_timeline_v1" if climb else "timeline_v2",
        {
            "segs": [_path_sig(p) for p in seg_files],
            "transitions": seg_transitions,
            "durs": [round(float(d), 4) for d in seg_durs],
            "out_w": out_w,
            "out_h": out_h,
            "fps": fps,
            "vcodec": vcodec,
            "seg_bitrate": seg_bitrate,
            "use_vt": use_vt,
        },
    )
    cached_tl_mp4 = cache_dir / f"timeline_{timeline_key}.mp4"
    cached_tl_wav = cache_dir / f"timeline_{timeline_key}.wav"
    timeline_cache_hit = use_cache and _cache_usable(cached_tl_mp4) and _cache_usable(cached_tl_wav)
    if timeline_cache_hit:
        video_assembled = cached_tl_mp4
        ambient_wav = cached_tl_wav
        emit_progress(progress_cb, 60, "⚡ 复用已拼接的调色时间线与环境音（镜头与转场未变）")

    if not timeline_cache_hit:
        group_files: list[Path] = []
        group_durs: list[float] = []
        group_xf_names: list[str] = []
        group_dissolves: list[float] = []

        for g_idx, (indices, xf_name, diss_in) in enumerate(groups):
            gdur = sum(seg_durs[i] for i in indices)
            group_durs.append(gdur)
            group_xf_names.append(xf_name)
            group_dissolves.append(diss_in)
            if len(indices) == 1:
                group_files.append(seg_files[indices[0]])
            else:
                list_txt = seg_dir / f"concat_group_{g_idx}.txt"
                list_txt.write_text(
                    "\n".join(f"file '{seg_files[i].resolve().as_posix()}'" for i in indices) + "\n",
                    encoding="utf-8",
                )
                g_mp4 = seg_dir / f"group_{g_idx}.mp4"
                _run_ffmpeg(
                    [
                        FFMPEG_BIN,
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-f",
                        "concat",
                        "-safe",
                        "0",
                        "-i",
                        str(list_txt),
                        *(["-an"] if climb else []),
                        "-c",
                        "copy",
                        str(g_mp4),
                    ],
                    f"硬切分组 {g_idx} 合并失败",
                    episode_name=episode_name,
                )
                group_files.append(g_mp4)

        if climb:
            # 硬切串接 AAC 码流会累积每段的编码延迟和尾部填充。逐段解码后按画面帧长拼接原声。
            video_assembled = group_files[0]
            inputs = [arg for path in seg_files for arg in ("-i", str(path))]
            filters = [
                f"[{i}:a]aresample=48000,apad,atrim=end_sample={round(d * 48000)},asetpts=PTS-STARTPTS[a{i}]"
                for i, d in enumerate(seg_durs)
            ]
            streams = "".join(f"[a{i}]" for i in range(len(seg_files)))
            filters.append(f"{streams}concat=n={len(seg_files)}:v=0:a=1[ambient]")
            _run_ffmpeg([
                FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error", *inputs,
                "-filter_complex", ";".join(filters), "-map", "[ambient]", "-ar", "48000",
                "-ac", "2", "-c:a", "pcm_s16le", str(ambient_wav),
            ], "拼接赛段原声失败", episode_name=episode_name)
        elif len(group_files) == 1:
            video_assembled = group_files[0]
            _run_ffmpeg(
                [
                    FFMPEG_BIN,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(video_assembled),
                    "-vn",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s16le",
                    str(ambient_wav),
                ],
                "提取环境音轨失败",
                episode_name=episode_name,
            )
        else:
            inputs: list[str] = []
            for gf in group_files:
                inputs.extend(["-i", str(gf)])
            fc_parts: list[str] = []
            for gi in range(len(group_files)):
                fc_parts.append(
                    f"[{gi}:v]fps={fps},setsar=1,setpts=PTS-STARTPTS,settb=AVTB,format=yuv420p[v{gi}]"
                )
                fc_parts.append(
                    f"[{gi}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=PTS-STARTPTS[a{gi}]"
                )

            v_prev = "v0"
            a_prev = "a0"
            acc_d = group_durs[0]
            for gi in range(1, len(group_files)):
                dd = group_dissolves[gi]
                xf_name = group_xf_names[gi]
                offset = max(0.0, acc_d - dd)
                v_next = f"vx{gi}"
                a_next = f"ax{gi}"
                fc_parts.append(
                    f"[{v_prev}][v{gi}]xfade=transition={xf_name}:duration={dd:.3f}:offset={offset:.4f}[{v_next}]"
                )
                fc_parts.append(f"[{a_prev}][a{gi}]acrossfade=d={dd:.3f}:c1=tri:c2=tri[{a_next}]")
                v_prev, a_prev = v_next, a_next
                acc_d = offset + group_durs[gi]

            enc_args = (
                h264_hw_args(vcodec, seg_bitrate)
                if use_vt
                else ["-c:v", "libx264", "-preset", "fast", "-crf", "16"]
            )
            _run_ffmpeg(
                [
                    FFMPEG_BIN,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    *inputs,
                    "-filter_complex",
                    ";".join(fc_parts),
                    "-map",
                    f"[{v_prev}]",
                    *enc_args,
                    "-pix_fmt",
                    "yuv420p",
                    "-color_primaries",
                    "bt709",
                    "-color_trc",
                    "bt709",
                    "-colorspace",
                    "bt709",
                    "-color_range",
                    "tv",
                    "-an",
                    str(video_assembled),
                    "-map",
                    f"[{a_prev}]",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s16le",
                    str(ambient_wav),
                ],
                "时间线转场拼接失败",
                episode_name=episode_name,
            )

    if use_cache and not timeline_cache_hit:
        _store_in_cache(video_assembled, cached_tl_mp4)
        _store_in_cache(ambient_wav, cached_tl_wav)

    # Step 3 & Step 4: 调色完成后叠加可选片头标题 + 可选透明 HUD 视频层
    _check_cancelled(episode_name)
    composite_video = video_assembled
    title_cfg = (
        opts.get("title_card")
        if isinstance(opts.get("title_card"), dict)
        else (state.get("title_card") if isinstance(state.get("title_card"), dict) else {})
    )
    title_enabled = bool(title_cfg.get("enabled") and str(title_cfg.get("title", "")).strip())
    title_png: Path | None = None
    if title_enabled:
        title_png = _render_title_card_png(
            str(title_cfg.get("title", "")).strip(),
            str(title_cfg.get("subtitle", "")).strip(),
            out_w,
            out_h,
            seg_dir / "title_card.png",
            raw_dirs=raw_dirs,
        )

    hud_mov: Path | None = None
    hud_cache_hit = False
    if use_hud:
        if custom_hud_used and custom_hud_path is not None:
            emit_progress(progress_cb, 66, f"加载外部透明 HUD 叠层（调色后叠加）：{custom_hud_path.name}...")
            hud_mov = custom_hud_path
        else:
            emit_progress(progress_cb, 66, f"渲染 {hud_style} 透明 HUD 叠层（调色后叠加）...")
            if climb:
                tl_samples = segment.hud_samples(normalized_shots, total_dur, telemetry_points, selection, fps)
            else:
                tl_samples = _build_timeline_hud_samples(
                    normalized_shots, total_dur, telemetry_points, clip_lookup, float(hud_offset_sec or 0.0), hud_fps=4
                )
            hud_cfg_now = load_hud_config()
            hud_key = _cache_key(
                "hud_v1",
                {
                    "hud_code": _HUD_SRC_SIG,
                    **({"profile": profile} if climb else {}),
                    "style": hud_style,
                    "scale": hud_scale,
                    "opacity": hud_opacity,
                    "size": [out_w, out_h, fps],
                    "cfg": hud_cfg_now,
                    "athlete": _resolve_athlete_profile(hud_cfg_now, state),
                    "samples": hashlib.sha256(
                        json.dumps(tl_samples, sort_keys=True, default=str).encode("utf-8")
                    ).hexdigest(),
                    "points": hashlib.sha256(
                        json.dumps(telemetry_points, sort_keys=True, default=str).encode("utf-8")
                    ).hexdigest(),
                },
            )
            hud_mov = ep_dir / "02_work" / "hud_overlay" / f"hud_{hud_key}.mov"
            if use_cache and _cache_usable(hud_mov):
                hud_cache_hit = True
                emit_progress(progress_cb, 70, "⚡ 复用相同参数的透明 HUD 叠层")
            else:
                hud_tmp = hud_mov.with_name(f".tmp_{hud_mov.name}")
                render_hud_overlay_video(
                    episode_name=episode_name,
                    telemetry_points=telemetry_points,
                    timeline_samples=tl_samples,
                    segment_profile=profile,
                    width=out_w,
                    height=out_h,
                    fps=fps,
                    out_mov=hud_tmp,
                    hud_config=hud_cfg_now,
                    hud_style=hud_style,
                    hud_scale=hud_scale,
                    hud_opacity=hud_opacity,
                )
                hud_tmp.replace(hud_mov)

    # Step 5: 混音（环境音 + 可选 BGM + 分段 Ducking + 两遍 EBU R128 loudnorm）
    _check_cancelled(episode_name)
    emit_progress(progress_cb, 78, "执行环境音/BGM 混音与两遍 EBU R128 响度归一...")

    bgm_meta = shotlist.get("bgm") or {}
    bgm_file_path: Path | None = None
    if not disable_bgm and bgm_meta.get("file"):
        cand = Path(str(bgm_meta["file"]))
        if cand.is_file():
            bgm_file_path = cand
        elif (BGM_DIR / cand.name).is_file():
            bgm_file_path = BGM_DIR / cand.name

    eff_bgm_start_sec = (
        max(0.0, float(opts["bgm_start_sec"]))
        if opts.get("bgm_start_sec") not in (None, "")
        else (
            max(0.0, float(state["bgm_start_sec"]))
            if state.get("bgm_start_sec") is not None
            else max(0.0, float(bgm_meta.get("bgm_start_sec", 0.0) or 0.0))
        )
    )

    audio_key = _cache_key(
        "audio_mix_v1",
        {
            # 环境音完全由时间线输入决定，用时间线指纹标识（避免临时文件与缓存文件路径不同导致失配）
            "ambient": timeline_key,
            "bgm": _path_sig(bgm_file_path),
            "bgm_meta": {"bgm_start_sec": round(eff_bgm_start_sec, 3)},
            "total_dur": round(float(total_dur), 4),
            "bgm_auto_level": bool(opts.get("bgm_auto_level", True)),
            "bgm_base_db": opts.get("bgm_base_db"),
            "mode_bgm_base_db": mode_meta.get("bgm_base_db"),
            "audio_master": audio_master,
            "audio_groups": audio_groups,
            "film_duck": film_duck_windows,
            "shots": [
                [
                    s_.get("audio_group"),
                    s_.get("timeline_in_sec"),
                    s_.get("timeline_out_sec"),
                    bool(s_.get("mute", False)),
                    round(float(s_.get("volume_db") or 0.0), 2),
                ]
                for s_ in normalized_shots
            ],
        },
    )
    cached_mix_m4a = cache_dir / f"mix_{audio_key}.m4a"
    cached_mix_meta = cache_dir / f"mix_{audio_key}.json"
    audio_cache_hit = bool(use_cache and _cache_usable(cached_mix_m4a) and cached_mix_meta.is_file())
    if audio_cache_hit:
        mix_meta = load_json(cached_mix_meta, default={}) or {}
        mix_norm_m4a = cached_mix_m4a
        loudnorm_measured = mix_meta.get("loudnorm_measured") or {}
        bgm_measured_lufs = mix_meta.get("bgm_measured_lufs")
        bgm_pre_gain_db = float(mix_meta.get("bgm_pre_gain_db") or 0.0)
        emit_progress(progress_cb, 86, "⚡ 复用已混音并完成响度归一的音轨（音频输入未变）")
    else:
        mix_raw_wav = seg_dir / "mix_raw.wav"
        target_lufs = float(audio_master.get("target_lufs", -14.0))
        bgm_measured_lufs: float | None = None
        bgm_pre_gain_db = 0.0
        bgm_auto_level = bool(opts.get("bgm_auto_level", True))
        if bgm_file_path and bgm_file_path.is_file():
            bgm_start = eff_bgm_start_sec
            bgm_base_db = float(
                opts["bgm_base_db"]
                if opts.get("bgm_base_db") is not None
                else mode_meta.get("bgm_base_db", audio_master.get("bgm_base_db", -2.5))
            )
            if bgm_auto_level:
                bgm_measured_lufs, bgm_pre_gain_db = _measure_bgm_slice_lufs(
                    bgm_file_path, bgm_start, total_dur, target_lufs=target_lufs, episode_name=episode_name
                )
            effective_bgm_db = bgm_base_db + bgm_pre_gain_db
            fade_in_s = float(audio_master.get("bgm_fade_in_sec", 0.5))
            fade_out_s = min(float(audio_master.get("bgm_fade_out_sec", 3.5)), max(0.5, total_dur * 0.25))
            # 实况原声段与有原声的镜头同理：原声进环境音轨，配乐在该段按闪避包络压低（见 FILM_BGM_DUCK_DB）
            vol_expr = _build_bgm_duck_volume_expr(
                normalized_shots, audio_groups, effective_bgm_db, extra_windows=film_duck_windows
            )

            bgm_fc = (
                f"[1:a]atrim=start={bgm_start:.3f}:duration={total_dur:.4f},asetpts=PTS-STARTPTS,"
                f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"volume='{vol_expr}':eval=frame,"
                f"afade=t=in:st=0:d={fade_in_s:.3f},"
                f"afade=t=out:st={max(0.0, total_dur - fade_out_s):.3f}:d={fade_out_s:.3f}[bgm];"
                f"[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[amb];"
                f"[amb][bgm]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                f"atrim=0:{total_dur:.4f}[mix]"
            )
            _run_ffmpeg(
                [
                    FFMPEG_BIN,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(ambient_wav),
                    "-i",
                    str(bgm_file_path),
                    "-filter_complex",
                    bgm_fc,
                    "-map",
                    "[mix]",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s16le",
                    str(mix_raw_wav),
                ],
                "BGM 与环境音混音失败",
                episode_name=episode_name,
            )
        else:
            mix_raw_wav = ambient_wav

        mix_norm_m4a = seg_dir / "mix_norm.m4a"
        loudnorm_measured = _two_pass_loudnorm(
            mix_raw_wav,
            mix_norm_m4a,
            target_lufs=float(audio_master.get("target_lufs", -14.0)),
            target_tp=float(audio_master.get("target_tp", -1.0)),
            target_lra=float(audio_master.get("target_lra", 7.0)),
            raw_dirs=raw_dirs,
            episode_name=episode_name,
        )

    if use_cache and not audio_cache_hit:
        _store_in_cache(mix_norm_m4a, cached_mix_m4a)
        save_json(
            cached_mix_meta,
            {
                "loudnorm_measured": loudnorm_measured,
                "bgm_measured_lufs": bgm_measured_lufs,
                "bgm_pre_gain_db": bgm_pre_gain_db,
            },
            raw_dirs=raw_dirs,
        )

    # Step 6: 最终合成与高码率封装（先调色视频 -> 叠加标题 -> 叠加 HUD -> 合并归一音轨）
    _check_cancelled(episode_name)
    emit_progress(progress_cb, 90, f"封装输出 {out_mp4.name}...")

    final_inputs: list[str] = ["-i", str(composite_video)]
    overlay_fc: list[str] = []
    cur_v = "0:v"
    if climb:
        # 与按帧采样的赛段 HUD 共用零起点，消除 concat 后首帧携带的 AAC 起始偏移。
        overlay_fc.append(f"[0:v]settb=1/{fps},setpts=N[climb_v]")
        cur_v = "climb_v"
    next_in_idx = 1

    if title_png and title_png.is_file():
        final_inputs.extend(["-loop", "1", "-t", f"{total_dur:.4f}", "-i", str(title_png)])
        t_idx = next_in_idx
        next_in_idx += 1
        overlay_fc.append(
            f"[{t_idx}:v]format=rgba,fade=t=in:st=0.6:d=0.5:alpha=1,fade=t=out:st=3.1:d=0.5:alpha=1[title_ov]"
        )
        overlay_fc.append(f"[{cur_v}][title_ov]overlay=shortest=1:format=auto[v_titled]")
        cur_v = "v_titled"

    if hud_mov and hud_mov.is_file():
        if hud_mov.suffix.lower() == ".webm":
            hud_vc = _probe_vcodec(hud_mov)
            if hud_vc == "vp9":
                final_inputs.extend(["-c:v", "libvpx-vp9"])
            elif hud_vc == "vp8":
                final_inputs.extend(["-c:v", "libvpx"])
        final_inputs.extend(["-i", str(hud_mov)])
        h_idx = next_in_idx
        next_in_idx += 1
        hud_filters: list[str] = []
        if custom_hud_used:
            hud_filters.append(f"scale={out_w}:{out_h}:flags=lanczos")
        hud_filters.append("format=rgba")
        if not custom_hud_used and normalized_shots:
            first_in = float(normalized_shots[0].get("timeline_in_sec", 0.0))
            if route_intro_included and intro_xfade is not None:
                hud_filters.append(f"fade=t=in:st={first_in:.3f}:d={intro_xfade[1]:.3f}:alpha=1")
            if not tail_after_shots:
                eff_outro_fade = min(
                    max(0.6, outro_fade_sec),
                    max(0.6, float(normalized_shots[-1].get("out_dur_sec", 2.0)) * 0.45),
                )
                hud_filters.append(
                    f"fade=t=out:st={max(0.0, total_dur - eff_outro_fade):.3f}:d={eff_outro_fade:.3f}:alpha=1"
                )
        overlay_fc.append(f"[{h_idx}:v]{','.join(hud_filters)}[hud_ov]")
        overlay_fc.append(f"[{cur_v}][hud_ov]overlay=shortest=1:format=auto[v_hud]")
        cur_v = "v_hud"

    subtitles_burned = False
    srt_file: Path | None = None
    if burn_subtitles:
        manual_srt = ep_dir / "01_analysis" / "subtitles.srt"
        draft_srt = ep_dir / "01_analysis" / "subtitles_draft.srt"
        if opts.get("srt_path") and Path(str(opts["srt_path"])).is_file():
            srt_file = Path(str(opts["srt_path"]))
        elif manual_srt.is_file() and manual_srt.stat().st_size > 8:
            srt_file = manual_srt
        else:
            mapped_srt = build_timeline_srt(
                episode_name,
                {"shots": normalized_shots},
                intro_offset_sec=0.0,
            )
            if mapped_srt is not None and mapped_srt.is_file() and mapped_srt.stat().st_size > 8:
                srt_file = mapped_srt
            elif draft_srt.is_file() and draft_srt.stat().st_size > 8:
                srt_file = draft_srt
    if srt_file is not None:
        sub_mov = render_srt_overlay_video(
            srt_path=srt_file,
            total_dur=total_dur,
            width=out_w,
            height=out_h,
            fps=fps,
            out_mov=seg_dir / f"subtitles_{stem_tag}.mov",
            raw_dirs=raw_dirs,
            episode_name=episode_name,
        )
        if sub_mov and sub_mov.is_file():
            final_inputs.extend(["-i", str(sub_mov)])
            s_idx = next_in_idx
            next_in_idx += 1
            overlay_fc.append(f"[{cur_v}][{s_idx}:v]overlay=shortest=1:format=auto[v_sub]")
            cur_v = "v_sub"
            subtitles_burned = True

    final_inputs.extend(["-i", str(mix_norm_m4a)])
    a_idx = next_in_idx

    final_enc_args = (
        h264_hw_args(vcodec, target_bitrate)
        if use_vt
        else ["-c:v", "libx264", "-preset", "medium", "-b:v", target_bitrate, "-profile:v", "high"]
    )

    mux_cmd = [
        FFMPEG_BIN,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        *final_inputs,
    ]
    if overlay_fc:
        mux_cmd.extend(["-filter_complex", ";".join(overlay_fc), "-map", f"[{cur_v}]"])
    else:
        mux_cmd.extend(["-map", "0:v:0"])

    mux_cmd.extend(
        [
            "-map",
            f"{a_idx}:a:0",
            *final_enc_args,
            "-pix_fmt",
            "yuv420p",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-colorspace",
            "bt709",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            *(["-t", f"{total_dur:.6f}"] if climb else ["-shortest"]),
            str(out_mp4),
        ]
    )
    assert_not_raw_write(out_mp4, raw_dirs=raw_dirs)
    _run_ffmpeg(mux_cmd, f"最终封装 {out_mp4.name} 失败", episode_name=episode_name)

    size_mb = round(out_mp4.stat().st_size / (1024 * 1024), 2)
    elapsed_sec = round(time.time() - t0_render, 2)
    cache_stats = {
        "enabled": use_cache,
        "hits": cache_hits,
        "misses": cache_misses,
        "total": len(normalized_shots),
        "card_hits": card_cache_hits,
        "card_misses": card_cache_misses,
        "hit_ratio_pct": round((cache_hits / max(1, len(normalized_shots))) * 100.0, 1),
        "elapsed_sec": elapsed_sec,
        "timeline_hit": bool(timeline_cache_hit),
        "audio_mix_hit": bool(audio_cache_hit),
        "hud_overlay_hit": bool(hud_cache_hit),
    }

    # 更新状态与制作日志（区分技术导出完成 vs 用户验收）
    # 渲染耗时较长，只把本次结果写进最新状态，不用开头的快照整体回写，以免冲掉期间的其它修改。
    def _record_render(latest: dict[str, Any]) -> None:
        latest["last_render_cache_stats"] = {**cache_stats, "export_filename": out_mp4.name, "mode": mode}
        record_export_music(latest, out_mp4.name, bgm_file_path, bgm_meta)
        record_export_plan(latest, out_mp4.name, shotlist, beats if bgm_file_path else {},
                           eff_bgm_start_sec, normalized_shots[0]["timeline_in_sec"])
        if use_cache:
            latest.setdefault("export_timeline_keys", {})[out_mp4.name] = timeline_key
        if mode == "preview":
            if climb:
                if latest.get("segment") != selection:
                    raise ValueError("渲染期间已更改赛段，请按新分镜重新预览")
                latest["segment"]["preview_version"] = out_mp4.name
            record_preview_ready(latest, out_mp4.name)
        else:
            latest["final_status"] = "pending_user_acceptance"
            latest["latest_final"] = out_mp4.name

    update_episode_state(episode_name, _record_render)

    hud_log_desc = "关闭"
    if use_hud:
        if custom_hud_used and custom_hud_path is not None:
            hud_log_desc = f"已叠加外部透明 HUD 叠层 {safe_rel_path(custom_hud_path)}（调色后叠加）"
        else:
            hud_extra = []
            if hud_scale is not None:
                hud_extra.append(f"scale={hud_scale:.2f}x")
            if hud_opacity is not None:
                hud_extra.append(f"opacity={int(round(hud_opacity * 100))}%")
            extra_s = f"，{', '.join(hud_extra)}" if hud_extra else ""
            hud_log_desc = f"已叠加 {hud_style}（调色后，offset={hud_offset_sec:+.1f}s{extra_s}）"

    intro_kind = "VeloTrace 实况开场" if film_intro is not None else "动态底图轨迹开场"
    intro_tag = f" · 含 {intro_dur_actual:.1f}s {intro_kind}" if (enable_route_intro and intro_dur_actual > 0) else ""
    summary_tag = (
        " · 含片头数据概览卡"
        if summary_at_intro
        else (" · 含片尾骑行账单卡" if summary_at_outro else ("" if film_outro is not None else f" · 片尾 {outro_fade_sec:.1f}s 平滑渐暗"))
    )
    if climb:
        summary_tag = f" · 爬坡挑战 {selection['name']} · 覆盖 {selection['coverage_ratio']:.1%} · 含 3.5s 成绩卡"
    if film_outro is not None:
        summary_tag = f" · 含 {film_seg_dur:.1f}s VeloTrace 实况片尾" + summary_tag
    if film_path is not None and film_keep_audio:
        summary_tag += "（实况保留原声）"
    bgm_balance_tag = (
        f"（BGM 预平衡 {bgm_measured_lufs:.1f} LUFS → 前置增益 {bgm_pre_gain_db:+.1f} dB）"
        if bgm_measured_lufs is not None
        else ""
    )
    log_heading = f"Phase {'4' if mode == 'preview' else '5'}：渲染输出 `{out_mp4.name}`"
    loudnorm_desc = (
        "已旁路（静音或低于响度门限，直接封装原轨）"
        if loudnorm_measured.get("loudnorm_bypassed")
        else (
            "已单遍动态归一至 `-14.0 LUFS`（防过载削波）"
            if loudnorm_measured.get("loudnorm_mode") == "dynamic_fallback"
            else "已线性归一至 `-14.0 LUFS`"
        )
    )
    log_body = (
        f"- **产物路径**：`{safe_rel_path(out_mp4)}`（`{size_mb} MB`，耗时 `{elapsed_sec}s`）\n"
        f"- **视频模式**：`{video_mode}`（{mode_meta.get('name', video_mode)}）"
        f"{intro_tag}"
        f"{summary_tag}"
        f"{' · 含 SRT 字幕压制' if subtitles_burned else ''}"
        f"{' · 纯原声无 BGM' if disable_bgm else ''}\n"
        f"- **增量缓存**：`{'开启' if use_cache else '关闭'}`（命中 `{cache_hits}/{len(normalized_shots)}` 镜，`{cache_stats['hit_ratio_pct']}%`"
        f"{f'，片头/尾缓存命中 {card_cache_hits}/{card_cache_hits + card_cache_misses}' if (card_cache_hits + card_cache_misses) > 0 else ''}"
        f"，时间线{'复用' if timeline_cache_hit else '重拼'} / 混音{'复用' if audio_cache_hit else '重算'} / HUD{'复用' if hud_cache_hit else ('重绘' if use_hud and not custom_hud_used else '无')}）\n"
        f"- **画幅规格**：`{out_w}x{out_h}` @ `{fps}fps`，`{vcodec}` `{target_bitrate}`，`bt709`，`+faststart`\n"
        f"- **镜头与时长**：`{len(normalized_shots)}` 镜全 `1.0x` 原速（零假 ND），总时长 `{total_dur:.2f}s`\n"
        f"- **调色与 HUD**：日光预设 `{default_daylight}` / 落日预设 `{default_golden}`；"
        f"HUD `{hud_log_desc}`\n"
        f"- **响度测量（Pass 1 输入）**：`I={loudnorm_measured.get('input_i')} LUFS`, `TP={loudnorm_measured.get('input_tp')} dBTP`{bgm_balance_tag}，{loudnorm_desc}\n"
        f"- **当前验收状态**：`{'待技术 QA 与用户闸门 2 审片' if mode == 'preview' else '待技术 QA 与用户终版验收'}`"
    )
    append_production_log(episode_name, log_heading, log_body)

    emit_progress(progress_cb, 100, f"{out_mp4.name} 渲染完成（缓存命中 {cache_hits}/{len(normalized_shots)}，耗时 {elapsed_sec}s）")

    return {
        "filename": out_mp4.name,
        "export_filename": out_mp4.name,
        "abs_path": str(out_mp4.resolve()),
        "rel_path": safe_rel_path(out_mp4),
        "mode": mode,
        "video_mode": video_mode,
        "hud_style": hud_style,
        "hud_scale": hud_scale,
        "hud_opacity": hud_opacity,
        "summary_position": summary_position,
        "outro_fade_sec": outro_fade_sec,
        "custom_hud_mov": safe_rel_path(custom_hud_path) if (custom_hud_used and custom_hud_path is not None) else None,
        "route_intro_included": route_intro_included,
        "summary_outro_included": summary_outro_included,
        "velotrace_film_position": film_position if film_path is not None else None,
        "velotrace_film_keep_audio": bool(film_path is not None and film_keep_audio),
        "subtitles_burned": subtitles_burned,
        "bgm_disabled": disable_bgm,
        "bgm_measured_lufs": bgm_measured_lufs,
        "bgm_pre_gain_db": bgm_pre_gain_db,
        "width": out_w,
        "height": out_h,
        "fps": fps,
        "duration_sec": total_dur,
        "size_mb": size_mb,
        "encoder": vcodec,
        "bitrate": target_bitrate,
        "color_preset": default_daylight,
        "golden_preset": default_golden,
        "use_hud": use_hud,
        "hud_offset_sec": hud_offset_sec,
        "loudnorm_measured": loudnorm_measured,
        "cache_stats": cache_stats,
        "bgm": bgm_meta,
    }


def _probe_media_duration_and_audio(path: Path) -> tuple[float, bool, bool]:
    """用 ffprobe 读取媒体文件的时长、视频流存在状态与音轨存在状态。"""
    cmd = [
        FFPROBE_BIN,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise ValueError(f"无法解析源导出文件媒体信息：{path.name}")
    data = json.loads(proc.stdout)
    streams = data.get("streams", []) or []
    fmt = data.get("format", {}) or {}
    vstream = next((s for s in streams if s.get("codec_type") == "video"), None)
    has_video = vstream is not None
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    dur_sec = float(
        fmt.get("duration")
        or (vstream.get("duration") if isinstance(vstream, dict) else 0.0)
        or 0.0
    )
    return dur_sec, has_video, has_audio


def remux_episode_audio(
    episode_name: str,
    source_export: str,
    *,
    bgm_filename: str | None = None,
    bgm_start_sec: float | None = None,
    bgm_base_db: float | None = None,
    disable_bgm: bool = False,
    bgm_auto_level: bool = True,
    progress_cb: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """无损视频拷贝（-c:v copy）快速换曲 / 纯原声重封装，严格递增版本号永不覆盖历史导出。"""
    t0_remux = time.time()
    _check_cancelled(episode_name)

    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")

    raw_src = str(source_export or "").strip()
    src_name = Path(raw_src).name
    if (
        not raw_src
        or src_name != raw_src
        or "/" in raw_src
        or "\\" in raw_src
        or ".." in raw_src
        or "\x00" in raw_src
    ):
        raise ValueError(f"非法的源导出文件名：{source_export!r}")

    export_dir = (ep_dir / "03_export").resolve()
    src_mp4 = (export_dir / src_name).resolve()
    if src_mp4.parent != export_dir:
        raise ValueError(f"源导出文件越界（必须位于 03_export/ 内）：{source_export!r}")
    if not src_mp4.is_file():
        raise FileNotFoundError(f"源导出文件不存在：{src_name}")
    if src_mp4.suffix.lower() != ".mp4":
        raise ValueError(f"源导出文件必须为 .mp4 格式：{src_name}")

    state = get_episode_state(episode_name)
    raw_dir_path = Path(state.get("raw_dir") or (ep_dir / "00_raw" / "video"))
    raw_dirs = [raw_dir_path]

    emit_progress(progress_cb, 10, f"探测源成片 {src_name} 媒体流...")
    duration_sec, has_video, has_src_audio = _probe_media_duration_and_audio(src_mp4)
    if not has_video or duration_sec <= 0.1:
        raise ValueError(f"源导出文件缺少有效视频流或时长异常：{src_name}")

    # 匹配源导出前缀并严格递增版本号（绝不覆盖 source_export）
    if src_name.startswith("final-"):
        mode_prefix = "final"
    elif src_name.startswith("preview-"):
        mode_prefix = "preview"
    else:
        mode_prefix = "vertical"

    emit_progress(progress_cb, 25, "准备环境音轨与音频预设...")
    work_root = ep_dir / "02_work"
    src_stem_us = src_mp4.stem.replace("-", "_")
    origin = get_export_ambient_source(ep_dir, state, src_name)
    source_music = get_export_music(ep_dir, state, src_name)
    candidates = []
    prior_remux_dir = work_root / f"remux_{src_stem_us}"
    # A legacy basename reused by two producers cannot establish which native stem
    # matches the surviving MP4 when both its receipt and production log are gone.
    if origin == "native" or (origin is None and not prior_remux_dir.is_dir()):
        timeline_key = (state.get("export_timeline_keys") or {}).get(src_name)
        if isinstance(timeline_key, str) and re.fullmatch(r"[0-9a-f]{16}", timeline_key):
            candidates.append(work_root / "segment_cache" / f"timeline_{timeline_key}.wav")
        candidates.extend([
            work_root / f"segments_{src_stem_us}" / "ambient_mix.wav",
            work_root / f"segments_{src_mp4.stem}" / "ambient_mix.wav",
            work_root / f"segments_{src_stem_us}" / "ambient_v.wav",
        ])
    elif origin in ("cached_ambient_stem", "verified_source_export_audio"):
        stem = "ambient_mix.wav" if origin == "cached_ambient_stem" else "source_audio.wav"
        candidates.append(prior_remux_dir / stem)
    cached_ambient = next((path for path in candidates if _cache_usable(path)), None)
    # When the source was music-only there is nothing to extract from its encoded audio.
    can_extract = has_src_audio and source_music == {} and origin != "none"
    if cached_ambient is None and has_src_audio and not can_extract and origin != "none":
        raise ValueError("缺少可确认的环境音干声。请从原始分镜重新渲染，再换曲或导出纯原声。")
    if cached_ambient is None and not can_extract and disable_bgm:
        raise ValueError("无法生成纯原声重封装：源版本没有可用的环境音干声")

    out_mp4 = reserve_export_path(ep_dir, mode_prefix, raw_dirs=raw_dirs)
    assert_not_raw_write(out_mp4, raw_dirs=raw_dirs)
    work_dir = work_root / f"remux_{out_mp4.stem.replace('-', '_')}"
    assert_not_raw_write(work_dir, raw_dirs=raw_dirs)
    work_dir.mkdir(parents=True, exist_ok=True)
    ambient_wav: Path | None = None
    if cached_ambient is not None:
        ambient_source = "cached_ambient_stem"
        ambient_wav = work_dir / "ambient_mix.wav"
        assert_not_raw_write(ambient_wav, raw_dirs=raw_dirs)
        shutil.copy2(cached_ambient, ambient_wav)
    elif can_extract:
        ambient_source = "verified_source_export_audio"
        extracted_wav = work_dir / "source_audio.wav"
        assert_not_raw_write(extracted_wav, raw_dirs=raw_dirs)
        _run_ffmpeg(
            [
                FFMPEG_BIN,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(src_mp4),
                "-vn",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-c:a",
                "pcm_s16le",
                str(extracted_wav),
            ],
            "从源导出文件提取音轨失败",
            episode_name=episode_name,
        )
        ambient_wav = extracted_wav
    else:
        ambient_source = "none"
        ambient_wav = None

    # 2. 解析音频配置、分镜单 BGM 元数据与目标曲目
    shotlist, _ = load_shotlist(episode_name)
    shots = (shotlist or {}).get("shots", []) if isinstance(shotlist, dict) else []
    bgm_meta = (shotlist or {}).get("bgm") or {}

    audio_cfg = load_audio_profiles()
    audio_master = audio_cfg.get("master", {})
    audio_groups = audio_cfg.get("groups", {})
    video_mode = str(state.get("video_mode") or (shotlist or {}).get("video_mode") or "safa_cinema")
    mode_meta = get_video_mode(video_mode)

    target_lufs = float(audio_master.get("target_lufs", -14.0))
    target_tp = float(audio_master.get("target_tp", -1.0))
    target_lra = float(audio_master.get("target_lra", 7.0))

    bgm_file_path: Path | None = None
    if not disable_bgm:
        if bgm_filename is not None and str(bgm_filename).strip():
            req_bgm = str(bgm_filename).strip()
            cand_in_dir = BGM_DIR / Path(req_bgm).name
            requested_path = Path(req_bgm)
            if requested_path.is_absolute() or requested_path.parent != Path("."):
                if not requested_path.is_file():
                    raise FileNotFoundError(f"指定的 BGM 文件不存在：{req_bgm}")
                bgm_file_path = requested_path
            elif cand_in_dir.is_file():
                bgm_file_path = cand_in_dir
            elif Path(req_bgm).is_file():
                bgm_file_path = Path(req_bgm)
            else:
                raise FileNotFoundError(f"指定的 BGM 文件不存在：{req_bgm}")
        elif bgm_meta.get("file"):
            cand = Path(str(bgm_meta["file"]))
            if cand.is_file():
                bgm_file_path = cand
            elif (BGM_DIR / cand.name).is_file():
                bgm_file_path = BGM_DIR / cand.name

    # 3. 混音构建 mix_raw.wav
    _check_cancelled(episode_name)
    mix_raw_wav = work_dir / "mix_raw.wav"
    assert_not_raw_write(mix_raw_wav, raw_dirs=raw_dirs)
    resolved_bgm_filename: str | None = None
    bgm_measured_lufs: float | None = None
    bgm_pre_gain_db = 0.0
    eff_bgm_start_used = 0.0

    if not disable_bgm and bgm_file_path is not None and bgm_file_path.is_file():
        resolved_bgm_filename = bgm_file_path.name
        eff_bgm_start = max(
            0.0,
            float(bgm_start_sec)
            if bgm_start_sec is not None
            else (
                float(state["bgm_start_sec"])
                if state.get("bgm_start_sec") is not None
                else float(bgm_meta.get("bgm_start_sec", 0.0) or 0.0)
            ),
        )
        eff_bgm_start_used = round(eff_bgm_start, 3)
        eff_bgm_base_db = float(
            bgm_base_db
            if bgm_base_db is not None
            else mode_meta.get("bgm_base_db", audio_master.get("bgm_base_db", -2.5))
        )

        if bgm_auto_level:
            emit_progress(progress_cb, 42, f"预测量 BGM 响度：{resolved_bgm_filename}...")
            bgm_measured_lufs, bgm_pre_gain_db = _measure_bgm_slice_lufs(
                bgm_file_path, eff_bgm_start, duration_sec, target_lufs=target_lufs, episode_name=episode_name
            )
        effective_bgm_db = eff_bgm_base_db + bgm_pre_gain_db
        fade_in_s = float(audio_master.get("bgm_fade_in_sec", 0.5))
        fade_out_s = min(float(audio_master.get("bgm_fade_out_sec", 3.5)), max(0.5, duration_sec * 0.25))
        vol_expr = (
            _build_bgm_duck_volume_expr(shots, audio_groups, effective_bgm_db)
            if ambient_wav is not None and shots
            else f"{10.0 ** (effective_bgm_db / 20.0):.6f}"
        )

        emit_progress(progress_cb, 55, "混音合成新音轨（含渐入渐出与预平衡）...")
        bgm_chain = (
            f"atrim=start={eff_bgm_start:.3f}:duration={duration_sec:.4f},asetpts=PTS-STARTPTS,"
            f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"apad=whole_dur={duration_sec:.4f},atrim=0:{duration_sec:.4f},"
            f"volume='{vol_expr}':eval=frame,"
            f"afade=t=in:st=0:d={fade_in_s:.3f},"
            f"afade=t=out:st={max(0.0, duration_sec - fade_out_s):.3f}:d={fade_out_s:.3f}[bgm]"
        )

        if ambient_wav is not None:
            fc = (
                f"[1:a]{bgm_chain};"
                f"[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[amb];"
                f"[amb][bgm]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                f"atrim=0:{duration_sec:.4f}[mix]"
            )
            _run_ffmpeg(
                [
                    FFMPEG_BIN,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(ambient_wav),
                    "-i",
                    str(bgm_file_path),
                    "-filter_complex",
                    fc,
                    "-map",
                    "[mix]",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s16le",
                    str(mix_raw_wav),
                ],
                "重封装混音失败",
                episode_name=episode_name,
            )
        else:
            _run_ffmpeg(
                [
                    FFMPEG_BIN,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    str(bgm_file_path),
                    "-filter_complex",
                    f"[0:a]{bgm_chain}",
                    "-map",
                    "[bgm]",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s16le",
                    str(mix_raw_wav),
                ],
                "纯 BGM 音轨构建失败",
                episode_name=episode_name,
            )
    else:
        if ambient_wav is None:
            raise ValueError("未指定有效 BGM 且源导出文件不含可用音轨，无法重封装")
        mix_raw_wav = ambient_wav

    # 4. 两遍 EBU R128 响度归一至 -14.0 LUFS / -1.0 dBTP
    emit_progress(progress_cb, 72, "执行两遍 EBU R128 响度归一（-14.0 LUFS / -1.0 dBTP）...")
    mix_norm_m4a = work_dir / "mix_norm.m4a"
    loudnorm_measured = _two_pass_loudnorm(
        mix_raw_wav,
        mix_norm_m4a,
        target_lufs=target_lufs,
        target_tp=target_tp,
        target_lra=target_lra,
        raw_dirs=raw_dirs,
        episode_name=episode_name,
    )

    # 5. 无损拷贝视频流 + 替换新音轨封装
    _check_cancelled(episode_name)
    emit_progress(progress_cb, 90, f"无损拷贝视频流并封装 {out_mp4.name}...")
    mux_cmd = [
        FFMPEG_BIN,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src_mp4),
        "-i",
        str(mix_norm_m4a),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "copy",
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
        "-shortest",
        str(out_mp4),
    ]
    assert_not_raw_write(out_mp4, raw_dirs=raw_dirs)
    _run_ffmpeg(mux_cmd, f"无损音轨重封装 {out_mp4.name} 失败", episode_name=episode_name)

    size_mb = round(out_mp4.stat().st_size / (1024 * 1024), 2)
    elapsed_sec = round(time.time() - t0_remux, 2)
    try:
        out_dur, _, _ = _probe_media_duration_and_audio(out_mp4)
        final_dur = round(out_dur if out_dur > 0.1 else duration_sec, 3)
    except Exception:
        final_dur = round(duration_sec, 3)

    # 6. 更新 episode_state.json 与 PRODUCTION_LOG.md
    def _record_remux(latest: dict[str, Any]) -> None:
        latest["last_audio_remux"] = {
            "export_filename": out_mp4.name,
            "source_export": src_name,
            "bgm_filename": resolved_bgm_filename,
            "bgm_start_sec": eff_bgm_start_used,
            "disable_bgm": bool(disable_bgm),
            "ambient_source": ambient_source,
            "elapsed_sec": elapsed_sec,
            "updated_at": now_iso(),
        }
        record_export_music(latest, out_mp4.name, bgm_file_path, bgm_meta, ambient_source=ambient_source)
        # 换音保留源版画面和片头，不关联后来编辑的活动分镜或其它曲目的拍点。
        source_plan = (latest.get("export_plans") or {}).get(src_name)
        if source_plan:
            beats = source_plan.get("beats") or {}
            beat_file = beats.get("file")
            if not bgm_file_path or not beat_file or Path(beat_file).resolve() != bgm_file_path.resolve():
                beats = {}
            latest["export_plans"][out_mp4.name] = {
                **source_plan, "beats": beats, "bgm_start_sec": eff_bgm_start_used,
            }
        gate = (latest.get("gates") or {}).get("gate_2_preview") or {}
        is_vertical_preview = mode_prefix == "vertical" and (
            src_name == gate.get("version")
            or src_name in gate.get("vertical_preview_versions", [])
            or src_name in gate.get("approved_versions", [])
        )
        if mode_prefix == "preview" or is_vertical_preview:
            record_preview_ready(latest, out_mp4.name)
        elif mode_prefix == "final":
            latest["final_status"] = "pending_user_acceptance"
            latest["latest_final"] = out_mp4.name

    update_episode_state(episode_name, _record_remux)

    bgm_desc = (
        "纯原声（关闭 BGM）"
        if disable_bgm
        else (resolved_bgm_filename or "未配置 BGM（沿用环境音）")
    )
    balance_note = (
        f"（BGM 预平衡 {bgm_measured_lufs:.1f} LUFS → {bgm_pre_gain_db:+.1f} dB）"
        if bgm_measured_lufs is not None
        else ""
    )
    log_body = (
        f"- **产物路径**：`{safe_rel_path(out_mp4)}`（`{size_mb} MB`，耗时 `{elapsed_sec}s`，视频流 `-c:v copy` 零重编码）\n"
        f"- **基于版本**：`{src_name}` | **环境音来源**：`{ambient_source}`\n"
        f"- **新音轨配置**：`{bgm_desc}`{balance_note}\n"
        f"- **响度测量（Pass 1）**：`I={loudnorm_measured.get('input_i')} LUFS`, `TP={loudnorm_measured.get('input_tp')} dBTP`，已线性归一至 `{target_lufs:.1f} LUFS / {target_tp:.1f} dBTP`"
    )
    append_production_log(episode_name, f"音频无损重封装 `{out_mp4.name}`", log_body)

    emit_progress(progress_cb, 100, f"{out_mp4.name} 音频无损重封装完成（耗时 {elapsed_sec}s）")
    return {
        "filename": out_mp4.name,
        "export_filename": out_mp4.name,
        "abs_path": str(out_mp4.resolve()),
        "rel_path": safe_rel_path(out_mp4),
        "source_export": src_name,
        "video_stream_copied": True,
        "bgm_filename": resolved_bgm_filename,
        "bgm_start_sec": eff_bgm_start_used,
        "disable_bgm": bool(disable_bgm),
        "bgm_measured_lufs": bgm_measured_lufs,
        "bgm_pre_gain_db": bgm_pre_gain_db,
        "loudnorm_measured": loudnorm_measured,
        "size_mb": size_mb,
        "duration_sec": final_dur,
        "elapsed_sec": elapsed_sec,
        "ambient_source": ambient_source,
    }
