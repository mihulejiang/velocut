"""长途骑游 / 年度混剪专属引擎：动态 GPS 轨迹生长开场动画（4s）与片尾骑行数据总结账单卡（3s）。"""

from __future__ import annotations

import math
import subprocess
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageFont

from pipeline.config import (
    FFMPEG_BIN,
    assert_not_raw_write,
    detect_environment,
    emit_progress,
    load_hud_config,
    load_json,
    safe_rel_path,
)
from pipeline.episode_store import get_episode_dir, get_episode_state
from pipeline.telemetry import parse_telemetry_file


def _load_font(size: int, cjk: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    cfg = load_hud_config().get("fonts", {})
    cands = (
        [cfg.get("cjk"), "/System/Library/Fonts/STHeiti Medium.ttc", cfg.get("fallback")]
        if cjk
        else [cfg.get("primary"), cfg.get("mono"), cfg.get("fallback"), "/System/Library/Fonts/HelveticaNeue.ttc"]
    )
    for p in cands:
        if p and Path(p).is_file():
            try:
                return ImageFont.truetype(p, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _normalize_route_coords(points: list[dict[str, Any]], width: int, height: int) -> list[tuple[float, float]]:
    raw = [
        (float(p["lat"]), float(p["lon"]))
        for p in points
        if p.get("lat") is not None and p.get("lon") is not None
    ]
    if len(raw) < 2:
        # 无 GPS 时绘制一条优雅的公路 S 弯轮廓示意轨迹
        raw = [(math.sin(i / 8.0) * 0.008 + i * 0.0004, i * 0.0012) for i in range(60)]

    lats = [p[0] for p in raw]
    lons = [p[1] for p in raw]
    min_lat, max_lat = min(lats), max(lats)
    min_lon, max_lon = min(lons), max(lons)
    span_lat = max(1e-5, max_lat - min_lat)
    span_lon = max(1e-5, max_lon - min_lon)

    box_w = width * 0.62
    box_h = height * 0.44
    scale = min(box_w / span_lon, box_h / span_lat)
    off_x = (width - span_lon * scale) / 2.0
    off_y = height * 0.25 + (box_h - span_lat * scale) / 2.0

    mapped: list[tuple[float, float]] = []
    for lat, lon in raw:
        x = off_x + (lon - min_lon) * scale
        y = off_y + box_h - (lat - min_lat) * scale
        mapped.append((x, y))
    return mapped


def _draw_route_intro_frame(
    coords: list[tuple[float, float]],
    progress: float,
    title: str,
    subtitle: str,
    stats: dict[str, Any],
    width: int,
    height: int,
) -> Image.Image:
    """绘制单帧电影暗黑等高线风格动态 GPS 轨迹生长开场。"""
    img = Image.new("RGB", (width, height), (8, 10, 15))
    draw = ImageDraw.Draw(img, "RGBA")

    # 极淡地理经纬点阵与微弱中心暖光晕
    step = max(36, width // 32)
    for gx in range(step, width, step):
        for gy in range(step, height, step):
            draw.ellipse([gx - 1, gy - 1, gx + 1, gy + 1], fill=(255, 255, 255, 18))

    # 完整路线底影（低透明度暗灰）
    if len(coords) >= 2:
        draw.line(coords, fill=(148, 163, 184, 55), width=max(3, width // 320), joint="curve")

    # 正在生长的高亮日落橙轨迹
    ease_p = 1.0 - (1.0 - max(0.0, min(1.0, progress))) ** 2.2
    end_idx = max(2, int(round(ease_p * (len(coords) - 1))) + 1)
    active = coords[:end_idx]
    if len(active) >= 2:
        # 柔和发光外晕 + 锐利主轨
        draw.line(active, fill=(249, 115, 22, 70), width=max(9, width // 120), joint="curve")
        draw.line(active, fill=(249, 115, 22, 245), width=max(4, width // 260), joint="curve")

        # 起点翠绿点 & 当前移动发光白心点
        sx, sy = active[0]
        r0 = max(5, width // 220)
        draw.ellipse([sx - r0, sy - r0, sx + r0, sy + r0], fill=(16, 185, 129, 255), outline=(255, 255, 255, 220), width=2)

        cx, cy = active[-1]
        r1 = max(7, width // 170)
        draw.ellipse([cx - r1 * 2, cy - r1 * 2, cx + r1 * 2, cy + r1 * 2], fill=(249, 115, 22, 95))
        draw.ellipse([cx - r1, cy - r1, cx + r1, cy + r1], fill=(255, 255, 255, 255), outline=(249, 115, 22, 255), width=3)

    # 顶部标题
    f_title = _load_font(max(30, int(height * 0.052)), cjk=True)
    f_sub = _load_font(max(16, int(height * 0.022)), cjk=True)
    f_num = _load_font(max(26, int(height * 0.042)), cjk=False)
    f_lbl = _load_font(max(12, int(height * 0.016)), cjk=False)

    tb = draw.textbbox((0, 0), title, font=f_title)
    tx = (width - (tb[2] - tb[0])) // 2
    ty = int(height * 0.085)
    draw.text((tx, ty), title, font=f_title, fill=(248, 250, 252, 245))

    if subtitle:
        sb = draw.textbbox((0, 0), subtitle, font=f_sub)
        sx_t = (width - (sb[2] - sb[0])) // 2
        draw.text((sx_t, ty + (tb[3] - tb[1]) + int(height * 0.018)), subtitle, font=f_sub, fill=(148, 163, 184, 220))

    # 底部实时滚动增长的三项核心里程指标
    dist_km = float(stats.get("total_distance_km") or 0.0) * ease_p
    asc_m = float(stats.get("total_ascent_m") or 0.0) * ease_p
    max_spd = float(stats.get("max_speed_kmh") or 0.0) * ease_p
    metrics = [
        ("DISTANCE", f"{dist_km:.1f} km"),
        ("ELEVATION GAIN", f"+{asc_m:.0f} m"),
        ("MAX SPEED", f"{max_spd:.1f} km/h"),
    ]
    col_w = width // 4
    base_x = width // 8
    base_y = int(height * 0.78)
    for i, (lbl, val) in enumerate(metrics):
        cx_m = base_x + i * col_w + col_w // 2
        lb = draw.textbbox((0, 0), lbl, font=f_lbl)
        vb = draw.textbbox((0, 0), val, font=f_num)
        draw.text((cx_m - (lb[2] - lb[0]) // 2, base_y), lbl, font=f_lbl, fill=(148, 163, 184, 200))
        draw.text((cx_m - (vb[2] - vb[0]) // 2, base_y + int(height * 0.028)), val, font=f_num, fill=(255, 255, 255, 245))

    return img


def render_route_intro_clip(
    episode_name: str,
    width: int,
    height: int,
    fps: int,
    out_mp4: Path,
    duration_sec: float = 4.0,
    title: str | None = None,
    subtitle: str | None = None,
    progress_cb: Callable[[str, float], None] | None = None,
) -> dict[str, Any]:
    """用 PIL + FFmpeg 管道渲染 4 秒动态 GPS 轨迹生长开场动画（带 48kHz 静音轨便于无缝 concat）。"""
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    assert_not_raw_write(out_mp4, raw_dirs=raw_dirs)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    # 加载遥测轨迹点（如无则自动用示例/合成曲线）
    points: list[dict[str, Any]] = []
    stats: dict[str, Any] = {}
    pts_cache = load_json(ep_dir / "01_analysis" / "telemetry_points.json", default=None)
    tel_sum = load_json(ep_dir / "01_analysis" / "telemetry_summary.json", default=None)
    if isinstance(pts_cache, dict) and pts_cache.get("points"):
        points = pts_cache["points"]
    elif state.get("telemetry_file") and Path(state["telemetry_file"]).is_file():
        parsed = parse_telemetry_file(state["telemetry_file"])
        points = parsed.get("points", [])
        stats = parsed.get("summary", {})
    if isinstance(tel_sum, dict):
        stats = tel_sum.get("summary") or tel_sum

    coords = _normalize_route_coords(points, width, height)
    t_main = (title or episode_name.replace("_", " ")).strip()
    t_sub = (subtitle or "ROUTE STORY · SAFA CYCLING STUDIO").strip()
    n_frames = max(fps, int(round(duration_sec * fps)))

    env = detect_environment()
    use_vt = "h264_videotoolbox" in env.get("ffmpeg", {}).get("hw_encoders", [])
    enc = ["-c:v", "h264_videotoolbox", "-b:v", "14M", "-profile:v", "high"] if use_vt else ["-c:v", "libx264", "-preset", "fast", "-crf", "16"]

    cmd = [
        FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{width}x{height}", "-r", str(fps), "-i", "pipe:0",
        "-f", "lavfi", "-t", f"{n_frames / float(fps):.6f}", "-i", "anullsrc=r=48000:cl=stereo",
        "-map", "0:v:0", "-map", "1:a:0",
        "-vf", f"fade=t=in:st=0:d=0.45,fade=t=out:st={max(0.0, n_frames / float(fps) - 0.55):.3f}:d=0.55,format=yuv420p",
        "-video_track_timescale", str(fps * 1000),
        *enc, "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2",
        str(out_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    preview_png = out_mp4.with_suffix(".png")
    for f_idx in range(n_frames):
        p = f_idx / float(max(1, n_frames - 1))
        frame_img = _draw_route_intro_frame(coords, p, t_main, t_sub, stats, width, height)
        if f_idx == int(n_frames * 0.72):
            frame_img.save(preview_png, format="PNG")
        proc.stdin.write(frame_img.tobytes())
        if f_idx % max(1, fps) == 0:
            emit_progress(progress_cb, int(100 * f_idx / n_frames), f"渲染动态轨迹开场 {f_idx}/{n_frames} 帧...")
    proc.stdin.close()
    err = proc.stderr.read().decode("utf-8", errors="ignore") if proc.stderr else ""
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"动态轨迹开场渲染失败（rc={rc}）：{err}")

    return {
        "rel_path": safe_rel_path(out_mp4),
        "preview_png_rel": safe_rel_path(preview_png) if preview_png.is_file() else "",
        "duration_sec": round(n_frames / float(fps), 3),
        "width": width,
        "height": height,
    }


def render_summary_outro_clip(
    episode_name: str,
    width: int,
    height: int,
    fps: int,
    out_mp4: Path,
    duration_sec: float = 3.2,
    bgm_credit: str = "",
) -> dict[str, Any]:
    """渲染 3.2 秒片尾极简骑行数据总结账单卡（含里程/爬升/极速与 BGM CC-BY 署名）。"""
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    assert_not_raw_write(out_mp4, raw_dirs=raw_dirs)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    tel_sum = load_json(ep_dir / "01_analysis" / "telemetry_summary.json", default={}) or {}
    stats = tel_sum.get("summary") or tel_sum
    inv = load_json(ep_dir / "01_analysis" / "media_inventory.json", default={}) or {}

    img = Image.new("RGB", (width, height), (8, 10, 15))
    draw = ImageDraw.Draw(img, "RGBA")

    f_title = _load_font(max(26, int(height * 0.044)), cjk=True)
    f_num = _load_font(max(30, int(height * 0.05)), cjk=False)
    f_lbl = _load_font(max(13, int(height * 0.018)), cjk=False)
    f_cred = _load_font(max(14, int(height * 0.018)), cjk=True)

    head = f"{episode_name.replace('_', ' ')} · RIDE SUMMARY"
    hb = draw.textbbox((0, 0), head, font=f_title)
    draw.text(((width - (hb[2] - hb[0])) // 2, int(height * 0.22)), head, font=f_title, fill=(248, 250, 252, 245))
    draw.rectangle([(width * 0.44, int(height * 0.30)), (width * 0.56, int(height * 0.30) + 3)], fill=(249, 115, 22, 235))

    rows = [
        ("TOTAL DISTANCE", f"{stats.get('total_distance_km', '--')} km"),
        ("ELEVATION", f"+{stats.get('total_ascent_m', '--')} m"),
        ("MAX SPEED", f"{stats.get('max_speed_kmh', '--')} km/h"),
        ("CLIPS USED", f"{len(inv.get('clips', []))} clips"),
    ]
    col_w = int(width * 0.8) // 4
    start_x = int(width * 0.1)
    cy = int(height * 0.44)
    for i, (k, v) in enumerate(rows):
        cx = start_x + i * col_w + col_w // 2
        kb = draw.textbbox((0, 0), k, font=f_lbl)
        vb = draw.textbbox((0, 0), v, font=f_num)
        draw.text((cx - (kb[2] - kb[0]) // 2, cy), k, font=f_lbl, fill=(148, 163, 184, 210))
        draw.text((cx - (vb[2] - vb[0]) // 2, cy + int(height * 0.036)), v, font=f_num, fill=(255, 255, 255, 245))

    if bgm_credit.strip():
        cb = draw.textbbox((0, 0), bgm_credit.strip(), font=f_cred)
        draw.text(((width - (cb[2] - cb[0])) // 2, int(height * 0.78)), bgm_credit.strip(), font=f_cred, fill=(148, 163, 184, 195))

    card_png = out_mp4.with_suffix(".png")
    img.save(card_png, format="PNG")

    n_frames = max(fps, int(round(duration_sec * fps)))
    dur_s = n_frames / float(fps)
    env = detect_environment()
    use_vt = "h264_videotoolbox" in env.get("ffmpeg", {}).get("hw_encoders", [])
    enc = ["-c:v", "h264_videotoolbox", "-b:v", "10M", "-profile:v", "high"] if use_vt else ["-c:v", "libx264", "-preset", "fast", "-crf", "16"]

    cmd = [
        FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
        "-loop", "1", "-t", f"{dur_s:.6f}", "-i", str(card_png),
        "-f", "lavfi", "-t", f"{dur_s:.6f}", "-i", "anullsrc=r=48000:cl=stereo",
        "-map", "0:v:0", "-map", "1:a:0",
        "-frames:v", str(n_frames),
        "-vf", f"fps={fps},fade=t=in:st=0:d=0.45,fade=t=out:st={max(0.0, dur_s - 0.6):.3f}:d=0.60,format=yuv420p",
        "-video_track_timescale", str(fps * 1000),
        *enc, "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2",
        str(out_mp4),
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"片尾总结账单卡渲染失败：{proc.stderr}")

    return {"rel_path": safe_rel_path(out_mp4), "preview_png_rel": safe_rel_path(card_png), "duration_sec": round(dur_s, 3)}
