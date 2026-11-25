"""SAFA Brian 极简电影风骑行 HUD 透明叠层渲染器（纯 PIL + FFmpeg Alpha 管道，零额外依赖）。"""

from __future__ import annotations

import math
import subprocess
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from pipeline.config import (
    FFMPEG_BIN,
    assert_not_raw_write,
    emit_progress,
    load_hud_config,
    load_json,
    safe_rel_path,
)
from pipeline.episode_store import get_episode_dir, get_episode_state
from pipeline.telemetry import lookup_telemetry_at, parse_telemetry_file

_FONT_CACHE: dict[tuple[str, int, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _resolve_font(
    role: str,
    size: int,
    hud_config: dict[str, Any],
    ttc_index: int = 0,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    fonts_cfg = hud_config.get("fonts", {}) if isinstance(hud_config, dict) else {}
    order = {
        "primary": [
            fonts_cfg.get("primary"),
            "/System/Library/Fonts/Avenir Next Condensed.ttc",
            fonts_cfg.get("fallback"),
            "/System/Library/Fonts/HelveticaNeue.ttc",
        ],
        "label": [
            fonts_cfg.get("fallback"),
            "/System/Library/Fonts/HelveticaNeue.ttc",
            fonts_cfg.get("primary"),
            fonts_cfg.get("mono"),
        ],
        "mono": [
            fonts_cfg.get("mono"),
            "/System/Library/Fonts/SFNSMono.ttf",
            fonts_cfg.get("fallback"),
        ],
    }.get(role, [fonts_cfg.get("fallback"), "/System/Library/Fonts/HelveticaNeue.ttc"])

    key = (role, size, ttc_index)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]

    for cand in order:
        if not cand or not Path(cand).is_file():
            continue
        for idx in (ttc_index, 0):
            try:
                font = ImageFont.truetype(cand, size=max(8, int(size)), index=idx)
                _FONT_CACHE[key] = font
                return font
            except OSError:
                continue

    fallback = ImageFont.load_default()
    _FONT_CACHE[key] = fallback
    return fallback


def _rgba_tuple(val: Any, default: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    if isinstance(val, (list, tuple)) and len(val) == 4:
        return (int(val[0]), int(val[1]), int(val[2]), int(val[3]))
    if isinstance(val, (list, tuple)) and len(val) == 3:
        return (int(val[0]), int(val[1]), int(val[2]), 255)
    return default


def _build_bottom_scrim(width: int, height: int, height_ratio: float, max_alpha: int) -> Image.Image:
    """底部柔和二次曲线暗角渐变，无边框提升白色遥测文字在强光反光路面的可读性。"""
    scrim = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    scrim_h = max(16, int(round(height * height_ratio)))
    ys = np.linspace(0.0, 1.0, scrim_h, dtype=np.float32)
    alpha_col = np.clip((ys**1.65) * float(max_alpha), 0, 255).astype(np.uint8)
    band = np.zeros((scrim_h, width, 4), dtype=np.uint8)
    band[:, :, 3] = alpha_col[:, None]
    band_img = Image.fromarray(band, mode="RGBA")
    scrim.paste(band_img, (0, height - scrim_h))
    return scrim


def _project_route_coords(
    route_coords: list[tuple[float, float]],
    box_size: int,
    pad: int = 12,
) -> list[tuple[float, float]]:
    if len(route_coords) < 2:
        return []
    lats = np.array([c[0] for c in route_coords], dtype=np.float64)
    lons = np.array([c[1] for c in route_coords], dtype=np.float64)
    mean_lat_rad = math.radians(float(np.mean(lats)))
    xs = (lons - float(np.min(lons))) * max(0.1, math.cos(mean_lat_rad))
    ys = float(np.max(lats)) - lats  # 北朝上

    span_x = float(np.max(xs) - np.min(xs))
    span_y = float(np.max(ys) - np.min(ys))
    span = max(span_x, span_y, 1e-7)
    usable = max(8.0, float(box_size - 2 * pad))
    scale = usable / span
    off_x = pad + (usable - span_x * scale) * 0.5
    off_y = pad + (usable - span_y * scale) * 0.5
    return [(float(off_x + x * scale), float(off_y + y * scale)) for x, y in zip(xs, ys)]


def _draw_text_with_shadow(
    draw: ImageDraw.ImageDraw,
    pos: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: tuple[int, int, int, int],
    shadow_offset: int = 2,
    shadow_alpha: int = 135,
) -> None:
    x, y = pos
    draw.text((x + shadow_offset, y + shadow_offset), text, font=font, fill=(0, 0, 0, shadow_alpha))
    draw.text((x, y), text, font=font, fill=fill)


def _render_route_map_layer(
    projected: list[tuple[float, float]],
    progress_ratio: float,
    box_size: int,
    track_color: tuple[int, int, int, int],
    done_color: tuple[int, int, int, int],
    accent_color: tuple[int, int, int, int],
) -> Image.Image:
    """2x 超采样抗锯齿绘制极简透明路线轮廓 + 已完成橙线 + 发光白边橙心当前点。"""
    ss = 2
    s_box = box_size * ss
    layer = Image.new("RGBA", (s_box, s_box), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    if len(projected) < 2:
        return layer.resize((box_size, box_size), Image.Resampling.LANCZOS)

    pts = [(p[0] * ss, p[1] * ss) for p in projected]
    line_w = max(3, int(round(box_size * 0.024 * ss)))
    done_w = max(4, int(round(box_size * 0.032 * ss)))

    # 路线暗底轮廓提升高光背景对比
    draw.line(pts, fill=(0, 0, 0, 95), width=line_w + 4, joint="curve")
    draw.line(pts, fill=track_color, width=line_w, joint="curve")

    pr = max(0.0, min(1.0, float(progress_ratio)))
    cur_idx = int(round(pr * (len(pts) - 1)))
    if cur_idx >= 1:
        draw.line(pts[: cur_idx + 1], fill=done_color, width=done_w, joint="curve")

    cx, cy = pts[cur_idx]
    # 外发光橙晕
    glow_layer = Image.new("RGBA", (s_box, s_box), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow_layer)
    r_glow = max(10, int(round(box_size * 0.068 * ss)))
    gdraw.ellipse(
        [(cx - r_glow, cy - r_glow), (cx + r_glow, cy + r_glow)],
        fill=(accent_color[0], accent_color[1], accent_color[2], 140),
    )
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=4))
    layer = Image.alpha_composite(layer, glow_layer)

    draw = ImageDraw.Draw(layer)
    r_outer = max(6, int(round(box_size * 0.042 * ss)))
    r_inner = max(4, int(round(box_size * 0.026 * ss)))
    draw.ellipse([(cx - r_outer, cy - r_outer), (cx + r_outer, cy + r_outer)], fill=(255, 255, 255, 250))
    draw.ellipse([(cx - r_inner, cy - r_inner), (cx + r_inner, cy + r_inner)], fill=accent_color)

    return layer.resize((box_size, box_size), Image.Resampling.LANCZOS)


def _compose_hud_on_base(
    base_layer: Image.Image,
    sample: dict[str, Any],
    projected_route: list[tuple[float, float]],
    progress_ratio: float,
    width: int,
    height: int,
    hud_config: dict[str, Any],
) -> Image.Image:
    layout = hud_config.get("layout", {})
    fields = hud_config.get("fields", {})
    units = hud_config.get("units", {})

    margin_x = int(round(width * float(layout.get("safe_margin_x_ratio", 0.038))))
    margin_bottom = int(round(height * float(layout.get("safe_margin_bottom_ratio", 0.048))))
    speed_px = max(28, int(round(height * float(layout.get("speed_font_size_ratio", 0.068)))))
    val_px = max(15, int(round(height * float(layout.get("metric_value_size_ratio", 0.025)))))
    lbl_px = max(10, int(round(height * float(layout.get("metric_label_size_ratio", 0.013)))))
    map_size = max(72, int(round(height * float(layout.get("map_size_ratio", 0.135)))))

    accent = _rgba_tuple(layout.get("accent_color"), (249, 115, 22, 245))
    text_primary = _rgba_tuple(layout.get("text_primary"), (255, 255, 255, 245))
    text_secondary = _rgba_tuple(layout.get("text_secondary"), (210, 218, 228, 195))
    track_color = _rgba_tuple(layout.get("track_color"), (255, 255, 255, 130))
    done_color = _rgba_tuple(layout.get("track_done_color"), (249, 115, 22, 235))

    # Avenir Next Condensed.ttc index 2 为 DemiBold / Bold，回退安全
    f_speed = _resolve_font("primary", speed_px, hud_config, ttc_index=2)
    f_unit = _resolve_font("label", max(11, int(round(lbl_px * 1.1))), hud_config, ttc_index=1)
    f_val = _resolve_font("primary", val_px, hud_config, ttc_index=2)
    f_lbl = _resolve_font("label", lbl_px, hud_config, ttc_index=0)

    canvas = base_layer.copy()
    draw = ImageDraw.Draw(canvas)
    shadow_off = max(1, int(round(height / 450.0)))

    # 1. 左下角：超大粗凝体速度数字 + KM/H + 精致橙色强调短线
    cursor_x = margin_x
    base_y = height - margin_bottom
    if fields.get("speed", True):
        spd_val = float(sample.get("speed_kmh") or 0.0)
        spd_str = f"{spd_val:0.1f}"
        bbox = draw.textbbox((0, 0), spd_str, font=f_speed)
        spd_w = bbox[2] - bbox[0]
        spd_h = bbox[3] - bbox[1]
        unit_str = str(units.get("speed", "km/h")).upper()
        ubbox = draw.textbbox((0, 0), unit_str, font=f_unit)
        unit_h = ubbox[3] - ubbox[1]

        spd_y = base_y - spd_h - unit_h - int(round(height * 0.012))
        _draw_text_with_shadow(draw, (cursor_x, spd_y - bbox[1]), spd_str, f_speed, text_primary, shadow_off)

        # 橙色强调竖线/底线 + 单位
        bar_y = base_y - unit_h - int(round(height * 0.004))
        bar_w = max(24, int(round(height * 0.032)))
        bar_h = max(2, int(round(height * 0.0032)))
        draw.rectangle([(cursor_x, bar_y - bar_h - 3), (cursor_x + bar_w, bar_y - 3)], fill=accent)
        _draw_text_with_shadow(
            draw, (cursor_x, bar_y - ubbox[1]), unit_str, f_unit, text_secondary, max(1, shadow_off - 1)
        )
        # 固定最小速度列宽防止数字从 9.9 跳到 42.6 导致右侧抖动
        min_spd_col = int(round(speed_px * 2.15))
        cursor_x += max(spd_w, min_spd_col) + int(round(width * 0.024))

    # 细竖分割线
    sep_h = int(round(speed_px * 0.85))
    sep_y0 = base_y - sep_h - int(round(height * 0.006))
    draw.line([(cursor_x - int(round(width * 0.012)), sep_y0), (cursor_x - int(round(width * 0.012)), base_y - 4)], fill=(255, 255, 255, 65), width=max(1, height // 720))

    # 2. 相邻数据列：GRADE / ELEV / DIST + 自动扩展 HR / PWR / CAD
    metrics: list[tuple[str, str]] = []
    if fields.get("grade", True):
        grd = float(sample.get("grade_pct") or 0.0)
        metrics.append(("GRADE", f"{grd:+.1f}%"))
    if fields.get("elevation", True) and sample.get("elevation_m") is not None:
        elev = float(sample.get("elevation_m") or 0.0)
        metrics.append(("ELEV", f"{elev:.0f} m"))
    if fields.get("distance", True):
        dist = float(sample.get("distance_km") or 0.0)
        metrics.append(("DIST", f"{dist:.1f} km"))

    hr_cfg = fields.get("heart_rate", "auto")
    if (hr_cfg is True or hr_cfg == "auto") and sample.get("hr") is not None:
        metrics.append(("HR", f"{int(sample['hr'])} bpm"))
    pwr_cfg = fields.get("power", "auto")
    if (pwr_cfg is True or pwr_cfg == "auto") and sample.get("power") is not None:
        metrics.append(("POWER", f"{int(sample['power'])} W"))
    cad_cfg = fields.get("cadence", "auto")
    if (cad_cfg is True or cad_cfg == "auto") and sample.get("cadence") is not None:
        metrics.append(("CAD", f"{int(sample['cadence'])} rpm"))

    col_step = int(round(width * 0.088))
    val_bbox_ref = draw.textbbox((0, 0), "888.8", font=f_val)
    lbl_bbox_ref = draw.textbbox((0, 0), "GRADE", font=f_lbl)
    val_h = val_bbox_ref[3] - val_bbox_ref[1]
    lbl_h = lbl_bbox_ref[3] - lbl_bbox_ref[1]
    val_y = base_y - val_h - int(round(height * 0.008))
    lbl_y = val_y - lbl_h - int(round(height * 0.009))

    max_metrics_x = width - margin_x - (map_size + int(round(width * 0.03)) if projected_route else 0)
    for m_lbl, m_val in metrics:
        if cursor_x + col_step * 0.7 > max_metrics_x:
            break
        _draw_text_with_shadow(draw, (cursor_x, lbl_y - lbl_bbox_ref[1]), m_lbl, f_lbl, text_secondary, 1)
        _draw_text_with_shadow(draw, (cursor_x, val_y - val_bbox_ref[1]), m_val, f_val, text_primary, shadow_off)
        cursor_x += col_step

    # 3. 右下角：极简透明路线轮廓 + 橙色已完成轨迹 + 发光白边橙心当前点
    if fields.get("route_map", True) and len(projected_route) >= 2:
        map_img = _render_route_map_layer(
            projected_route, progress_ratio, map_size, track_color, done_color, accent
        )
        mx = width - margin_x - map_size
        my = height - margin_bottom - map_size + int(round(height * 0.008))
        canvas.alpha_composite(map_img, dest=(mx, max(0, my)))

    return canvas


def render_hud_frame_image(
    sample: dict[str, Any],
    route_coords: list[tuple[float, float]],
    progress_ratio: float,
    width: int,
    height: int,
    hud_config: dict[str, Any] | None = None,
) -> Image.Image:
    """绘制单帧 SAFA Brian 极简电影风透明 RGBA HUD 叠层。"""
    cfg = hud_config or load_hud_config()
    layout = cfg.get("layout", {})
    scrim = _build_bottom_scrim(
        width,
        height,
        float(layout.get("bottom_scrim_height_ratio", 0.16)),
        int(layout.get("bottom_scrim_max_alpha", 105)),
    )
    map_size = max(72, int(round(height * float(layout.get("map_size_ratio", 0.135)))))
    projected = _project_route_coords(route_coords, map_size) if route_coords else []
    return _compose_hud_on_base(scrim, sample, projected, progress_ratio, width, height, cfg)


def _synthesize_road_backdrop(width: int, height: int) -> Image.Image:
    """无背景视频帧时生成深色暮光公路渐变底图用于预览 HUD 排版。"""
    y = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    x = np.linspace(-1.0, 1.0, width, dtype=np.float32)[None, :]
    r = np.clip(22 + 58 * np.exp(-((y - 0.38) ** 2) / 0.04) * np.exp(-(x**2) / 0.8) + 12 * (1 - y), 0, 255)
    g = np.clip(28 + 38 * np.exp(-((y - 0.42) ** 2) / 0.05) + 16 * (1 - y), 0, 255)
    b = np.clip(42 + 44 * (1 - y) - 18 * np.maximum(0.0, y - 0.5), 0, 255)
    rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
    img = Image.fromarray(rgb, mode="RGB")
    draw = ImageDraw.Draw(img)
    # 轻微公路透视辅助线
    horizon_y = int(height * 0.48)
    draw.line([(width // 2, horizon_y), (int(width * 0.12), height)], fill=(70, 78, 92), width=2)
    draw.line([(width // 2, horizon_y), (int(width * 0.88), height)], fill=(70, 78, 92), width=2)
    return img


def _demo_route_and_sample() -> tuple[dict[str, Any], list[tuple[float, float]], float]:
    ts = np.linspace(0.0, 2.0 * math.pi * 0.85, 160)
    coords = [
        (31.220 + 0.015 * math.sin(t) + 0.004 * math.cos(2.3 * t), 121.480 + 0.020 * math.cos(t * 0.8))
        for t in ts
    ]
    sample = {
        "t_rel_sec": 640.0,
        "speed_kmh": 38.6,
        "grade_pct": 2.4,
        "elevation_m": 248.0,
        "distance_km": 13.14,
        "hr": 154,
        "power": 242,
        "cadence": 88,
    }
    return sample, coords, 0.62


def render_hud_preview_png(
    episode_name: str,
    telemetry_file: str | None = None,
    sample_t_sec: float | None = None,
    width: int = 1280,
    height: int = 720,
    bg_frame_path: str | None = None,
) -> dict[str, Any]:
    """生成带背景的 HUD 预览 PNG 到 02_work/hud_overlay/hud_preview.png。"""
    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")

    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    hud_cfg = load_hud_config()

    points: list[dict[str, Any]] = []
    if telemetry_file and Path(telemetry_file).is_file():
        points = parse_telemetry_file(telemetry_file)["points"]
    else:
        pts_cache = load_json(ep_dir / "01_analysis" / "telemetry_points.json", default=None)
        if isinstance(pts_cache, dict) and pts_cache.get("points"):
            points = pts_cache["points"]
        elif state.get("telemetry_file") and Path(state["telemetry_file"]).is_file():
            points = parse_telemetry_file(state["telemetry_file"])["points"]

    is_demo = False
    if points:
        route_coords = [
            (float(p["lat"]), float(p["lon"]))
            for p in points
            if p.get("lat") is not None and p.get("lon") is not None
        ]
        # 轨迹下采样至最多 260 点加快绘制
        if len(route_coords) > 260:
            idxs = np.linspace(0, len(route_coords) - 1, 260).round().astype(int)
            route_coords = [route_coords[int(i)] for i in idxs]
        dur = max(1.0, float(points[-1]["t_rel_sec"]))
        target_t = float(sample_t_sec) if sample_t_sec is not None else dur * 0.5
        sample = lookup_telemetry_at(points, target_t)
        progress_ratio = max(0.0, min(1.0, target_t / dur))
    else:
        sample, route_coords, progress_ratio = _demo_route_and_sample()
        is_demo = True

    # 准备背景帧
    bg_img: Image.Image | None = None
    bg_candidates: list[Path] = []
    if bg_frame_path:
        bg_candidates.append(Path(bg_frame_path))
    nd_dir = ep_dir / "01_analysis" / "nd_check"
    if nd_dir.is_dir():
        bg_candidates.extend(sorted(nd_dir.glob("*.jpg")))
    for bg_cand in bg_candidates:
        if bg_cand.is_file():
            try:
                with Image.open(bg_cand) as im:
                    bg_img = im.convert("RGB").resize((width, height), Image.Resampling.LANCZOS)
                break
            except OSError:
                continue

    if bg_img is None:
        bg_img = _synthesize_road_backdrop(width, height)

    hud_layer = render_hud_frame_image(sample, route_coords, progress_ratio, width, height, hud_config=hud_cfg)
    composed = Image.alpha_composite(bg_img.convert("RGBA"), hud_layer)

    out_png = ep_dir / "02_work" / "hud_overlay" / "hud_preview.png"
    assert_not_raw_write(out_png, raw_dirs=raw_dirs)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    composed.save(out_png, format="PNG")

    return {
        "rel_path": safe_rel_path(out_png),
        "abs_path": str(out_png.resolve()),
        "sample": sample,
        "width": width,
        "height": height,
        "is_demo_sample": is_demo,
    }


def render_hud_overlay_video(
    episode_name: str,
    telemetry_points: list[dict[str, Any]],
    timeline_samples: list[dict[str, Any]],
    width: int,
    height: int,
    fps: int,
    out_mov: Path,
    hud_config: dict[str, Any] | None = None,
    progress_cb: Callable[[str, float], None] | None = None,
) -> Path:
    """高效渲染带 Alpha 通道的透明 HUD 视频（4Hz 遥测刷新 + ffmpeg 管道升帧至目标 fps）。"""
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name) if ep_dir.is_dir() else {}
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    out_path = Path(out_mov)
    assert_not_raw_write(out_path, raw_dirs=raw_dirs)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cfg = hud_config or load_hud_config()
    layout = cfg.get("layout", {})
    hud_fps = 4

    route_coords = [
        (float(p["lat"]), float(p["lon"]))
        for p in (telemetry_points or [])
        if p.get("lat") is not None and p.get("lon") is not None
    ]
    if len(route_coords) > 260:
        idxs = np.linspace(0, len(route_coords) - 1, 260).round().astype(int)
        route_coords = [route_coords[int(i)] for i in idxs]

    map_size = max(72, int(round(height * float(layout.get("map_size_ratio", 0.135)))))
    projected = _project_route_coords(route_coords, map_size) if route_coords else []

    base_scrim = _build_bottom_scrim(
        width,
        height,
        float(layout.get("bottom_scrim_height_ratio", 0.16)),
        int(layout.get("bottom_scrim_max_alpha", 105)),
    )
    blank_bytes = bytes(width * height * 4)

    if not timeline_samples:
        raise ValueError("timeline_samples 为空，无法渲染 HUD 透明视频层")

    total_steps = len(timeline_samples)

    def _run_pipe(codec_args: list[str]) -> tuple[int, str]:
        cmd = [
            FFMPEG_BIN,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgba",
            "-s",
            f"{width}x{height}",
            "-r",
            str(hud_fps),
            "-i",
            "pipe:0",
            "-vf",
            f"fps={fps}",
            *codec_args,
            str(out_path),
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert proc.stdin is not None
        try:
            for idx, entry in enumerate(timeline_samples):
                if entry.get("hud_enabled", True) is False:
                    proc.stdin.write(blank_bytes)
                else:
                    sample = entry.get("sample") or entry
                    pr = float(entry.get("progress_ratio", 0.0))
                    frame_img = _compose_hud_on_base(
                        base_scrim, sample, projected, pr, width, height, cfg
                    )
                    proc.stdin.write(frame_img.tobytes())
                if progress_cb and (idx % max(1, total_steps // 20) == 0 or idx == total_steps - 1):
                    emit_progress(progress_cb, (idx + 1) / float(total_steps), f"渲染透明 HUD 帧 {idx + 1}/{total_steps}...")
        finally:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
                proc.stdin = None
        _, stderr_b = proc.communicate()
        return proc.returncode, stderr_b.decode("utf-8", errors="ignore")

    # 优先 qtrle (argb 无损快速 Alpha)，失败回退 png codec
    rc, err = _run_pipe(["-c:v", "qtrle", "-pix_fmt", "argb"])
    if rc != 0 or not out_path.is_file():
        rc, err = _run_pipe(["-c:v", "png", "-pix_fmt", "rgba"])
        if rc != 0 or not out_path.is_file():
            raise RuntimeError(f"透明 HUD 视频渲染失败：{err}")

    return out_path
