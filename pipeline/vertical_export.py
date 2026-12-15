"""横屏 16:9 骑行期次一键派生 9:16 竖屏高光切片引擎（适配抖音 / 小红书 / 视频号 / Reels）。

遵守全部红线：
- 原片绝对只读；
- 严格递增版本命名 vertical-v1.mp4 / vertical-v2.mp4，绝不覆盖历史成片；
- 全片 1.0x 原速、零后期假 ND 模糊、通透 HDR 调色与两遍 EBU R128 响度归一；
- 支持 cinema_blur（居中完整保留 16:9 公路超广角 + 上下电影柔焦衬底 + 极简标题/数据签）与 crop_fill（满屏中心 9:16 竖裁）。
"""

from __future__ import annotations

import copy
import hashlib
import json
import time
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageFont

from pipeline.beat_sync import _derive_bgm_sections, _score_climax_shot
from pipeline.config import (
    system_font_candidates,
    BGM_DIR,
    FFMPEG_BIN,
    assert_not_raw_write,
    detect_camera_label,
    detect_environment,
    h264_hw_args,
    preferred_h264_hw_encoder,
    emit_progress,
    load_audio_profiles,
    load_color_presets,
    load_hud_config,
    load_json,
    safe_rel_path,
)
from pipeline.episode_store import (
    append_production_log,
    get_episode_dir,
    get_episode_state,
    load_shotlist,
    record_export_music,
    record_export_plan,
    record_preview_ready,
    reserve_export_path,
    update_episode_state,
)
from pipeline.hud_renderer import render_hud_overlay_video
from pipeline.renderer import (
    _build_bgm_duck_volume_expr,
    _build_shot_audio_filter,
    _build_timeline_hud_samples,
    _check_cancelled,
    _pick_preset_for_shot,
    _probe_dims_and_audio,
    _probe_vcodec,
    _resolve_custom_hud_path,
    _run_ffmpeg,
    _two_pass_loudnorm,
    build_hdr_vf,
)
from pipeline.telemetry import parse_telemetry_file
from pipeline.velotrace_film import FILM_BGM_DUCK_DB, prepare_film_segment, resolve_film_intro, resolve_film_options


def pick_vertical_highlight_shots(
    shotlist: dict[str, Any],
    target_duration_sec: float = 25.0,
    shot_ids: list[str] | None = None,
    grid_sec: float = 0.8,
) -> list[dict[str, Any]]:
    """从横屏分镜单中智能挑选 4–6 个最燃高光镜，按叙事顺序裁剪为紧凑竖屏时间线。"""
    all_shots = list(shotlist.get("shots") or [])
    if not all_shots:
        raise ValueError("当前期次没有可用分镜，请先生成分镜单")

    if shot_ids:
        wanted = set(shot_ids)
        chosen = [copy.deepcopy(s) for s in all_shots if s.get("shot_id") in wanted]
        if not chosen:
            raise ValueError("指定的 shot_ids 在当前分镜单中均未找到")
    else:
        # 综合高潮分与全片起承转合位置精选 5 镜（优先高潮/压弯/落日/开场）
        scored: list[tuple[float, int, dict[str, Any]]] = []
        for idx, s in enumerate(all_shots):
            base = _score_climax_shot(s, idx, len(all_shots))
            if idx == 0:
                base += 30.0  # 适度保留清晰开场辨识度
            scored.append((base, idx, s))
        scored.sort(key=lambda x: -x[0])

        # 控制选中数量在 4-6 镜之间
        desired_count = max(3, min(len(all_shots), int(round(target_duration_sec / 4.8))))
        top_items = sorted(scored[:desired_count], key=lambda x: x[1])
        chosen = [copy.deepcopy(x[2]) for x in top_items]

    # 按强拍网格紧凑分配每镜时长（单镜 3.2s - 5.6s，总长贴近 target_duration_sec）
    grid = max(0.4, float(grid_sec or 0.8))
    per_target = max(2.4, min(6.4, target_duration_sec / max(1, len(chosen))))
    quant_dur = max(grid * 3.0, round(per_target / grid) * grid)

    out_shots: list[dict[str, Any]] = []
    for s in chosen:
        st = float(s.get("start_sec", 0.0))
        en = float(s.get("end_sec", st + 4.0))
        avail = max(1.6, en - st)
        use_d = min(avail, quant_dur)
        use_d = max(grid * 2.0, round(use_d / grid) * grid)
        if use_d > avail:
            use_d = avail
        # 从镜头中后段取最具动感的区间
        offset = max(0.0, (avail - use_d) * 0.35)
        s["start_sec"] = round(st + offset, 3)
        s["end_sec"] = round(st + offset + use_d, 3)
        s["speed"] = 1.0
        s["digital_nd"] = False
        s["transition_in"] = "beat_cut"
        out_shots.append(s)

    return out_shots


def _render_vertical_overlay_png(
    headline: str,
    subline: str,
    footer_text: str,
    width: int,
    height: int,
    out_png: Path,
    raw_dirs: list[Path] | None = None,
) -> Path:
    """绘制 9:16 电影宽幅竖屏专用极简透明文字包装层（顶部主副标题 + 底部极简数据/曲目签）。"""
    assert_not_raw_write(out_png, raw_dirs=raw_dirs)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    hud_cfg = load_hud_config()
    fonts_cfg = hud_cfg.get("fonts", {})

    def _font(sz: int, cjk: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        cands = (
            [fonts_cfg.get("cjk"), "/System/Library/Fonts/STHeiti Medium.ttc", fonts_cfg.get("fallback"), *system_font_candidates("cjk")]
            if cjk
            else [fonts_cfg.get("primary"), fonts_cfg.get("mono"), fonts_cfg.get("fallback"), *system_font_candidates("primary")]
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

    # 顶部安全区（y ≈ 21% 处，位于 16:9 主画幅上方留白黄金位置）
    f_head = _font(54, cjk=True)
    f_sub = _font(26, cjk=True)
    f_foot = _font(22, cjk=False)

    if headline.strip():
        hb = draw.textbbox((0, 0), headline.strip(), font=f_head)
        hw = hb[2] - hb[0]
        hx = (width - hw) // 2
        hy = int(height * 0.19)
        draw.text((hx + 2, hy + 2), headline.strip(), font=f_head, fill=(0, 0, 0, 150))
        draw.text((hx, hy), headline.strip(), font=f_head, fill=(255, 255, 255, 245))

        # 极细橙色装饰短线
        bar_w = min(220, max(96, hw // 3))
        by = hy + (hb[3] - hb[1]) + 22
        draw.rectangle([((width - bar_w) // 2, by), ((width + bar_w) // 2, by + 4)], fill=(249, 115, 22, 235))

        if subline.strip():
            sb = draw.textbbox((0, 0), subline.strip(), font=f_sub)
            sw = sb[2] - sb[0]
            sx = (width - sw) // 2
            sy = by + 22
            draw.text((sx + 1, sy + 1), subline.strip(), font=f_sub, fill=(0, 0, 0, 130))
            draw.text((sx, sy), subline.strip(), font=f_sub, fill=(226, 232, 240, 225))

    # 底部安全区（避开抖音/小红书底部 18% 交互遮挡区，放在 y ≈ 74%）
    if footer_text.strip():
        fb = draw.textbbox((0, 0), footer_text.strip(), font=f_foot)
        fw = fb[2] - fb[0]
        fx = (width - fw) // 2
        fy = int(height * 0.72)
        draw.text((fx + 1, fy + 1), footer_text.strip(), font=f_foot, fill=(0, 0, 0, 140))
        draw.text((fx, fy), footer_text.strip(), font=f_foot, fill=(210, 218, 228, 215))

    img.save(out_png, format="PNG")
    return out_png


def _compute_vertical_segment_fingerprint(
    src_path: Path,
    start_sec: float,
    n_frames: int,
    fps: int,
    out_w: int,
    out_h: int,
    layout: str,
    fc: str,
    af: str,
    has_audio: bool,
    vcodec: str,
    use_vt: bool,
    mute: bool = False,
    volume_db: float = 0.0,
) -> str:
    """计算 9:16 竖屏单镜切片 SHA-256 指纹（任一源文件、裁切时间、版式、HDR 调色或音频参数变化即失效）。"""
    st = src_path.stat()
    payload = {
        "schema": "vseg_cache_v2",
        "src": str(src_path.resolve()),
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "start_sec": round(start_sec, 4),
        "n_frames": int(n_frames),
        "fps": int(fps),
        "out_w": int(out_w),
        "out_h": int(out_h),
        "layout": layout,
        "fc": fc,
        "af": af if has_audio else "__null_audio__",
        "mute": bool(mute),
        "volume_db": round(float(volume_db or 0.0), 2),
        "vcodec": vcodec,
        "use_vt": bool(use_vt),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def vertical_layout_filter(layout: str, foreground: str, fg_h: int, fade_suffix: str = "") -> str:
    """主流程传已调色的前景滤镜，派生传已审成片的缩放滤镜。"""
    out_w, out_h = 1080, 1920
    if layout == "cinema_blur":
        # 主体清晰 1080x608 16:9 居中；画布外背景用同源缩放暗化柔焦作为宽银幕氛围底（绝不模糊主画面）
        return (
            f"[0:v]{foreground},split=2[fg_raw][bg_raw];"
            f"[bg_raw]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{out_h},gblur=sigma=28,eq=brightness=-0.22:saturation=0.82[bg];"
            f"[bg][fg_raw]overlay=(W-w)/2:(H-h)/2,setsar=1:1,format=yuv420p{fade_suffix}[vout]"
        )
    else:
        # 满屏中心 9:16 竖裁直出 1080x1920（先 HDR 调色再裁切）
        crop_w = int(round(fg_h * 9.0 / 16.0))
        crop_w -= crop_w % 2
        return (
            f"[0:v]{foreground},crop={crop_w}:{fg_h}:(iw-{crop_w})/2:0,"
            f"scale={out_w}:{out_h}:flags=lanczos,setsar=1:1,format=yuv420p{fade_suffix}[vout]"
        )


def render_vertical_highlight(
    episode_name: str,
    options: dict[str, Any] | None = None,
    progress_cb: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """从当前期次横屏分镜一键派生 1080x1920（9:16）竖屏高光切片 vertical-vN.mp4（支持增量缓存与调色后 9:16 透明 HUD）。"""
    t0 = time.time()
    _check_cancelled(episode_name)
    opts = dict(options or {})
    layout = str(opts.get("layout") or "cinema_blur")
    if layout not in ("cinema_blur", "crop_fill"):
        raise ValueError(f"竖屏 layout 仅支持 'cinema_blur' 或 'crop_fill'，收到：{layout!r}")

    target_dur = max(10.0, min(60.0, float(opts.get("target_duration_sec", 25.0) or 25.0)))
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name)
    raw_dir_path = Path(state.get("raw_dir") or (ep_dir / "00_raw" / "video"))
    raw_dirs = [raw_dir_path]

    shotlist, _ = load_shotlist(episode_name)
    if not isinstance(shotlist, dict) or not shotlist.get("shots"):
        raise ValueError("当前期次尚无分镜单，请先完成 Phase 1 分镜单编排")

    fps = int(shotlist.get("target_fps", 24) or 24)
    out_w, out_h = 1080, 1920
    # 开场来源选了 VeloTrace 实况时，竖屏同样按设置位置放实况（文件缺失直接报错，与横屏一致）
    film_path = resolve_film_intro(state, opts.get("intro_source") or state.get("intro_source"))
    film_position, film_keep_audio = resolve_film_options(state, opts) if film_path is not None else ("intro", False)
    beats = load_json(ep_dir / "01_analysis" / "beats.json", default={}) or {}
    grid = float(beats.get("strong_beat_interval_sec") or (shotlist.get("bgm") or {}).get("strong_beat_interval_sec") or 0.8)

    # 确定 9:16 HUD 开关与硬红线同步核验（调色后叠加）
    use_hud = bool(opts.get("use_hud") if opts.get("use_hud") is not None else state.get("use_hud", False))
    hud_style = str(opts.get("hud_style") or state.get("hud_style") or "vertical_pill")
    hud_scale = (
        float(opts["hud_scale"])
        if opts.get("hud_scale") is not None and opts.get("hud_scale") != ""
        else (float(state["hud_scale"]) if state.get("hud_scale") is not None else None)
    )
    hud_opacity = (
        float(opts["hud_opacity"])
        if opts.get("hud_opacity") is not None and opts.get("hud_opacity") != ""
        else (float(state["hud_opacity"]) if state.get("hud_opacity") is not None else None)
    )
    disable_bgm = bool(
        opts["disable_bgm"]
        if opts.get("disable_bgm") is not None
        else state.get("disable_bgm", False)
    )
    custom_hud_path = _resolve_custom_hud_path(opts.get("custom_hud_mov") or state.get("custom_hud_mov"), ep_dir)
    custom_hud_used = bool(use_hud and custom_hud_path is not None)
    hud_offset_sec: float | None = None
    telemetry_points: list[dict[str, Any]] = []
    if use_hud and not custom_hud_used:
        sync_info = load_json(ep_dir / "01_analysis" / "hud_sync_verified.json", default=None)
        if not isinstance(sync_info, dict) or not sync_info.get("verified") or len(sync_info.get("events", [])) < 2:
            raise ValueError(
                "红线拦截：竖屏启用 HUD 叠层前必须先通过 >=2 个视觉物理事件点完成时间同步核验（hud_sync_verified.json）"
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
            raise FileNotFoundError("竖屏启用 HUD 但未找到遥测轨迹点文件")

    emit_progress(progress_cb, 8, "智能精选高光镜头并编排 9:16 紧凑节奏...")
    selected_shots = pick_vertical_highlight_shots(
        shotlist,
        target_duration_sec=target_dur,
        shot_ids=opts.get("shot_ids") or None,
        grid_sec=grid,
    )

    export_dir = ep_dir / "03_export"
    export_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = reserve_export_path(ep_dir, "vertical", raw_dirs=raw_dirs)
    stem_tag = out_mp4.stem.replace("-", "_")
    work_dir = ep_dir / "02_work" / f"segments_{stem_tag}"
    assert_not_raw_write(work_dir, raw_dirs=raw_dirs)
    work_dir.mkdir(parents=True, exist_ok=True)

    use_cache = bool(opts.get("use_cache", True))
    cache_dir = ep_dir / "02_work" / "segment_cache"
    if use_cache:
        assert_not_raw_write(cache_dir, raw_dirs=raw_dirs)
        cache_dir.mkdir(parents=True, exist_ok=True)
    cache_hits = 0
    cache_misses = 0

    color_data = load_color_presets()
    presets_map = color_data.get("presets", {})
    default_daylight = str(opts.get("color_preset") or color_data.get("default_preset") or "safa_hdr_daylight")
    default_golden = str(opts.get("golden_preset") or "safa_hdr_golden_hour")
    audio_cfg = load_audio_profiles()
    audio_master = audio_cfg.get("master", {})
    audio_groups = audio_cfg.get("groups", {})

    env = detect_environment()
    hw_encoders = env.get("ffmpeg", {}).get("hw_encoders", [])
    hw_enc = preferred_h264_hw_encoder(hw_encoders)
    use_vt = hw_enc is not None
    vcodec = hw_enc if use_vt else "libx264"
    enc_seg = h264_hw_args(vcodec, "18M") if use_vt else ["-c:v", "libx264", "-preset", "fast", "-crf", "16"]
    enc_final = h264_hw_args(vcodec, "14M") if use_vt else ["-c:v", "libx264", "-preset", "medium", "-b:v", "14M"]

    media_inv = load_json(ep_dir / "01_analysis" / "media_inventory.json", default=None)
    clip_lookup: dict[str, dict[str, Any]] = {}
    if isinstance(media_inv, dict):
        for c in media_inv.get("clips", []):
            clip_lookup[str(c.get("filename", ""))] = c
            if c.get("rel_path"):
                clip_lookup[str(c.get("rel_path"))] = c
            clip_lookup[str(c.get("id", ""))] = c

    # VeloTrace 实况：只缩放补边到 1080x1920（竖屏实况铺满，横屏实况上下补黑边）；竖屏全硬切拼接，
    # 实况与相邻镜头之间经黑场衔接：开场实况结尾淡出，片尾实况开头淡入、结尾淡出。
    film_seg: Path | None = None
    film_dur = 0.0
    film_has_audio = False
    film_cache_hit = False
    if film_path is not None:
        _check_cancelled(episode_name)
        emit_progress(progress_cb, 10, f"规格化竖屏 VeloTrace 实况{'开场' if film_position == 'intro' else '片尾'}...")

        def _run_film_cmd(cmd: list[str]) -> None:
            _run_ffmpeg(cmd, "竖屏 VeloTrace 实况规格化失败", episode_name=episode_name)

        film_seg, film_dur, film_cache_hit, film_has_audio = prepare_film_segment(
            film_path,
            cache_dir=cache_dir if use_cache else None,
            fallback_path=work_dir / f"velotrace_film_{film_position}.mp4",
            out_w=out_w,
            out_h=out_h,
            fps=fps,
            fade_in=film_position == "outro",
            fade_out=True,
            keep_audio=film_keep_audio,
            enc_args=enc_seg,
            raw_dirs=raw_dirs,
            run=_run_film_cmd,
        )

    # Step 1: 逐镜 HDR 调色 + 竖屏构图切片（支持 SHA-256 增量指纹缓存）
    seg_files: list[Path] = []
    total_frames = 0
    timeline_cursor = 0.0
    film_frames = int(round(film_dur * fps))
    film_window: tuple[float, float] | None = None
    if film_seg is not None and film_position == "intro":
        seg_files.append(film_seg)
        total_frames += film_frames
        timeline_cursor = film_frames / float(fps)
        film_window = (0.0, timeline_cursor)

    for idx, shot in enumerate(selected_shots):
        _check_cancelled(episode_name)
        shot_label = str(shot.get("shot_id", f"V{idx + 1:02d}"))

        cinfo = clip_lookup.get(str(shot.get("filename", ""))) or clip_lookup.get(str(shot.get("clip_id", ""))) or {}
        src_path = Path(cinfo["abs_path"]) if cinfo.get("abs_path") else (raw_dir_path / str(shot.get("filename", "")))
        if not src_path.is_file():
            raise FileNotFoundError(f"竖屏镜头 {shot_label} 源文件不存在：{src_path}")

        src_w = int(cinfo.get("width") or 0)
        src_h = int(cinfo.get("height") or 0)
        has_audio = bool(cinfo.get("acodec")) if cinfo else True
        if src_w <= 0 or src_h <= 0:
            src_w, src_h, has_audio = _probe_dims_and_audio(src_path)

        start_sec = float(shot.get("start_sec", 0.0))
        dur_req = max(1.6, float(shot.get("end_sec", start_sec + 4.0)) - start_sec)
        n_frames = max(fps, int(round(dur_req * fps)))
        dur_sec = n_frames / float(fps)
        total_frames += n_frames

        shot["timeline_in_sec"] = round(timeline_cursor, 4)
        shot["timeline_out_sec"] = round(timeline_cursor + dur_sec, 4)
        shot["out_dur_sec"] = round(dur_sec, 6)
        shot["n_frames"] = n_frames
        timeline_cursor += dur_sec

        _, preset_dict = _pick_preset_for_shot(shot, presets_map, default_daylight, default_golden)
        # 主画面严格调用 build_hdr_vf（零假 ND 模糊）
        fg_w, fg_h = (1080, 608) if layout == "cinema_blur" else (1920, 1080)
        hdr_vf = build_hdr_vf(preset_dict, src_w, src_h, fg_w, fg_h, fps)

        af, shot_muted, shot_vol_db = _build_shot_audio_filter(
            shot,
            audio_groups,
            dur_sec,
            default_hp=260,
            default_lp=12000,
            default_amb_db=-13.0,
        )

        fade_suffix = ""
        if idx == 0:
            fade_suffix += ",fade=t=in:st=0:d=0.35"
        if idx == len(selected_shots) - 1:
            fade_suffix += f",fade=t=out:st={max(0.0, dur_sec - 0.5):.3f}:d=0.50"

        fc = vertical_layout_filter(layout, hdr_vf, fg_h, fade_suffix)

        fp_hash = _compute_vertical_segment_fingerprint(
            src_path=src_path,
            start_sec=start_sec,
            n_frames=n_frames,
            fps=fps,
            out_w=out_w,
            out_h=out_h,
            layout=layout,
            fc=fc,
            af=af,
            has_audio=has_audio,
            vcodec=vcodec,
            use_vt=use_vt,
            mute=shot_muted,
            volume_db=shot_vol_db,
        )
        cached_path = cache_dir / f"vseg_{fp_hash}.mp4"

        if use_cache and cached_path.is_file() and cached_path.stat().st_size > 1024:
            cache_hits += 1
            seg_path = cached_path
            emit_progress(
                progress_cb,
                12 + int(50 * (idx + 1) / max(1, len(selected_shots))),
                f"⚡ 复用竖屏缓存 {idx + 1}/{len(selected_shots)}: {shot_label}（已命中 {cache_hits} 镜）",
            )
        else:
            cache_misses += 1
            emit_progress(
                progress_cb,
                12 + int(50 * idx / max(1, len(selected_shots))),
                f"渲染竖屏高光段 {idx + 1}/{len(selected_shots)}: {shot_label} ({layout})",
            )
            target_path = cached_path if use_cache else (work_dir / f"vseg_{idx + 1:02d}_{shot_label}.mp4")
            tmp_target = target_path.with_name(f".tmp_{target_path.name}")
            assert_not_raw_write(tmp_target, raw_dirs=raw_dirs)

            if has_audio:
                cmd = [
                    FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", f"{start_sec:.3f}", "-i", str(src_path),
                    "-filter_complex", fc,
                    "-map", "[vout]", "-map", "0:a:0",
                    "-frames:v", str(n_frames),
                    "-af", af,
                    "-video_track_timescale", str(fps * 1000),
                    *enc_seg, "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2",
                    str(tmp_target),
                ]
            else:
                cmd = [
                    FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", f"{start_sec:.3f}", "-i", str(src_path),
                    "-f", "lavfi", "-t", f"{dur_sec:.6f}", "-i", "anullsrc=r=48000:cl=stereo",
                    "-filter_complex", fc,
                    "-map", "[vout]", "-map", "1:a:0",
                    "-frames:v", str(n_frames),
                    "-video_track_timescale", str(fps * 1000),
                    *enc_seg, "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2",
                    str(tmp_target),
                ]
            _run_ffmpeg(cmd, f"竖屏切片 {shot_label} 失败", episode_name=episode_name)
            tmp_target.replace(target_path)
            seg_path = target_path
        seg_files.append(seg_path)

    if film_seg is not None and film_position == "outro":
        seg_files.append(film_seg)
        film_window = (total_frames / float(fps), (total_frames + film_frames) / float(fps))
        total_frames += film_frames

    total_dur = round(total_frames / float(fps), 3)

    # Step 2: 拼接视频 + 提取环境音
    _check_cancelled(episode_name)
    emit_progress(progress_cb, 68, "拼接竖屏时间线并匹配 BGM Drop 燃点段落...")
    list_txt = work_dir / "concat_vertical.txt"
    list_txt.write_text("\n".join(f"file '{p.resolve().as_posix()}'" for p in seg_files) + "\n", encoding="utf-8")
    video_concat = work_dir / "vertical_concat.mp4"
    _run_ffmpeg(
        [FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(list_txt), "-c", "copy", str(video_concat)],
        "竖屏片段拼接失败",
        episode_name=episode_name,
    )

    ambient_wav = work_dir / "ambient_v.wav"
    _run_ffmpeg(
        [FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error", "-i", str(video_concat), "-vn", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(ambient_wav)],
        "竖屏环境音提取失败",
        episode_name=episode_name,
    )

    # Step 3: BGM 自动定位 Drop 前 2 拍切入（或尊重显式 bgm_start_sec），关闭 BGM 时仅保留原声 + 两遍 loudnorm
    _check_cancelled(episode_name)
    bgm_meta = shotlist.get("bgm") or {}
    bgm_file_path: Path | None = None
    if not disable_bgm and bgm_meta.get("file"):
        cand = Path(str(bgm_meta["file"]))
        if cand.is_file():
            bgm_file_path = cand
        elif (BGM_DIR / cand.name).is_file():
            bgm_file_path = BGM_DIR / cand.name

    bgm_start_used = 0.0
    mix_raw_wav = work_dir / "mix_v_raw.wav"
    if not disable_bgm and bgm_file_path and bgm_file_path.is_file():
        explicit_bgm_start = (
            opts.get("bgm_start_sec")
            if opts.get("bgm_start_sec") not in (None, "")
            else state.get("bgm_start_sec")
        )
        if explicit_bgm_start is not None and str(explicit_bgm_start).strip() != "":
            bgm_start_used = max(0.0, round(float(explicit_bgm_start), 3))
        else:
            sections = beats.get("sections") or _derive_bgm_sections(
                beats.get("rms_1s_db") or [],
                beats.get("drop_points") or [],
                float(beats.get("phase_sec", 0.0) or 0.0),
                grid,
                float(beats.get("duration_sec", 120.0) or 120.0),
            )
            p_drop = float(sections.get("primary_drop_sec", 13.6))
            # 从 Drop 前 2 个强拍切入，开场 1.6s 铺垫即刻爆发
            bgm_start_used = max(0.0, round(p_drop - 2.0 * grid, 3))
        bgm_base_db = float(audio_master.get("bgm_base_db", -2.2))
        # 保留实况原声时与横屏一致：实况段的配乐按 FILM_BGM_DUCK_DB 闪避；否则保持原来的恒定音量
        duck_windows = (
            [(film_window[0], film_window[1], FILM_BGM_DUCK_DB)] if (film_window and film_has_audio) else []
        )
        bgm_vol_expr = _build_bgm_duck_volume_expr([], audio_groups, bgm_base_db, extra_windows=duck_windows)
        fade_out_s = min(2.2, max(0.6, total_dur * 0.15))

        bgm_fc = (
            f"[1:a]atrim=start={bgm_start_used:.3f}:duration={total_dur:.4f},asetpts=PTS-STARTPTS,"
            f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"volume='{bgm_vol_expr}':eval=frame,afade=t=in:st=0:d=0.35,"
            f"afade=t=out:st={max(0.0, total_dur - fade_out_s):.3f}:d={fade_out_s:.3f}[bgm];"
            f"[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[amb];"
            f"[amb][bgm]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,atrim=0:{total_dur:.4f}[mix]"
        )
        _run_ffmpeg(
            [
                FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(ambient_wav), "-i", str(bgm_file_path),
                "-filter_complex", bgm_fc, "-map", "[mix]",
                "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(mix_raw_wav),
            ],
            "竖屏 BGM 混音失败",
            episode_name=episode_name,
        )
    else:
        mix_raw_wav = ambient_wav

    emit_progress(progress_cb, 80, "执行两遍 EBU R128 响度归一与极简竖屏包装合成...")
    mix_norm_m4a = work_dir / "mix_v_norm.m4a"
    loudnorm_measured = _two_pass_loudnorm(
        mix_raw_wav,
        mix_norm_m4a,
        target_lufs=float(audio_master.get("target_lufs", -14.0)),
        target_tp=float(audio_master.get("target_tp", -1.2)),
        target_lra=float(audio_master.get("target_lra", 7.0)),
        raw_dirs=raw_dirs,
        episode_name=episode_name,
    )

    # 可选 9:16 透明 HUD 渲染（严格在 HDR 调色之后合成）
    _check_cancelled(episode_name)
    hud_mov: Path | None = None
    if use_hud:
        if custom_hud_used and custom_hud_path is not None:
            emit_progress(progress_cb, 86, f"加载外部透明 HUD 叠层（调色后叠加）：{custom_hud_path.name}...")
            hud_mov = custom_hud_path
        else:
            emit_progress(progress_cb, 86, f"渲染 9:16 透明 HUD 叠层 ({hud_style}，调色后叠加)...")
            tl_samples = _build_timeline_hud_samples(
                selected_shots,
                total_dur,
                telemetry_points,
                clip_lookup,
                float(hud_offset_sec or 0.0),
                hud_fps=4,
            )
            hud_mov = ep_dir / "02_work" / "hud_overlay" / f"hud_{stem_tag}.mov"
            render_hud_overlay_video(
                episode_name=episode_name,
                telemetry_points=telemetry_points,
                timeline_samples=tl_samples,
                width=out_w,
                height=out_h,
                fps=fps,
                out_mov=hud_mov,
                hud_config=load_hud_config(),
                hud_style=hud_style,
                hud_scale=hud_scale,
                hud_opacity=hud_opacity,
            )

    # Step 4: cinema_blur 叠极简顶部/底部文字包装 + 可选 1080x1920 透明 HUD 叠层并最终封装
    _check_cancelled(episode_name)
    headline = str(opts.get("headline") or "").strip()
    subline = str(opts.get("subline") or "").strip()
    if layout == "cinema_blur" and not headline:
        headline = episode_name.replace("_", " ")
    if layout == "cinema_blur" and not subline:
        camera_label = detect_camera_label(media_inv)
        cam_prefix = camera_label.upper() if camera_label else "CYCLING HIGHLIGHT"
        subline = f"{cam_prefix} · {fps}FPS HDR · 1.0x 原速"
    footer_text = (
        f"BGM: {bgm_meta.get('track', 'VeloCut Ride')} · {bgm_meta.get('license', 'CC')}"
        if (not disable_bgm and bgm_meta.get("track"))
        else "VELOCUT · CYCLING HIGHLIGHT"
    )

    overlay_png: Path | None = None
    if layout == "cinema_blur" and (headline or footer_text):
        overlay_png = _render_vertical_overlay_png(
            headline=headline,
            subline=subline,
            footer_text=footer_text,
            width=out_w,
            height=out_h,
            out_png=work_dir / "vertical_overlay.png",
            raw_dirs=raw_dirs,
        )

    assert_not_raw_write(out_mp4, raw_dirs=raw_dirs)
    final_inputs: list[str] = ["-i", str(video_concat)]
    ov_fc: list[str] = []
    cur_v = "0:v"
    next_in = 1

    if overlay_png and overlay_png.is_file():
        final_inputs.extend(["-loop", "1", "-t", f"{total_dur:.4f}", "-i", str(overlay_png)])
        # VeloTrace 实况自带标题与仪表，文字包装层在实况段不叠
        txt_enable = (
            f":enable='not(between(t,{film_window[0]:.4f},{film_window[1]:.4f}))'" if film_window else ""
        )
        ov_fc.append(f"[{cur_v}][{next_in}:v]overlay=0:0:shortest=1:format=auto{txt_enable}[v_txt]")
        cur_v = "v_txt"
        next_in += 1

    if hud_mov and hud_mov.is_file():
        if hud_mov.suffix.lower() == ".webm":
            hud_vc = _probe_vcodec(hud_mov)
            if hud_vc == "vp9":
                final_inputs.extend(["-c:v", "libvpx-vp9"])
            elif hud_vc == "vp8":
                final_inputs.extend(["-c:v", "libvpx"])
        final_inputs.extend(["-i", str(hud_mov)])
        if custom_hud_used:
            ov_fc.append(f"[{next_in}:v]scale={out_w}:{out_h}:flags=lanczos,format=rgba[vhud_ext]")
            ov_fc.append(f"[{cur_v}][vhud_ext]overlay=0:0:shortest=1:format=auto[v_hud]")
        else:
            ov_fc.append(f"[{cur_v}][{next_in}:v]overlay=0:0:shortest=1:format=auto[v_hud]")
        cur_v = "v_hud"
        next_in += 1

    final_inputs.extend(["-i", str(mix_norm_m4a)])
    a_idx = next_in

    mux_cmd = [FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error", *final_inputs]
    if ov_fc:
        mux_cmd.extend(["-filter_complex", ";".join(ov_fc), "-map", f"[{cur_v}]"])
    else:
        mux_cmd.extend(["-map", "0:v:0"])
    mux_cmd.extend(
        [
            "-map", f"{a_idx}:a:0",
            *enc_final, "-pix_fmt", "yuv420p",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
            "-c:a", "copy", "-movflags", "+faststart", "-shortest",
            str(out_mp4),
        ]
    )
    _run_ffmpeg(mux_cmd, f"竖屏成片封装 {out_mp4.name} 失败", episode_name=episode_name)

    size_mb = round(out_mp4.stat().st_size / (1024 * 1024), 2)
    elapsed_sec = round(time.time() - t0, 2)
    shot_id_list = [s.get("shot_id") for s in selected_shots]
    cache_stats = {
        "enabled": use_cache,
        "hits": cache_hits,
        "misses": cache_misses,
        "total": len(selected_shots),
        "hit_ratio_pct": round((cache_hits / max(1, len(selected_shots))) * 100.0, 1),
        "elapsed_sec": elapsed_sec,
    }
    # 与 renderer.py 保持一致：始终记录成片配乐来源，并在 vertical_sprint 主流程预览/终版中按 PR #2 机制更新闸门 2 / 终版状态
    render_mode = str(opts.get("render_mode") or "").strip().lower()
    skip_gate_update = bool(opts.get("skip_gate_update", False))
    is_main_vertical_preview = not skip_gate_update and (
        render_mode == "preview"
        or (state.get("video_mode") == "vertical_sprint" and render_mode not in ("final", "vertical"))
    )
    is_main_vertical_final = not skip_gate_update and render_mode == "final"

    def _record_export(latest: dict[str, Any]) -> None:
        record_export_music(latest, out_mp4.name, bgm_file_path, bgm_meta)
        # 竖屏时间线已包含实况片头的偏移，不能再次沿用横屏的 Drop 锁定结果。
        vertical_plan = {"shots": selected_shots, "target_fps": fps, "bgm": bgm_meta}
        record_export_plan(latest, out_mp4.name, vertical_plan, beats if bgm_file_path else {}, bgm_start_used, 0.0)
        if is_main_vertical_preview:
            latest["last_render_cache_stats"] = {
                **cache_stats,
                "export_filename": out_mp4.name,
                "mode": "preview",
            }
            latest["preview_file"] = out_mp4.name
            record_preview_ready(latest, out_mp4.name)
        elif is_main_vertical_final:
            latest["last_render_cache_stats"] = {
                **cache_stats,
                "export_filename": out_mp4.name,
                "mode": "final",
            }
            latest["final_status"] = "pending_user_acceptance"
            latest["latest_final"] = out_mp4.name

    update_episode_state(episode_name, _record_export)
    hud_log_desc = "关闭"
    if use_hud:
        if custom_hud_used and custom_hud_path is not None:
            hud_log_desc = f"已叠加外部透明 HUD 叠层 {safe_rel_path(custom_hud_path)}（调色后叠加）"
        else:
            hud_log_desc = f"已叠加 {hud_style}（调色后，offset={hud_offset_sec}s）"

    film_log_line = (
        f"- **VeloTrace 实况**：{'开场' if film_position == 'intro' else '片尾'} `{film_dur:.1f}s`"
        f"（{'保留原声' if film_has_audio else '静音'}，缓存{'复用' if film_cache_hit else '新编'}）\n"
        if film_seg is not None
        else ""
    )

    bgm_log_desc = (
        "纯破风无 BGM 模式（仅保留原声并已两遍 EBU R128 归一）"
        if disable_bgm
        else f"从 `{bgm_start_used:.2f}s` 起播，已两遍 EBU R128 归一"
    )
    append_production_log(
        episode_name,
        f"竖屏 9:16 高光派生 `{out_mp4.name}`",
        (
            f"- **产物路径**：`{safe_rel_path(out_mp4)}`（`{size_mb} MB`，耗时 `{elapsed_sec}s`）\n"
            f"- **版式规格**：`1080x1920 (9:16)` · `{layout}` · `{fps}fps` · 全 `1.0x` 原速（零假 ND）\n"
            f"- **增量缓存**：`{'开启' if use_cache else '关闭'}`（命中 `{cache_hits}/{len(selected_shots)}` 镜，`{cache_stats['hit_ratio_pct']}%`）\n"
            f"- **HUD 叠层**：`{hud_log_desc}`\n"
            f"{film_log_line}"
            f"- **精选镜头**：`{', '.join(str(x) for x in shot_id_list)}`（总时长 `{total_dur:.2f}s`）\n"
            f"- **音频策略**：{bgm_log_desc}\n"
            f"- **当前验收状态**：`待用户审看竖屏成片`"
        ),
    )

    emit_progress(
        progress_cb,
        100,
        f"竖屏高光 {out_mp4.name} 渲染完成（缓存命中 {cache_hits}/{len(selected_shots)}，{size_mb} MB，耗时 {elapsed_sec}s）",
    )
    return {
        "filename": out_mp4.name,
        "export_filename": out_mp4.name,
        "abs_path": str(out_mp4.resolve()),
        "rel_path": safe_rel_path(out_mp4),
        "mode": "vertical",
        "layout": layout,
        "width": out_w,
        "height": out_h,
        "fps": fps,
        "duration_sec": total_dur,
        "size_mb": size_mb,
        "elapsed_sec": elapsed_sec,
        "selected_shots": shot_id_list,
        "disable_bgm": disable_bgm,
        "bgm_start_sec": bgm_start_used,
        "use_hud": use_hud,
        "hud_style": hud_style if use_hud else None,
        "hud_scale": hud_scale,
        "hud_opacity": hud_opacity,
        "hud_offset_sec": hud_offset_sec,
        "custom_hud_mov": safe_rel_path(custom_hud_path) if (custom_hud_used and custom_hud_path is not None) else None,
        "cache_stats": cache_stats,
        "loudnorm_measured": loudnorm_measured,
        "velotrace_film_position": film_position if film_seg is not None else None,
        "velotrace_film_keep_audio": bool(film_seg is not None and film_keep_audio),
    }
