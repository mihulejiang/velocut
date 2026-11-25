"""横屏 16:9 骑行期次一键派生 9:16 竖屏高光切片引擎（适配抖音 / 小红书 / 视频号 / Reels）。

遵守全部红线：
- 原片绝对只读；
- 严格递增版本命名 vertical-v1.mp4 / vertical-v2.mp4，绝不覆盖历史成片；
- 全片 1.0x 原速、零后期假 ND 模糊、通透 HDR 调色与两遍 EBU R128 响度归一；
- 支持 cinema_blur（居中完整保留 16:9 公路超广角 + 上下电影柔焦衬底 + 极简标题/数据签）与 crop_fill（满屏中心 9:16 竖裁）。
"""

from __future__ import annotations

import copy
import time
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageFont

from pipeline.beat_sync import _derive_bgm_sections, _score_climax_shot
from pipeline.config import (
    BGM_DIR,
    FFMPEG_BIN,
    assert_not_raw_write,
    detect_environment,
    emit_progress,
    load_audio_profiles,
    load_color_presets,
    load_hud_config,
    load_json,
    next_version_path,
    safe_rel_path,
)
from pipeline.episode_store import append_production_log, get_episode_dir, get_episode_state, load_shotlist
from pipeline.renderer import (
    _pick_preset_for_shot,
    _probe_dims_and_audio,
    _run_ffmpeg,
    _two_pass_loudnorm,
    build_hdr_vf,
)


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
            [fonts_cfg.get("cjk"), "/System/Library/Fonts/STHeiti Medium.ttc", fonts_cfg.get("fallback")]
            if cjk
            else [fonts_cfg.get("primary"), fonts_cfg.get("mono"), fonts_cfg.get("fallback")]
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


def render_vertical_highlight(
    episode_name: str,
    options: dict[str, Any] | None = None,
    progress_cb: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """从当前期次横屏分镜一键派生 1080x1920（9:16）竖屏高光切片 vertical-vN.mp4。"""
    t0 = time.time()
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
    beats = load_json(ep_dir / "01_analysis" / "beats.json", default={}) or {}
    grid = float(beats.get("strong_beat_interval_sec") or (shotlist.get("bgm") or {}).get("strong_beat_interval_sec") or 0.8)

    emit_progress(progress_cb, 8, "智能精选高光镜头并编排 9:16 紧凑节奏...")
    selected_shots = pick_vertical_highlight_shots(
        shotlist,
        target_duration_sec=target_dur,
        shot_ids=opts.get("shot_ids") or None,
        grid_sec=grid,
    )

    export_dir = ep_dir / "03_export"
    export_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = next_version_path(export_dir, "vertical", ".mp4")
    stem_tag = out_mp4.stem.replace("-", "_")
    work_dir = ep_dir / "02_work" / f"segments_{stem_tag}"
    assert_not_raw_write(work_dir, raw_dirs=raw_dirs)
    work_dir.mkdir(parents=True, exist_ok=True)

    color_data = load_color_presets()
    presets_map = color_data.get("presets", {})
    default_daylight = str(opts.get("color_preset") or color_data.get("default_preset") or "safa_hdr_daylight")
    default_golden = str(opts.get("golden_preset") or "safa_hdr_golden_hour")
    audio_cfg = load_audio_profiles()
    audio_master = audio_cfg.get("master", {})
    audio_groups = audio_cfg.get("groups", {})

    env = detect_environment()
    hw_encoders = env.get("ffmpeg", {}).get("hw_encoders", [])
    use_vt = "h264_videotoolbox" in hw_encoders
    vcodec = "h264_videotoolbox" if use_vt else "libx264"
    enc_seg = ["-c:v", vcodec, "-b:v", "18M", "-profile:v", "high"] if use_vt else ["-c:v", "libx264", "-preset", "fast", "-crf", "16"]
    enc_final = ["-c:v", vcodec, "-b:v", "14M", "-profile:v", "high"] if use_vt else ["-c:v", "libx264", "-preset", "medium", "-b:v", "14M"]

    media_inv = load_json(ep_dir / "01_analysis" / "media_inventory.json", default=None)
    clip_lookup: dict[str, dict[str, Any]] = {}
    if isinstance(media_inv, dict):
        for c in media_inv.get("clips", []):
            clip_lookup[str(c.get("filename", ""))] = c
            clip_lookup[str(c.get("id", ""))] = c

    # Step 1: 逐镜 HDR 调色 + 竖屏构图切片
    seg_files: list[Path] = []
    total_frames = 0

    for idx, shot in enumerate(selected_shots):
        shot_label = str(shot.get("shot_id", f"V{idx + 1:02d}"))
        emit_progress(
            progress_cb,
            12 + int(50 * idx / max(1, len(selected_shots))),
            f"渲染竖屏高光段 {idx + 1}/{len(selected_shots)}: {shot_label} ({layout})",
        )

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

        _, preset_dict = _pick_preset_for_shot(shot, presets_map, default_daylight, default_golden)
        # 主画面严格调用 build_hdr_vf（零假 ND 模糊）
        fg_w, fg_h = (1080, 608) if layout == "cinema_blur" else (1920, 1080)
        hdr_vf = build_hdr_vf(preset_dict, src_w, src_h, fg_w, fg_h, fps)

        ag_name = str(shot.get("audio_group") or "wind")
        ag = audio_groups.get(ag_name) or audio_groups.get("wind") or {"highpass_hz": 260, "lowpass_hz": 12000, "ambient_gain_db": -13.0}
        af = (
            f"atrim=0:{dur_sec:.6f},asetpts=PTS-STARTPTS,"
            f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"highpass=f={int(ag.get('highpass_hz', 260))},lowpass=f={int(ag.get('lowpass_hz', 12000))},"
            f"volume={float(ag.get('ambient_gain_db', -13.0)):.2f}dB,"
            f"apad=whole_dur={dur_sec:.6f},atrim=0:{dur_sec:.6f}"
        )

        fade_suffix = ""
        if idx == 0:
            fade_suffix += ",fade=t=in:st=0:d=0.35"
        if idx == len(selected_shots) - 1:
            fade_suffix += f",fade=t=out:st={max(0.0, dur_sec - 0.5):.3f}:d=0.50"

        if layout == "cinema_blur":
            # 主体清晰 1080x608 16:9 居中；画布外背景用同源缩放暗化柔焦作为宽银幕氛围底（绝不模糊主画面）
            fc = (
                f"[0:v]{hdr_vf},split=2[fg_raw][bg_raw];"
                f"[bg_raw]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
                f"crop={out_w}:{out_h},gblur=sigma=28,eq=brightness=-0.22:saturation=0.82[bg];"
                f"[bg][fg_raw]overlay=(W-w)/2:(H-h)/2,setsar=1:1,format=yuv420p{fade_suffix}[vout]"
            )
        else:
            # 满屏中心 9:16 竖裁直出 1080x1920（先 HDR 调色再裁切）
            crop_w = int(round(fg_h * 9.0 / 16.0))
            crop_w -= crop_w % 2
            fc = (
                f"[0:v]{hdr_vf},crop={crop_w}:{fg_h}:(iw-{crop_w})/2:0,"
                f"scale={out_w}:{out_h}:flags=lanczos,setsar=1:1,format=yuv420p{fade_suffix}[vout]"
            )

        seg_path = work_dir / f"vseg_{idx + 1:02d}_{shot_label}.mp4"
        assert_not_raw_write(seg_path, raw_dirs=raw_dirs)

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
                str(seg_path),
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
                str(seg_path),
            ]
        _run_ffmpeg(cmd, f"竖屏切片 {shot_label} 失败")
        seg_files.append(seg_path)

    total_dur = round(total_frames / float(fps), 3)

    # Step 2: 拼接视频 + 提取环境音
    emit_progress(progress_cb, 68, "拼接竖屏时间线并匹配 BGM Drop 燃点段落...")
    list_txt = work_dir / "concat_vertical.txt"
    list_txt.write_text("\n".join(f"file '{p.resolve().as_posix()}'" for p in seg_files) + "\n", encoding="utf-8")
    video_concat = work_dir / "vertical_concat.mp4"
    _run_ffmpeg(
        [FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(list_txt), "-c", "copy", str(video_concat)],
        "竖屏片段拼接失败",
    )

    ambient_wav = work_dir / "ambient_v.wav"
    _run_ffmpeg(
        [FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error", "-i", str(video_concat), "-vn", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(ambient_wav)],
        "竖屏环境音提取失败",
    )

    # Step 3: BGM 自动定位 Drop 前 2 拍切入，开场即高燃 + 两遍 loudnorm
    bgm_meta = shotlist.get("bgm") or {}
    bgm_file_path: Path | None = None
    if bgm_meta.get("file"):
        cand = Path(str(bgm_meta["file"]))
        if cand.is_file():
            bgm_file_path = cand
        elif (BGM_DIR / cand.name).is_file():
            bgm_file_path = BGM_DIR / cand.name

    bgm_start_used = 0.0
    mix_raw_wav = work_dir / "mix_v_raw.wav"
    if bgm_file_path and bgm_file_path.is_file():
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
        base_lin = 10.0 ** (bgm_base_db / 20.0)
        fade_out_s = min(2.2, max(0.6, total_dur * 0.15))

        bgm_fc = (
            f"[1:a]atrim=start={bgm_start_used:.3f}:duration={total_dur:.4f},asetpts=PTS-STARTPTS,"
            f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"volume={base_lin:.6f},afade=t=in:st=0:d=0.35,"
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
        )
    else:
        mix_raw_wav = ambient_wav

    emit_progress(progress_cb, 82, "执行两遍 EBU R128 响度归一与极简竖屏包装合成...")
    mix_norm_m4a = work_dir / "mix_v_norm.m4a"
    loudnorm_measured = _two_pass_loudnorm(
        mix_raw_wav,
        mix_norm_m4a,
        target_lufs=float(audio_master.get("target_lufs", -14.0)),
        target_tp=float(audio_master.get("target_tp", -1.2)),
        target_lra=float(audio_master.get("target_lra", 7.0)),
        raw_dirs=raw_dirs,
    )

    # Step 4: cinema_blur 叠极简顶部/底部文字包装并最终封装
    headline = str(opts.get("headline") or "").strip()
    subline = str(opts.get("subline") or "").strip()
    if layout == "cinema_blur" and not headline:
        headline = episode_name.replace("_", " ")
    if layout == "cinema_blur" and not subline:
        subline = f"INSTA360 GO ULTRA · {fps}FPS HDR · 1.0x 原速"
    footer_text = f"BGM: {bgm_meta.get('track', 'SAFA Ride')} · {bgm_meta.get('license', 'CC')}" if bgm_meta.get("track") else "SAFA STUDIO · CYCLING HIGHLIGHT"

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
    if overlay_png and overlay_png.is_file():
        _run_ffmpeg(
            [
                FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(video_concat),
                "-loop", "1", "-t", f"{total_dur:.4f}", "-i", str(overlay_png),
                "-i", str(mix_norm_m4a),
                "-filter_complex", "[0:v][1:v]overlay=0:0:shortest=1:format=auto[vfin]",
                "-map", "[vfin]", "-map", "2:a:0",
                *enc_final, "-pix_fmt", "yuv420p",
                "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                "-c:a", "copy", "-movflags", "+faststart", "-shortest",
                str(out_mp4),
            ],
            f"竖屏成片封装 {out_mp4.name} 失败",
        )
    else:
        _run_ffmpeg(
            [
                FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(video_concat), "-i", str(mix_norm_m4a),
                "-map", "0:v:0", "-map", "1:a:0",
                *enc_final, "-pix_fmt", "yuv420p",
                "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                "-c:a", "copy", "-movflags", "+faststart", "-shortest",
                str(out_mp4),
            ],
            f"竖屏成片封装 {out_mp4.name} 失败",
        )

    size_mb = round(out_mp4.stat().st_size / (1024 * 1024), 2)
    elapsed_sec = round(time.time() - t0, 2)
    shot_id_list = [s.get("shot_id") for s in selected_shots]

    append_production_log(
        episode_name,
        f"竖屏 9:16 高光派生 `{out_mp4.name}`",
        (
            f"- **产物路径**：`{safe_rel_path(out_mp4)}`（`{size_mb} MB`，耗时 `{elapsed_sec}s`）\n"
            f"- **版式规格**：`1080x1920 (9:16)` · `{layout}` · `{fps}fps` · 全 `1.0x` 原速（零假 ND）\n"
            f"- **精选镜头**：`{', '.join(str(x) for x in shot_id_list)}`（总时长 `{total_dur:.2f}s`）\n"
            f"- **BGM 燃点切入**：从 `{bgm_start_used:.2f}s` 起播（Drop 前 2 拍切入），已两遍 EBU R128 归一\n"
            f"- **当前验收状态**：`待用户审看竖屏成片`"
        ),
    )

    emit_progress(progress_cb, 100, f"竖屏高光 {out_mp4.name} 渲染完成（{size_mb} MB，耗时 {elapsed_sec}s）")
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
        "bgm_start_sec": bgm_start_used,
        "loudnorm_measured": loudnorm_measured,
    }
