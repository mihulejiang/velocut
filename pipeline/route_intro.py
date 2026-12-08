"""长途骑游 / 电影高光专属片头片尾引擎：
1. 动态 GPS 轨迹生长开场动画（浅暗底图 + 3D 山体阴影 + 缓动微推镜 + 2x 超采样发光轨迹 + 磨砂数据胶囊）
2. 动态片尾骑行数据总结账单卡（浅底图轨迹呼应 + 错峰缓动卡片与数字滚动 + 迷你海拔剖面 + CC-BY 署名）
统一输出严格匹配正片流参数的 bt709 / tv / setsar=1 编码，确保与 xfade 转场无缝衔接。
"""

from __future__ import annotations

import errno
import math
import subprocess
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from pipeline import config as _config
from pipeline.config import (
    system_font_candidates,
    FFMPEG_BIN,
    assert_not_raw_write,
    detect_environment,
    h264_hw_args,
    preferred_h264_hw_encoder,
    emit_progress,
    load_hud_config,
    load_json,
    safe_rel_path,
)
from pipeline.episode_store import get_episode_dir, get_episode_state, load_shotlist
from pipeline.telemetry import parse_telemetry_file

_ESRI_DARK_GRAY_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}"
)
_ESRI_HILLSHADE_DARK_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/Elevation/World_Hillshade_Dark/MapServer/tile/{z}/{y}/{x}"
)


def _ease_out_cubic(x: float) -> float:
    t = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - t) ** 3


def _ease_in_out_cubic(x: float) -> float:
    t = max(0.0, min(1.0, x))
    if t < 0.5:
        return 4.0 * t * t * t
    return 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def _load_font(size: int, cjk: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    cfg = load_hud_config().get("fonts", {})
    cands = (
        [cfg.get("cjk"), "/System/Library/Fonts/PingFang.ttc", "/System/Library/Fonts/STHeiti Medium.ttc", cfg.get("fallback"), *system_font_candidates("cjk")]
        if cjk
        else [cfg.get("primary"), cfg.get("mono"), cfg.get("fallback"), "/System/Library/Fonts/HelveticaNeue.ttc", *system_font_candidates("primary")]
    )
    for p in cands:
        if p and Path(p).is_file():
            try:
                return ImageFont.truetype(p, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _latlon_to_world_px(lat: float, lon: float, z: int, tile_size: int = 256) -> tuple[float, float]:
    n = 2.0**z
    x = (lon + 180.0) / 360.0 * n * tile_size
    lat_c = max(-85.0511, min(85.0511, lat))
    lat_rad = math.radians(lat_c)
    y = (1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi) / 2.0 * n * tile_size
    return x, y


def _resample_arc_length(coords: list[tuple[float, float]], target_n: int = 380) -> list[tuple[float, float]]:
    """按弧长均匀重采样轨迹点，避免红绿灯/慢速段造成轨迹生长卡顿。"""
    if len(coords) <= 2:
        return list(coords)
    cum: list[float] = [0.0]
    for i in range(1, len(coords)):
        dx = coords[i][0] - coords[i - 1][0]
        dy = coords[i][1] - coords[i - 1][1]
        cum.append(cum[-1] + math.hypot(dx, dy))
    total = cum[-1]
    if total < 1e-3:
        return list(coords)
    n_out = max(24, target_n)
    out: list[tuple[float, float]] = []
    j = 0
    for k in range(n_out):
        d = total * (k / float(n_out - 1))
        while j < len(cum) - 2 and cum[j + 1] < d:
            j += 1
        seg_len = max(1e-6, cum[j + 1] - cum[j])
        frac = max(0.0, min(1.0, (d - cum[j]) / seg_len))
        x = coords[j][0] + (coords[j + 1][0] - coords[j][0]) * frac
        y = coords[j][1] + (coords[j + 1][1] - coords[j][1]) * frac
        out.append((x, y))
    return out


def _normalize_route_coords(points: list[dict[str, Any]], width: int, height: int) -> list[tuple[float, float]]:
    raw = [
        (float(p["lat"]), float(p["lon"]))
        for p in points
        if p.get("lat") is not None and p.get("lon") is not None
    ]
    if len(raw) < 2:
        raw = [(math.sin(i / 8.0) * 0.008 + i * 0.0004, i * 0.0012) for i in range(60)]

    lats = [p[0] for p in raw]
    lons = [p[1] for p in raw]
    min_lat, max_lat = min(lats), max(lats)
    min_lon, max_lon = min(lons), max(lons)
    span_lat = max(1e-5, max_lat - min_lat)
    span_lon = max(1e-5, max_lon - min_lon)

    box_w = width * 0.56
    box_h = height * 0.44
    scale = min(box_w / span_lon, box_h / span_lat)
    off_x = (width - span_lon * scale) / 2.0
    off_y = height * 0.27 + (box_h - span_lat * scale) / 2.0

    mapped: list[tuple[float, float]] = []
    for lat, lon in raw:
        x = off_x + (lon - min_lon) * scale
        y = off_y + box_h - (lat - min_lat) * scale
        mapped.append((x, y))
    return mapped


def _make_radial_vignette_mask(width: int, height: int, inner_alpha: float = 0.05, outer_alpha: float = 0.88) -> Image.Image:
    """生成平滑椭圆形暗角蒙版，使地图底图自然融入电影暗黑边缘。"""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    nx = (xx / max(1.0, width - 1.0) - 0.5) * 2.0
    ny = (yy / max(1.0, height - 1.0) - 0.49) * 2.0
    r = np.sqrt((nx * 0.88) ** 2 + (ny * 1.02) ** 2)
    t = np.clip((r - 0.34) / 0.88, 0.0, 1.0)
    smooth = t * t * (3.0 - 2.0 * t)
    alpha = np.clip((inner_alpha + (outer_alpha - inner_alpha) * smooth) * 255.0, 0, 255).astype(np.uint8)
    return Image.fromarray(alpha, mode="L")


def _build_fallback_topo_canvas(width: int, height: int) -> Image.Image:
    """离线或无 GPS 时的精致暗黑等高线+微经纬点阵底图。"""
    base = Image.new("RGB", (width, height), (9, 13, 21))
    draw = ImageDraw.Draw(base, "RGBA")
    # 柔和同心波纹等高线
    cx, cy = width * 0.5, height * 0.49
    for idx in range(1, 11):
        rx = width * 0.08 * idx
        ry = height * 0.065 * idx
        pts: list[tuple[float, float]] = []
        for a in range(0, 361, 6):
            rad = math.radians(a)
            wobble = 1.0 + 0.09 * math.sin(rad * 3.0 + idx * 0.7) + 0.05 * math.cos(rad * 5.0 - idx)
            pts.append((cx + math.cos(rad) * rx * wobble, cy + math.sin(rad) * ry * wobble))
        draw.line(pts, fill=(148, 163, 184, 20), width=max(1, width // 900))
    step = max(36, width // 30)
    for gx in range(step, width, step):
        for gy in range(step, height, step):
            draw.ellipse([gx - 1, gy - 1, gx + 1, gy + 1], fill=(226, 232, 240, 20))
    return base


def _fetch_single_tile(
    layer: str,
    tmpl: str,
    z: int,
    tx: int,
    ty: int,
    cache_dir: Path,
    retries: int = 3,
    timeout: float = 8.0,
) -> Image.Image | None:
    cache_path = cache_dir / f"{layer}_{z}_{tx}_{ty}.png"
    if cache_path.is_file() and cache_path.stat().st_size > 200:
        try:
            with Image.open(cache_path) as im:
                return im.convert("RGB")
        except OSError:
            pass
    url = tmpl.format(z=z, x=tx, y=ty)
    import time as _time

    for attempt in range(max(1, int(retries))):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "VeloCut/2.0 (cycling-vlog-studio)"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
            if len(raw) < 200:
                continue
            with Image.open(BytesIO(raw)) as im:
                rgb = im.convert("RGB")
            cache_dir.mkdir(parents=True, exist_ok=True)
            try:
                tmp_path = cache_path.with_name(f".tmp_{cache_path.name}")
                rgb.save(tmp_path, format="PNG")
                tmp_path.replace(cache_path)
            except OSError:
                pass
            return rgb
        except Exception:
            if attempt + 1 < retries:
                _time.sleep(0.35 * (attempt + 1))
    return None


def _build_route_basemap(
    points: list[dict[str, Any]],
    width: int,
    height: int,
    tile_cache_dir: Path | None = None,
    use_basemap: bool = True,
    fill_screen: bool = True,
) -> tuple[Image.Image, list[tuple[float, float]], bool]:
    """构建带真实浅暗地图底图（水系道路 + 微弱山体阴影）与精准 Web-Mercator 投影轨迹点。

    采用高一级瓦片 + 连续比例缩放，使轨迹大胆铺满画面同时保持高分辨率水系纹理。
    返回: (bg_canvas_rgb, projected_coords, basemap_used)
    """
    raw = [
        (float(p["lat"]), float(p["lon"]))
        for p in points
        if p.get("lat") is not None and p.get("lon") is not None
    ]
    if len(raw) < 2 or not use_basemap:
        return _build_fallback_topo_canvas(width, height), _normalize_route_coords(points, width, height), False

    lats = [p[0] for p in raw]
    lons = [p[1] for p in raw]
    min_lat, max_lat = min(lats), max(lats)
    min_lon, max_lon = min(lons), max(lons)

    # 目标让轨迹大胆铺满全屏（隐藏底部指标时占高 ~78%、宽 ~84%；保留指标时占高 ~56%）
    target_w = width * (0.84 if fill_screen else 0.64)
    target_h = height * (0.76 if fill_screen else 0.54)
    y_anchor = 0.54 if fill_screen else 0.49

    # 选择使原生瓦片像素 >= 目标尺寸的更高一级整数缩放级（避免放大发虚）
    best_z = 11
    for z in range(8, 16):
        wx0, wy1 = _latlon_to_world_px(min_lat, min_lon, z, 256)
        wx1, wy0 = _latlon_to_world_px(max_lat, max_lon, z, 256)
        span_x = max(1.0, wx1 - wx0)
        span_y = max(1.0, wy1 - wy0)
        best_z = z
        if span_x >= target_w * 0.72 or span_y >= target_h * 0.72:
            break

    wx0, wy1 = _latlon_to_world_px(min_lat, min_lon, best_z, 256)
    wx1, wy0 = _latlon_to_world_px(max_lat, max_lon, best_z, 256)
    span_x = max(1.0, wx1 - wx0)
    span_y = max(1.0, wy1 - wy0)
    fit_scale = min(target_w / span_x, target_h / span_y)
    # 防止极小轨迹过度放大超过 2.2x
    fit_scale = min(2.2, max(0.35, fit_scale))

    cx_w = (wx0 + wx1) / 2.0
    cy_w = (wy0 + wy1) / 2.0
    view_w_world = width / fit_scale
    view_h_world = height / fit_scale
    vx0 = cx_w - view_w_world * 0.50
    vy0 = cy_w - view_h_world * y_anchor

    max_tile = (1 << best_z) - 1
    tx0 = max(0, int(math.floor(vx0 / 256.0)))
    tx1 = min(max_tile, int(math.floor((vx0 + view_w_world) / 256.0)))
    ty0 = max(0, int(math.floor(vy0 / 256.0)))
    ty1 = min(max_tile, int(math.floor((vy0 + view_h_world) / 256.0)))

    n_tiles = (tx1 - tx0 + 1) * (ty1 - ty0 + 1)
    if n_tiles <= 0 or n_tiles > 80 or tile_cache_dir is None:
        return _build_fallback_topo_canvas(width, height), _normalize_route_coords(points, width, height), False

    coords_jobs = [(tx, ty) for tx in range(tx0, tx1 + 1) for ty in range(ty0, ty1 + 1)]
    dark_tiles: dict[tuple[int, int], Image.Image] = {}
    hill_tiles: dict[tuple[int, int], Image.Image] = {}

    with ThreadPoolExecutor(max_workers=6) as pool:
        dark_futs = {
            (tx, ty): pool.submit(_fetch_single_tile, "esri_dark", _ESRI_DARK_GRAY_URL, best_z, tx, ty, tile_cache_dir)
            for tx, ty in coords_jobs
        }
        hill_futs = {
            (tx, ty): pool.submit(_fetch_single_tile, "esri_hill", _ESRI_HILLSHADE_DARK_URL, best_z, tx, ty, tile_cache_dir)
            for tx, ty in coords_jobs
        }
        for key, fut in dark_futs.items():
            im = fut.result()
            if im is not None:
                dark_tiles[key] = im
        for key, fut in hill_futs.items():
            im = fut.result()
            if im is not None:
                hill_tiles[key] = im

    # 对并发阶段偶发失败/限流的瓦片做串行补拉，严禁拼出带黑块缺口的底图
    for tx, ty in coords_jobs:
        if (tx, ty) not in dark_tiles:
            im = _fetch_single_tile(
                "esri_dark", _ESRI_DARK_GRAY_URL, best_z, tx, ty, tile_cache_dir, retries=3, timeout=10.0
            )
            if im is not None:
                dark_tiles[(tx, ty)] = im
        if (tx, ty) not in hill_tiles:
            im = _fetch_single_tile(
                "esri_hill", _ESRI_HILLSHADE_DARK_URL, best_z, tx, ty, tile_cache_dir, retries=2, timeout=10.0
            )
            if im is not None:
                hill_tiles[(tx, ty)] = im

    if len(dark_tiles) < n_tiles:
        return _build_fallback_topo_canvas(width, height), _normalize_route_coords(points, width, height), False

    grid_w = (tx1 - tx0 + 1) * 256
    grid_h = (ty1 - ty0 + 1) * 256
    dark_canvas = Image.new("RGB", (grid_w, grid_h), (26, 30, 36))
    hill_canvas = Image.new("RGB", (grid_w, grid_h), (64, 64, 64))
    for (tx, ty), im in dark_tiles.items():
        dark_canvas.paste(im, ((tx - tx0) * 256, (ty - ty0) * 256))
    for (tx, ty), im in hill_tiles.items():
        hill_canvas.paste(im, ((tx - tx0) * 256, (ty - ty0) * 256))

    ox0 = vx0 - tx0 * 256.0
    oy0 = vy0 - ty0 * 256.0
    ox1 = ox0 + view_w_world
    oy1 = oy0 + view_h_world
    dark_crop = dark_canvas.transform(
        (width, height),
        Image.Transform.EXTENT,
        (ox0, oy0, ox1, oy1),
        resample=Image.Resampling.BICUBIC,
    )
    if len(hill_tiles) == n_tiles:
        hill_crop = hill_canvas.transform(
            (width, height),
            Image.Transform.EXTENT,
            (ox0, oy0, ox1, oy1),
            resample=Image.Resampling.BICUBIC,
        )
        blended = Image.blend(dark_crop, hill_crop, alpha=0.22)
    else:
        blended = dark_crop

    # 电影浅暗青灰调色：更深邃克制的底图，让水系/山脊若隐若现、发光橙轨迹成为绝对视觉焦点
    arr = np.asarray(blended, dtype=np.float32)
    arr = (arr - 52.0) * 1.05 + 21.0
    arr = np.clip(arr, 5.0, 84.0)
    r_ch = np.clip(arr[:, :, 0] * 0.46, 5.0, 52.0)
    g_ch = np.clip(arr[:, :, 1] * 0.55, 7.0, 62.0)
    b_ch = np.clip(arr[:, :, 2] * 0.70 + 2.0, 10.0, 78.0)
    toned = Image.fromarray(np.stack([r_ch, g_ch, b_ch], axis=-1).astype(np.uint8), mode="RGB")

    # 叠一层柔和深海暗角，边缘自然融入电影黑边
    vig_mask = _make_radial_vignette_mask(width, height, inner_alpha=0.14, outer_alpha=0.90)
    dark_edge = Image.new("RGB", (width, height), (6, 8, 13))
    toned.paste(dark_edge, (0, 0), vig_mask)

    projected: list[tuple[float, float]] = []
    for lat, lon in raw:
        px, py = _latlon_to_world_px(lat, lon, best_z, 256)
        projected.append(((px - vx0) * fit_scale, (py - vy0) * fit_scale))

    return toned, projected, True


def _draw_glowing_route_layer(
    coords: list[tuple[float, float]],
    width: int,
    height: int,
    progress: float,
    pulse_phase: float = 0.0,
    ss: int = 2,
    ghost_alpha: int = 62,
    glow_scale: float = 1.0,
) -> Image.Image:
    """在 2x 超采样 RGBA 层绘制丝滑抗锯齿发光轨迹、翠绿起点标与动态发光彗星头。"""
    sw, sh = width * ss, height * ss
    layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer, "RGBA")
    sc = [(x * ss, y * ss) for x, y in coords]

    if len(sc) >= 2 and ghost_alpha > 0:
        draw.line(sc, fill=(148, 163, 184, ghost_alpha), width=max(2, int(round(sw / 460.0))), joint="curve")

    p = max(0.0, min(1.0, progress))
    if len(sc) >= 2 and p > 0.002:
        exact_pos = p * (len(sc) - 1)
        idx_int = min(len(sc) - 1, int(math.floor(exact_pos)))
        frac = exact_pos - idx_int
        active = list(sc[: idx_int + 1])
        if idx_int < len(sc) - 1 and frac > 1e-4:
            x0, y0 = sc[idx_int]
            x1, y1 = sc[idx_int + 1]
            active.append((x0 + (x1 - x0) * frac, y0 + (y1 - y0) * frac))

        if len(active) >= 2:
            w_outer = max(6, int(round(sw / 135.0 * glow_scale)))
            w_mid = max(4, int(round(sw / 215.0 * glow_scale)))
            w_core = max(3, int(round(sw / 340.0 * glow_scale)))
            w_fil = max(1, int(round(sw / 720.0 * glow_scale)))
            draw.line(active, fill=(249, 115, 22, 34), width=w_outer, joint="curve")
            draw.line(active, fill=(249, 115, 22, 88), width=w_mid, joint="curve")
            draw.line(active, fill=(249, 115, 22, 245), width=w_core, joint="curve")
            draw.line(active, fill=(255, 243, 224, 210), width=w_fil, joint="curve")

        # 翠绿起点标记（带柔和外环）
        sx, sy = active[0]
        r0 = max(5, int(round(sw / 250.0)))
        draw.ellipse([sx - r0 * 1.9, sy - r0 * 1.9, sx + r0 * 1.9, sy + r0 * 1.9], fill=(16, 185, 129, 55))
        draw.ellipse(
            [sx - r0, sy - r0, sx + r0, sy + r0],
            fill=(16, 185, 129, 255),
            outline=(255, 255, 255, 235),
            width=max(2, ss),
        )

        # 动态发光推进彗星头（带柔和呼吸光圈）
        cx, cy = active[-1]
        pulse = 1.0 + 0.16 * math.sin(pulse_phase * math.tau)
        r1 = max(6, int(round(sw / 210.0)))
        r_halo2 = r1 * 3.1 * pulse
        r_halo1 = r1 * 1.95 * pulse
        draw.ellipse([cx - r_halo2, cy - r_halo2, cx + r_halo2, cy + r_halo2], fill=(249, 115, 22, 42))
        draw.ellipse([cx - r_halo1, cy - r_halo1, cx + r_halo1, cy + r_halo1], fill=(251, 146, 60, 110))
        draw.ellipse(
            [cx - r1, cy - r1, cx + r1, cy + r1],
            fill=(255, 255, 255, 255),
            outline=(249, 115, 22, 255),
            width=max(2, int(round(ss * 1.5))),
        )

    if ss > 1:
        return layer.resize((width, height), resample=Image.Resampling.LANCZOS)
    return layer


def _apply_ken_burns(img: Image.Image, zoom: float, out_w: int, out_h: int) -> Image.Image:
    """在略大于画幅的预渲染底图上做平滑中心微推镜。"""
    iw, ih = img.size
    crop_w = max(2.0, iw / max(1.0, zoom))
    crop_h = max(2.0, ih / max(1.0, zoom))
    x0 = (iw - crop_w) * 0.5
    y0 = (ih - crop_h) * 0.5
    return img.transform(
        (out_w, out_h),
        Image.Transform.EXTENT,
        (x0, y0, x0 + crop_w, y0 + crop_h),
        resample=Image.Resampling.BILINEAR,
    )


def _draw_glass_pill(
    draw: ImageDraw.ImageDraw,
    box: tuple[float, float, float, float],
    alpha_scale: float,
    radius: int = 12,
    accent_top: bool = False,
) -> None:
    a_bg = int(round(142 * alpha_scale))
    a_bd = int(round(48 * alpha_scale))
    draw.rounded_rectangle(box, radius=radius, fill=(10, 14, 24, a_bg), outline=(226, 232, 240, a_bd), width=1)
    if accent_top:
        x0, y0, x1, _ = box
        pad = max(14, int((x1 - x0) * 0.25))
        draw.line([(x0 + pad, y0 + 1), (x1 - pad, y0 + 1)], fill=(249, 115, 22, int(round(190 * alpha_scale))), width=2)


def _draw_route_intro_frame(
    bg_master: Image.Image,
    route_coords: list[tuple[float, float]],
    t_norm: float,
    title: str,
    subtitle: str,
    stats: dict[str, Any],
    width: int,
    height: int,
    master_scale: float,
    show_metrics: bool = True,
) -> Image.Image:
    """绘制单帧电影浅暗底图 + 2x 超采样轨迹生长 + 缓动微推镜 + 磨砂指标胶囊。"""
    # 1. 平滑微推镜（1.00 -> 1.055）
    zoom = master_scale * (1.0 + 0.055 * _ease_out_cubic(t_norm))
    zoom_rel = zoom / master_scale  # 轨迹相对于屏幕中心的对应微放大比例
    frame = _apply_ken_burns(bg_master, zoom, width, height).convert("RGBA")

    # 将基础坐标同步做相同中心微推镜，使轨迹 100% 紧锁在真实地图底图上
    cx_s, cy_s = width * 0.5, height * 0.5
    cam_coords = [((x - cx_s) * zoom_rel + cx_s, (y - cy_s) * zoom_rel + cy_s) for x, y in route_coords]

    # 2. 轨迹生长曲线（0.05 -> 0.86 更舒展丝滑走完，0.86 -> 1.00 完成态呼吸驻留便于优雅溶入数据卡）
    route_t = max(0.0, min(1.0, (t_norm - 0.05) / 0.81))
    route_p = _ease_in_out_cubic(route_t)
    route_layer = _draw_glowing_route_layer(
        cam_coords,
        width=width,
        height=height,
        progress=route_p,
        pulse_phase=t_norm * 2.6,
        ss=2,
        ghost_alpha=int(round(62 * _ease_out_cubic(min(1.0, t_norm / 0.18)))),
        glow_scale=1.22 if not show_metrics else 1.0,
    )
    frame = Image.alpha_composite(frame, route_layer)

    # 3. 顶部标题 + 中心橙光分隔线 + 副标题（缓动上浮淡入）
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")

    f_title = _load_font(max(30, int(height * 0.052)), cjk=True)
    f_sub = _load_font(max(15, int(height * 0.021)), cjk=True)
    f_num = _load_font(max(24, int(height * 0.039)), cjk=False)
    f_lbl = _load_font(max(11, int(height * 0.0155)), cjk=False)

    title_e = _ease_out_cubic(min(1.0, t_norm / 0.22))
    title_dy = int(round((1.0 - title_e) * height * 0.022))
    tb = draw.textbbox((0, 0), title, font=f_title)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    tx = (width - tw) // 2
    ty = int(height * 0.068) + title_dy
    # 柔和文字阴影确保高对比可读
    draw.text((tx, ty + 2), title, font=f_title, fill=(4, 7, 12, int(round(165 * title_e))))
    draw.text((tx, ty), title, font=f_title, fill=(248, 250, 252, int(round(248 * title_e))))

    # 中心展开橙光细线
    line_e = _ease_out_cubic(max(0.0, min(1.0, (t_norm - 0.06) / 0.24)))
    half_line = int(round(width * 0.068 * line_e))
    line_y = ty + th + int(height * 0.017)
    if half_line > 1:
        draw.line(
            [(width // 2 - half_line, line_y), (width // 2 + half_line, line_y)],
            fill=(249, 115, 22, int(round(230 * line_e))),
            width=max(2, height // 360),
        )

    if subtitle:
        sub_e = _ease_out_cubic(max(0.0, min(1.0, (t_norm - 0.10) / 0.24)))
        sb = draw.textbbox((0, 0), subtitle, font=f_sub)
        sx_t = (width - (sb[2] - sb[0])) // 2
        sy_t = line_y + int(height * 0.014) + int(round((1.0 - sub_e) * height * 0.012))
        draw.text((sx_t, sy_t), subtitle, font=f_sub, fill=(186, 200, 218, int(round(225 * sub_e))))

    # 4. 底部三枚半透明暗玻璃数据胶囊（当紧跟数据卡时可隐藏避免重复）
    if show_metrics:
        dist_km = float(stats.get("total_distance_km") or 0.0) * route_p
        asc_m = float(stats.get("total_ascent_m") or 0.0) * route_p
        max_spd = float(stats.get("max_speed_kmh") or 0.0) * route_p
        metrics = [
            ("DISTANCE", f"{dist_km:.1f} km"),
            ("ELEVATION GAIN", f"+{asc_m:.0f} m"),
            ("MAX SPEED", f"{max_spd:.1f} km/h"),
        ]
        pill_w = int(width * 0.215)
        pill_h = int(height * 0.125)
        gap = int(width * 0.028)
        total_w = 3 * pill_w + 2 * gap
        start_x = (width - total_w) // 2
        base_y = int(height * 0.805)

        for i, (lbl, val) in enumerate(metrics):
            stagger = 0.08 + i * 0.055
            pe = _ease_out_cubic(max(0.0, min(1.0, (t_norm - stagger) / 0.22)))
            if pe <= 0.01:
                continue
            dy = int(round((1.0 - pe) * height * 0.025))
            px0 = start_x + i * (pill_w + gap)
            py0 = base_y + dy
            _draw_glass_pill(draw, (px0, py0, px0 + pill_w, py0 + pill_h), alpha_scale=pe, radius=max(10, height // 64), accent_top=(i == 0))

            cx_m = px0 + pill_w // 2
            lb = draw.textbbox((0, 0), lbl, font=f_lbl)
            vb = draw.textbbox((0, 0), val, font=f_num)
            draw.text(
                (cx_m - (lb[2] - lb[0]) // 2, py0 + int(pill_h * 0.19)),
                lbl,
                font=f_lbl,
                fill=(158, 174, 196, int(round(215 * pe))),
            )
            draw.text(
                (cx_m - (vb[2] - vb[0]) // 2, py0 + int(pill_h * 0.46)),
                val,
                font=f_num,
                fill=(255, 255, 255, int(round(248 * pe))),
            )

    out = Image.alpha_composite(frame, overlay).convert("RGB")
    return out


def _draw_summary_outro_frame(
    bg_master: Image.Image,
    elev_norm: list[float],
    t_norm: float,
    head_text: str,
    metrics: list[tuple[str, float, str, str]],
    bgm_credit: str,
    width: int,
    height: int,
    master_scale: float,
) -> Image.Image:
    """绘制单帧动态片尾账单卡（浅底图轨迹呼应 + 错峰玻璃卡片 + 数字滚动 + 迷你海拔曲线）。"""
    # 轻微缓缓拉远（1.045 -> 1.00），与开场微推镜形成首尾电影呼应！
    zoom = master_scale * (1.045 - 0.045 * _ease_out_cubic(t_norm))
    frame = _apply_ken_burns(bg_master, zoom, width, height).convert("RGBA")
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")

    f_title = _load_font(max(26, int(height * 0.044)), cjk=True)
    f_num = _load_font(max(26, int(height * 0.044)), cjk=False)
    f_lbl = _load_font(max(12, int(height * 0.016)), cjk=False)
    f_cred = _load_font(max(13, int(height * 0.018)), cjk=True)

    # 1. 顶部标题与展开橙线
    head_e = _ease_out_cubic(min(1.0, t_norm / 0.24))
    hb = draw.textbbox((0, 0), head_text, font=f_title)
    hw, hh = hb[2] - hb[0], hb[3] - hb[1]
    hx = (width - hw) // 2
    hy = int(height * 0.165) + int(round((1.0 - head_e) * height * 0.022))
    draw.text((hx, hy + 2), head_text, font=f_title, fill=(4, 7, 12, int(round(160 * head_e))))
    draw.text((hx, hy), head_text, font=f_title, fill=(248, 250, 252, int(round(248 * head_e))))

    line_e = _ease_out_cubic(max(0.0, min(1.0, (t_norm - 0.06) / 0.24)))
    half_l = int(round(width * 0.075 * line_e))
    ly = hy + hh + int(height * 0.024)
    if half_l > 1:
        draw.line(
            [(width // 2 - half_l, ly), (width // 2 + half_l, ly)],
            fill=(249, 115, 22, int(round(235 * line_e))),
            width=max(2, height // 320),
        )

    # 2. 四枚错峰上浮半透明数据卡片 + 丝滑数字计数
    n_cards = len(metrics)
    card_w = int(width * 0.195)
    card_h = int(height * 0.165)
    gap = int(width * 0.022)
    total_w = n_cards * card_w + max(0, n_cards - 1) * gap
    start_x = (width - total_w) // 2
    cy = int(height * 0.355)

    for i, (lbl, target_val, fmt_str, static_fallback) in enumerate(metrics):
        stagger = 0.08 + i * 0.065
        ce = _ease_out_cubic(max(0.0, min(1.0, (t_norm - stagger) / 0.28)))
        if ce <= 0.01:
            continue
        count_e = _ease_out_cubic(max(0.0, min(1.0, (t_norm - stagger) / 0.42)))
        val_txt = fmt_str.format(target_val * count_e) if target_val is not None else static_fallback
        dy = int(round((1.0 - ce) * height * 0.028))
        x0 = start_x + i * (card_w + gap)
        y0 = cy + dy
        _draw_glass_pill(draw, (x0, y0, x0 + card_w, y0 + card_h), alpha_scale=ce, radius=max(12, height // 56), accent_top=(i == 0))

        cx = x0 + card_w // 2
        lb = draw.textbbox((0, 0), lbl, font=f_lbl)
        vb = draw.textbbox((0, 0), val_txt, font=f_num)
        draw.text(
            (cx - (lb[2] - lb[0]) // 2, y0 + int(card_h * 0.22)),
            lbl,
            font=f_lbl,
            fill=(158, 174, 196, int(round(215 * ce))),
        )
        draw.text(
            (cx - (vb[2] - vb[0]) // 2, y0 + int(card_h * 0.49)),
            val_txt,
            font=f_num,
            fill=(255, 255, 255, int(round(248 * ce))),
        )

    # 3. 迷你海拔剖面生长折线（若有海拔数据）
    if len(elev_norm) >= 8:
        ep_e = _ease_in_out_cubic(max(0.0, min(1.0, (t_norm - 0.16) / 0.48)))
        ep_a = _ease_out_cubic(max(0.0, min(1.0, (t_norm - 0.14) / 0.24)))
        if ep_e > 0.02:
            prof_w = int(width * 0.56)
            prof_h = int(height * 0.09)
            px0 = (width - prof_w) // 2
            py_base = int(height * 0.695)
            end_i = max(2, int(round(ep_e * (len(elev_norm) - 1))) + 1)
            pts_p: list[tuple[float, float]] = []
            for idx in range(end_i):
                fx = idx / float(len(elev_norm) - 1)
                pts_p.append((px0 + fx * prof_w, py_base - elev_norm[idx] * prof_h))
            if len(pts_p) >= 2:
                poly = [(pts_p[0][0], py_base)] + pts_p + [(pts_p[-1][0], py_base)]
                draw.polygon(poly, fill=(249, 115, 22, int(round(42 * ep_a))))
                draw.line(pts_p, fill=(249, 115, 22, int(round(210 * ep_a))), width=max(2, height // 360), joint="curve")
                draw.line(
                    [(px0, py_base), (px0 + prof_w, py_base)],
                    fill=(148, 163, 184, int(round(70 * ep_a))),
                    width=1,
                )

    # 4. 底部 CC-BY 音乐署名
    if bgm_credit.strip():
        cred_e = _ease_out_cubic(max(0.0, min(1.0, (t_norm - 0.24) / 0.28)))
        cb = draw.textbbox((0, 0), bgm_credit.strip(), font=f_cred)
        draw.text(
            ((width - (cb[2] - cb[0])) // 2, int(height * 0.82)),
            bgm_credit.strip(),
            font=f_cred,
            fill=(164, 178, 198, int(round(205 * cred_e))),
        )

    return Image.alpha_composite(frame, overlay).convert("RGB")


def _load_episode_telemetry(episode_name: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name)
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
    return points, stats


def render_route_intro_clip(
    episode_name: str,
    width: int,
    height: int,
    fps: int,
    out_mp4: Path,
    duration_sec: float = 4.5,
    title: str | None = None,
    subtitle: str | None = None,
    progress_cb: Callable[[str, float], None] | None = None,
    fade_out: bool = True,
    use_basemap: bool = True,
    show_metrics: bool = True,
) -> dict[str, Any]:
    """用 PIL + FFmpeg 管道渲染带浅暗真实底图、缓动微推镜与 2x 超采样发光 GPS 轨迹的电影开场动画。"""
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    assert_not_raw_write(out_mp4, raw_dirs=raw_dirs)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    points, stats = _load_episode_telemetry(episode_name)
    tile_cache_dir = ep_dir / "02_work" / "route_intro" / "tile_cache"

    # 预渲染 1.08x 浅暗地图底图（无损支撑 1.055x 缓动推镜），不显示底部胶囊时让轨迹大胆铺满全屏
    master_scale = 1.08
    mw = int(round(width * master_scale))
    mh = int(round(height * master_scale))
    bg_master, raw_coords_master, basemap_used = _build_route_basemap(
        points, mw, mh, tile_cache_dir=tile_cache_dir, use_basemap=use_basemap, fill_screen=(not show_metrics)
    )
    # 将 master 坐标映射到标准画幅坐标并按弧长均匀重采样，轨迹匀速丝滑
    sx_off = (mw - width) * 0.5
    sy_off = (mh - height) * 0.5
    base_coords = [(x - sx_off, y - sy_off) for x, y in raw_coords_master]
    smooth_coords = _resample_arc_length(base_coords, target_n=400)

    t_main = (title or episode_name.replace("_", " ")).strip()
    t_sub = (subtitle or "ROUTE STORY · VELOCUT").strip()
    n_frames = max(fps, int(round(duration_sec * fps)))
    dur_s = n_frames / float(fps)

    env = detect_environment()
    hw_enc = preferred_h264_hw_encoder(env.get("ffmpeg", {}).get("hw_encoders", []))
    enc = (
        h264_hw_args(hw_enc, "18M")
        if hw_enc
        else ["-c:v", "libx264", "-preset", "fast", "-crf", "16"]
    )

    vf_parts = [
        "setsar=1",
        "fade=t=in:st=0:d=0.45",
    ]
    if fade_out:
        vf_parts.append(f"fade=t=out:st={max(0.0, dur_s - 0.50):.3f}:d=0.50")
    vf_parts.extend(
        [
            "scale=in_range=full:out_range=tv:out_color_matrix=bt709",
            "format=yuv420p",
        ]
    )

    pix_fmt_args = [] if "-pix_fmt" in enc else ["-pix_fmt", "yuv420p"]
    cmd = [
        FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{width}x{height}", "-r", str(fps), "-i", "pipe:0",
        "-f", "lavfi", "-t", f"{dur_s:.6f}", "-i", "anullsrc=r=48000:cl=stereo",
        "-map", "0:v:0", "-map", "1:a:0",
        "-frames:v", str(n_frames),
        "-vf", ",".join(vf_parts),
        "-video_track_timescale", str(fps * 1000),
        *enc,
        *pix_fmt_args,
        "-color_primaries", "bt709",
        "-color_trc", "bt709",
        "-colorspace", "bt709",
        "-color_range", "tv",
        "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2",
        str(out_mp4),
    ]
    if _config.is_cancelled(episode_name):
        raise RuntimeError("任务已被用户中止")
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    drain_thread, stderr_chunks = _config.start_pipe_drainer(proc.stderr)
    _config.register_subprocess(episode_name, proc)
    assert proc.stdin is not None
    preview_png = out_mp4.with_suffix(".png")
    try:
        try:
            for f_idx in range(n_frames):
                if _config.is_cancelled(episode_name):
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    raise RuntimeError("任务已被用户中止")
                t_norm = f_idx / float(max(1, n_frames - 1))
                frame_img = _draw_route_intro_frame(
                    bg_master=bg_master,
                    route_coords=smooth_coords,
                    t_norm=t_norm,
                    title=t_main,
                    subtitle=t_sub,
                    stats=stats,
                    width=width,
                    height=height,
                    master_scale=master_scale,
                    show_metrics=show_metrics,
                )
                if f_idx == int(n_frames * 0.72):
                    frame_img.save(preview_png, format="PNG")
                try:
                    proc.stdin.write(frame_img.tobytes())
                except OSError as exc:
                    if isinstance(exc, BrokenPipeError) or exc.errno in (errno.EPIPE, errno.EINVAL):
                        break
                    raise
                if f_idx % max(1, fps) == 0:
                    emit_progress(progress_cb, int(100 * f_idx / n_frames), f"渲染动态底图轨迹开场 {f_idx}/{n_frames} 帧...")
        finally:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
                proc.stdin = None
        rc = proc.wait()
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
        _config.unregister_subprocess(episode_name, proc)
    if _config.is_cancelled(episode_name):
        out_mp4.unlink(missing_ok=True)
        raise RuntimeError("任务已被用户中止")
    err = b"".join(stderr_chunks).decode("utf-8", errors="ignore")
    if rc != 0:
        raise RuntimeError(f"动态轨迹开场渲染失败（rc={rc}）：{err}")

    return {
        "rel_path": safe_rel_path(out_mp4),
        "preview_png_rel": safe_rel_path(preview_png) if preview_png.is_file() else "",
        "duration_sec": round(dur_s, 3),
        "width": width,
        "height": height,
        "basemap_used": basemap_used,
    }


def render_summary_outro_clip(
    episode_name: str,
    width: int,
    height: int,
    fps: int,
    out_mp4: Path,
    duration_sec: float = 4.0,
    bgm_credit: str = "",
    fade_in: bool = True,
    fade_out: bool = True,
    use_basemap: bool = True,
    heading_suffix: str = "RIDE SUMMARY",
) -> dict[str, Any]:
    """渲染动态电影片尾骑行数据总结账单卡（浅底图轨迹呼应 + 错峰玻璃卡片 + 滚动计数 + 海拔剖面）。"""
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    assert_not_raw_write(out_mp4, raw_dirs=raw_dirs)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    points, stats = _load_episode_telemetry(episode_name)
    shotlist, _ = load_shotlist(episode_name)
    inv = load_json(ep_dir / "01_analysis" / "media_inventory.json", default={}) or {}

    # 优先按当前分镜单实际选用的精选素材数计数，修复此前误显原片总数的偏差
    if isinstance(shotlist, dict) and shotlist.get("shots"):
        used_clips_n = len({str(s.get("clip_id") or s.get("filename") or "") for s in shotlist["shots"] if s})
    else:
        used_clips_n = len(inv.get("clips", []))

    # 预渲染片尾浅暗柔焦底图 + 完整路线呼应剪影
    master_scale = 1.06
    mw = int(round(width * master_scale))
    mh = int(round(height * master_scale))
    tile_cache_dir = ep_dir / "02_work" / "route_intro" / "tile_cache"
    bg_raw, raw_coords_master, basemap_used = _build_route_basemap(
        points, mw, mh, tile_cache_dir=tile_cache_dir, use_basemap=use_basemap
    )
    # 片尾底图压更深并柔和散焦，叠加低透明度完整发光轨迹作为背景视觉呼应
    bg_soft = bg_raw.filter(ImageFilter.GaussianBlur(radius=max(1.5, width / 640.0)))
    bg_soft = ImageEnhance.Brightness(bg_soft).enhance(0.58)
    route_echo = _draw_glowing_route_layer(
        _resample_arc_length(raw_coords_master, target_n=280),
        width=mw,
        height=mh,
        progress=1.0,
        pulse_phase=0.0,
        ss=1,
        ghost_alpha=24,
        glow_scale=1.15,
    )
    # 压低轨迹呼应层的透明度（~24%）避免干扰文字阅读
    r_ch, g_ch, b_ch, a_ch = route_echo.split()
    a_ch = a_ch.point(lambda v: int(v * 0.24))
    route_echo_dim = Image.merge("RGBA", (r_ch, g_ch, b_ch, a_ch))
    bg_master = Image.alpha_composite(bg_soft.convert("RGBA"), route_echo_dim).convert("RGB")
    vig_outro = _make_radial_vignette_mask(mw, mh, inner_alpha=0.22, outer_alpha=0.92)
    bg_master.paste(Image.new("RGB", (mw, mh), (7, 10, 16)), (0, 0), vig_outro)

    # 准备迷你海拔剖面曲线（采样 96 点）
    elevs = [float(p["elevation_m"]) for p in points if p.get("elevation_m") is not None]
    elev_norm: list[float] = []
    if len(elevs) >= 8:
        idxs = np.linspace(0, len(elevs) - 1, 96).astype(int)
        sampled = [elevs[i] for i in idxs]
        lo, hi = min(sampled), max(sampled)
        span = max(1.0, hi - lo)
        elev_norm = [(v - lo) / span for v in sampled]

    # 4 项核心指标（若有心率则展示 AVG HR，否则展示实际精选 HIGHLIGHTS 素材数）
    def _num(val: Any) -> float | None:
        try:
            return float(val) if val is not None else None
        except (TypeError, ValueError):
            return None

    dist_v = _num(stats.get("total_distance_km"))
    asc_v = _num(stats.get("total_ascent_m"))
    spd_v = _num(stats.get("max_speed_kmh"))
    hr_v = _num(stats.get("avg_hr"))

    fourth_metric = (
        ("AVG HEART RATE", hr_v, "{:.0f} bpm", "-- bpm")
        if hr_v is not None and hr_v > 40
        else ("HIGHLIGHTS", float(used_clips_n), "{:.0f} clips", f"{used_clips_n} clips")
    )
    metrics = [
        ("TOTAL DISTANCE", dist_v, "{:.1f} km", "-- km"),
        ("ELEVATION GAIN", asc_v, "+{:.0f} m", "-- m"),
        ("MAX SPEED", spd_v, "{:.1f} km/h", "-- km/h"),
        fourth_metric,
    ]
    head_text = f"{episode_name.replace('_', ' ')} · {heading_suffix}".strip()

    n_frames = max(fps, int(round(duration_sec * fps)))
    dur_s = n_frames / float(fps)
    env = detect_environment()
    hw_enc = preferred_h264_hw_encoder(env.get("ffmpeg", {}).get("hw_encoders", []))
    enc = (
        h264_hw_args(hw_enc, "18M")
        if hw_enc
        else ["-c:v", "libx264", "-preset", "fast", "-crf", "16"]
    )

    vf_parts = ["setsar=1"]
    if fade_in:
        vf_parts.append("fade=t=in:st=0:d=0.45")
    if fade_out:
        vf_parts.append(f"fade=t=out:st={max(0.0, dur_s - 0.85):.3f}:d=0.85")
    vf_parts.extend(
        [
            "scale=in_range=full:out_range=tv:out_color_matrix=bt709",
            "format=yuv420p",
        ]
    )

    pix_fmt_args = [] if "-pix_fmt" in enc else ["-pix_fmt", "yuv420p"]
    cmd = [
        FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{width}x{height}", "-r", str(fps), "-i", "pipe:0",
        "-f", "lavfi", "-t", f"{dur_s:.6f}", "-i", "anullsrc=r=48000:cl=stereo",
        "-map", "0:v:0", "-map", "1:a:0",
        "-frames:v", str(n_frames),
        "-vf", ",".join(vf_parts),
        "-video_track_timescale", str(fps * 1000),
        *enc,
        *pix_fmt_args,
        "-color_primaries", "bt709",
        "-color_trc", "bt709",
        "-colorspace", "bt709",
        "-color_range", "tv",
        "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2",
        str(out_mp4),
    ]
    if _config.is_cancelled(episode_name):
        raise RuntimeError("任务已被用户中止")
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    drain_thread, stderr_chunks = _config.start_pipe_drainer(proc.stderr)
    _config.register_subprocess(episode_name, proc)
    assert proc.stdin is not None
    card_png = out_mp4.with_suffix(".png")
    try:
        try:
            for f_idx in range(n_frames):
                if _config.is_cancelled(episode_name):
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    raise RuntimeError("任务已被用户中止")
                t_norm = f_idx / float(max(1, n_frames - 1))
                frame_img = _draw_summary_outro_frame(
                    bg_master=bg_master,
                    elev_norm=elev_norm,
                    t_norm=t_norm,
                    head_text=head_text,
                    metrics=metrics,
                    bgm_credit=bgm_credit,
                    width=width,
                    height=height,
                    master_scale=master_scale,
                )
                if f_idx == int(n_frames * 0.72):
                    frame_img.save(card_png, format="PNG")
                try:
                    proc.stdin.write(frame_img.tobytes())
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
        rc = proc.wait()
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
        _config.unregister_subprocess(episode_name, proc)
    if _config.is_cancelled(episode_name):
        out_mp4.unlink(missing_ok=True)
        raise RuntimeError("任务已被用户中止")
    err = b"".join(stderr_chunks).decode("utf-8", errors="ignore")
    if rc != 0:
        raise RuntimeError(f"片尾总结账单卡渲染失败（rc={rc}）：{err}")

    return {
        "rel_path": safe_rel_path(out_mp4),
        "preview_png_rel": safe_rel_path(card_png) if card_png.is_file() else "",
        "duration_sec": round(dur_s, 3),
        "basemap_used": basemap_used,
    }
