"""VeloCut 5 套电影/赛事级高颜值骑行 HUD 透明叠层渲染引擎（纯 PIL 2x 超采样 + 3s 平滑滤波 + FFmpeg Alpha 管道，零额外依赖）。"""

from __future__ import annotations

import copy
import errno
import math
import subprocess
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from pipeline import config as _config
from pipeline.config import (
    system_font_candidates,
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

# 5 套电影 / 职业赛事级内置骑行 HUD 皮肤目录
HUD_THEMES: list[dict[str, Any]] = [
    {
        "id": "safa_minimal",
        "name": "SAFA 极简电影底栏",
        "short_name": "SAFA 极简",
        "subtitle": "无边框底部暗角 · 超大凝体速度 + 橙色发光 GPS 轨迹",
        "best_for": "SAFA 高光 / 长途骑游",
        "aspect": "16:9",
        "accent_hex": "#ff5a1f",
    },
    {
        "id": "velon_peloton",
        "name": "环法 / Velon 职业赛事条",
        "short_name": "Velon 赛事条",
        "subtitle": "磨砂播报长条 · 功率 W/kg + 心率区间 + 彩色坡度海拔剖面",
        "best_for": "KOM 爬坡 / 竞速沉浸",
        "aspect": "16:9",
        "accent_hex": "#38bdf8",
    },
    {
        "id": "norcal_crit",
        "name": "NorCal 绕圈赛数据舱",
        "short_name": "NorCal 数据舱",
        "subtitle": "左下战术数据卡 · Z1–Z7 七段功率条 + 右下高反差绕圈轨迹",
        "best_for": "团骑拉扯 / 绕圈冲刺",
        "aspect": "16:9",
        "accent_hex": "#f59e0b",
    },
    {
        "id": "alpine_arc",
        "name": "F1 / MotoGP 极速放坡弧形表",
        "short_name": "F1 放坡弧表",
        "subtitle": "2x 抗锯齿 240° 速度弧 + 实时坡度倾角线 + 下坡落差剖面",
        "best_for": "山路压弯 / 高速放坡",
        "aspect": "16:9",
        "accent_hex": "#22d3ee",
    },
    {
        "id": "vertical_pill",
        "name": "9:16 竖屏悬浮磨砂胶囊",
        "short_name": "竖屏悬浮胶囊",
        "subtitle": "避开短视频文案区安全悬浮 · 速度/坡度/心率 + 迷你路线缩影",
        "best_for": "抖音 / 小红书 / Reels",
        "aspect": "9:16 · 通用",
        "accent_hex": "#a855f7",
    },
]

_THEME_ALIASES: dict[str, str] = {
    "kom_race": "velon_peloton",
    "velon": "velon_peloton",
    "norcal": "norcal_crit",
    "crit": "norcal_crit",
    "f1_arc": "alpine_arc",
    "descent_arc": "alpine_arc",
    "reels_pill": "vertical_pill",
}


def normalize_hud_theme(hud_style: str | None) -> str:
    raw = str(hud_style or "safa_minimal").strip().lower()
    mapped = _THEME_ALIASES.get(raw, raw)
    valid = {t["id"] for t in HUD_THEMES}
    return mapped if mapped in valid else "safa_minimal"


def list_hud_themes() -> list[dict[str, Any]]:
    return copy.deepcopy(HUD_THEMES)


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
        "cjk": [fonts_cfg.get("cjk"), "/System/Library/Fonts/STHeiti Medium.ttc"],
    }.get(role, [fonts_cfg.get("fallback"), "/System/Library/Fonts/HelveticaNeue.ttc"])
    order = [*order, *system_font_candidates(role)]

    key = (role, int(size), int(ttc_index))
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


def smooth_timeline_samples(
    timeline_samples: list[dict[str, Any]],
    hud_fps: int = 4,
    window_sec: float = 3.0,
) -> list[dict[str, Any]]:
    """对连续开启 HUD 的时间线遥测样本执行 3 秒滑动平均平滑滤波，防止速度/坡度/功率高频闪烁抖动。"""
    if not timeline_samples:
        return []
    win = max(1, int(round(max(0.25, float(window_sec)) * max(1, int(hud_fps)))))
    numeric_keys = ("speed_kmh", "grade_pct", "power", "hr", "cadence", "elevation_m")
    smoothed = copy.deepcopy(timeline_samples)

    # 切分连续 hud_enabled=True 区间（避免跨镜头/跨片头误平滑）
    n = len(smoothed)
    peak_speed = 0.0
    peak_power = 0.0
    i = 0
    while i < n:
        if smoothed[i].get("hud_enabled", True) is False:
            i += 1
            continue
        j = i
        while j < n and smoothed[j].get("hud_enabled", True) is not False:
            j += 1
        # 对 [i, j) 区间做因果移动平均（当前及过去 win 帧）
        for idx in range(i, j):
            s_cur = smoothed[idx].get("sample") or smoothed[idx]
            if not isinstance(s_cur, dict):
                continue
            lo = max(i, idx - win + 1)
            for k in numeric_keys:
                vals: list[float] = []
                for m in range(lo, idx + 1):
                    sm = timeline_samples[m].get("sample") or timeline_samples[m]
                    if isinstance(sm, dict) and sm.get(k) is not None:
                        try:
                            vals.append(float(sm[k]))
                        except (TypeError, ValueError):
                            pass
                if vals:
                    avg_v = sum(vals) / float(len(vals))
                    if k in ("hr", "power", "cadence"):
                        s_cur[k] = int(round(avg_v))
                    else:
                        s_cur[k] = round(avg_v, 2)
            spd = float(s_cur.get("speed_kmh") or 0.0)
            pwr = float(s_cur.get("power") or 0.0)
            peak_speed = max(peak_speed, spd)
            peak_power = max(peak_power, pwr)
            s_cur["peak_speed_kmh"] = round(peak_speed, 1)
            if peak_power > 0:
                s_cur["peak_power"] = int(round(peak_power))
        i = j

    return smoothed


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


def _grade_accent_color(grade_pct: float) -> tuple[int, int, int, int]:
    """坡度语义色阶：陡坡红 -> 爬坡橙 -> 缓上黄 -> 平路翠绿 -> 放坡极速青。"""
    if grade_pct >= 8.0:
        return (239, 68, 68, 250)
    if grade_pct >= 4.5:
        return (249, 115, 22, 250)
    if grade_pct >= 1.5:
        return (250, 204, 21, 248)
    if grade_pct <= -3.0:
        return (34, 211, 238, 250)
    return (52, 211, 153, 242)


def _power_zone_info(power_w: float, ftp: float = 260.0) -> tuple[int, str, tuple[int, int, int, int]]:
    ratio = power_w / max(120.0, ftp)
    if ratio < 0.55:
        return 1, "Z1 REC", (148, 163, 184, 235)
    if ratio < 0.75:
        return 2, "Z2 END", (56, 189, 248, 245)
    if ratio < 0.90:
        return 3, "Z3 TMP", (52, 211, 153, 245)
    if ratio < 1.05:
        return 4, "Z4 THR", (250, 204, 21, 250)
    if ratio < 1.20:
        return 5, "Z5 VO2", (249, 115, 22, 250)
    if ratio < 1.50:
        return 6, "Z6 ANA", (239, 68, 68, 250)
    return 7, "Z7 NEU", (217, 70, 239, 252)


def _hr_zone_info(hr_bpm: float, max_hr: float = 190.0) -> tuple[int, str, tuple[int, int, int, int]]:
    ratio = hr_bpm / max(150.0, max_hr)
    if ratio < 0.62:
        return 1, "Z1", (148, 163, 184, 235)
    if ratio < 0.72:
        return 2, "Z2", (56, 189, 248, 245)
    if ratio < 0.82:
        return 3, "Z3", (52, 211, 153, 245)
    if ratio < 0.90:
        return 4, "Z4", (255, 90, 31, 250)
    return 5, "Z5", (244, 63, 94, 252)


def _resolve_athlete_profile(
    hud_config: dict[str, Any] | None,
    episode_state: dict[str, Any] | None = None,
) -> dict[str, float]:
    """合并骑手生理画像（VeloTrace 导入画像优先，其次 hud_config，缺省回退 260W / 190bpm / 68kg）。"""
    cfg = hud_config if isinstance(hud_config, dict) else {}
    ftp = float(cfg.get("ftp_w") or 260.0)
    max_hr = float(cfg.get("max_hr_bpm") or 190.0)
    weight_kg = float(cfg.get("rider_weight_kg") or 68.0)

    def _apply_dict(src: Any) -> None:
        nonlocal ftp, max_hr, weight_kg
        if not isinstance(src, dict):
            return
        for key, target in (("ftp", "ftp"), ("max_heart_rate", "max_hr"), ("weight_kg", "weight_kg")):
            raw = src.get(key)
            if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(float(raw)):
                val = float(raw)
                if target == "ftp" and 50.0 <= val <= 1000.0:
                    ftp = val
                elif target == "max_hr" and 100.0 <= val <= 250.0:
                    max_hr = val
                elif target == "weight_kg" and 25.0 <= val <= 250.0:
                    weight_kg = val

    _apply_dict(cfg.get("athlete"))
    if isinstance(episode_state, dict):
        vt = episode_state.get("velotrace")
        if isinstance(vt, dict):
            if isinstance(vt.get("athlete"), dict):
                _apply_dict(vt.get("athlete"))
            elif vt.get("package_file"):
                pkg = load_json(Path(str(vt["package_file"])), default=None)
                if isinstance(pkg, dict) and isinstance(pkg.get("athlete"), dict):
                    _apply_dict(pkg.get("athlete"))
        _apply_dict(episode_state.get("athlete"))

    return {"ftp": ftp, "max_hr": max_hr, "weight_kg": weight_kg}


def _render_route_map_layer(
    projected: list[tuple[float, float]],
    progress_ratio: float,
    box_size: int,
    track_color: tuple[int, int, int, int],
    done_color: tuple[int, int, int, int],
    accent_color: tuple[int, int, int, int],
) -> Image.Image:
    """2x 超采样抗锯齿绘制极简透明路线轮廓 + 已完成高亮线 + 发光白边当前点。"""
    ss = 2
    s_box = box_size * ss
    layer = Image.new("RGBA", (s_box, s_box), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    if len(projected) < 2:
        return layer.resize((box_size, box_size), Image.Resampling.LANCZOS)

    pts = [(p[0] * ss, p[1] * ss) for p in projected]
    line_w = max(3, int(round(box_size * 0.025 * ss)))
    done_w = max(4, int(round(box_size * 0.034 * ss)))

    draw.line(pts, fill=(0, 0, 0, 105), width=line_w + 4, joint="curve")
    draw.line(pts, fill=track_color, width=line_w, joint="curve")

    pr = max(0.0, min(1.0, float(progress_ratio)))
    cur_idx = int(round(pr * (len(pts) - 1)))
    if cur_idx >= 1:
        draw.line(pts[: cur_idx + 1], fill=done_color, width=done_w, joint="curve")

    cx, cy = pts[cur_idx]
    glow_layer = Image.new("RGBA", (s_box, s_box), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow_layer)
    r_glow = max(10, int(round(box_size * 0.072 * ss)))
    gdraw.ellipse(
        [(cx - r_glow, cy - r_glow), (cx + r_glow, cy + r_glow)],
        fill=(accent_color[0], accent_color[1], accent_color[2], 150),
    )
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=4))
    layer = Image.alpha_composite(layer, glow_layer)

    draw = ImageDraw.Draw(layer)
    r_outer = max(6, int(round(box_size * 0.044 * ss)))
    r_inner = max(4, int(round(box_size * 0.028 * ss)))
    draw.ellipse([(cx - r_outer, cy - r_outer), (cx + r_outer, cy + r_outer)], fill=(255, 255, 255, 252))
    draw.ellipse([(cx - r_inner, cy - r_inner), (cx + r_inner, cy + r_inner)], fill=accent_color)

    return layer.resize((box_size, box_size), Image.Resampling.LANCZOS)


def _draw_graded_elevation_widget(
    elev_series: list[float],
    progress_ratio: float,
    box_w: int,
    box_h: int,
    accent: tuple[int, int, int, int],
    show_backdrop: bool = True,
    segment_profile: dict[str, Any] | None = None,
) -> Image.Image:
    """2x 超采样绘制彩色坡度分级海拔剖面图（环法 Velon / 放坡落差风格）。"""
    ss = 2
    sw, sh = box_w * ss, box_h * ss
    layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    if len(elev_series) < 2:
        return layer.resize((box_w, box_h), Image.Resampling.LANCZOS)

    draw = ImageDraw.Draw(layer)
    if show_backdrop:
        draw.rounded_rectangle(
            [(0, 0), (sw - 1, sh - 1)],
            radius=max(10, sh // 9),
            fill=(10, 14, 24, 145),
            outline=(255, 255, 255, 42),
            width=2,
        )

    pad_x = max(14, sw // 18)
    pad_top = max(16, sh // 6)
    pad_bot = max(14, sh // 8)
    usable_w = max(16, sw - 2 * pad_x)
    usable_h = max(16, sh - pad_top - pad_bot)

    emin = min(elev_series)
    emax = max(elev_series)
    espan = max(8.0, emax - emin)
    n = len(elev_series)
    pts: list[tuple[float, float]] = []
    for i, ev in enumerate(elev_series):
        x = pad_x + (i / float(max(1, n - 1))) * usable_w
        y = pad_top + (1.0 - (ev - emin) / espan) * usable_h
        pts.append((x, y))

    # 水平网格细线
    for frac in (0.33, 0.66):
        gy = pad_top + usable_h * frac
        draw.line([(pad_x, gy), (sw - pad_x, gy)], fill=(255, 255, 255, 20), width=1)

    pr = max(0.0, min(1.0, progress_ratio))
    cur_idx = min(n - 1, max(0, int(round(pr * (n - 1)))))

    # 逐段按坡度染色的爬坡剖面柱块（已完成高亮，未完成淡灰）
    base_y = sh - pad_bot
    for i in range(n - 1):
        de = elev_series[i + 1] - elev_series[i]
        if segment_profile:
            if any(lo <= (i + 0.5) / (n - 1) < hi for lo, hi in segment_profile["gaps"]):
                if i % 6 < 3:
                    draw.line([pts[i], pts[i + 1]], fill=(255, 255, 255, 155), width=2)
                continue
            grade = de * (n - 1) * 100 / segment_profile["distance_m"]
        else:
            grade = (de / max(1.5, espan * 0.08)) * 6.0
        seg_col = _grade_accent_color(grade)
        poly = [(pts[i][0], base_y), pts[i], pts[i + 1], (pts[i + 1][0], base_y)]
        if i < cur_idx:
            draw.polygon(poly, fill=(seg_col[0], seg_col[1], seg_col[2], 82))
            draw.line([pts[i], pts[i + 1]], fill=seg_col, width=max(4, sh // 24))
        else:
            draw.polygon(poly, fill=(226, 232, 240, 26))
            draw.line([pts[i], pts[i + 1]], fill=(203, 213, 225, 115), width=max(3, sh // 32))

    # 当前游标竖线与发光点
    cx, cy = pts[cur_idx]
    if segment_profile:
        for lo, hi in segment_profile["gaps"]:
            for ratio in (lo, hi):
                x = pad_x + ratio * usable_w
                draw.line([(x - 3, base_y + 4), (x + 3, base_y - 6)], fill=(255, 255, 255, 235), width=3)
        cx = pad_x + pr * usable_w
    draw.line([(cx, pad_top), (cx, base_y)], fill=(255, 255, 255, 125), width=2)
    r = max(6, sh // 16)
    draw.ellipse([(cx - r - 3, cy - r - 3), (cx + r + 3, cy + r + 3)], fill=(accent[0], accent[1], accent[2], 120))
    draw.ellipse([(cx - r, cy - r), (cx + r, cy + r)], fill=(255, 255, 255, 252))
    draw.ellipse([(cx - r + 3, cy - r + 3), (cx + r - 3, cy + r - 3)], fill=accent)

    return layer.resize((box_w, box_h), Image.Resampling.LANCZOS)


# ==============================================================================
# Theme 1: SAFA Minimal Film Bar (经典无边框电影底栏)
# ==============================================================================
def _render_theme_safa_minimal(
    base_scrim: Image.Image,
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

    scale = max(0.6, min(1.8, float(layout.get("hud_scale", 1.0))))
    margin_x = int(round(width * float(layout.get("safe_margin_x_ratio", 0.038))))
    margin_bottom = int(round(height * float(layout.get("safe_margin_bottom_ratio", 0.048))))
    speed_px = max(28, int(round(height * float(layout.get("speed_font_size_ratio", 0.068)) * scale)))
    val_px = max(15, int(round(height * float(layout.get("metric_value_size_ratio", 0.025)) * scale)))
    lbl_base_ratio = float(layout.get("metric_label_size_ratio", 0.013))
    lbl_px = max(10, int(round(height * (lbl_base_ratio * (1.12 if scale > 1.05 else 1.0)) * scale)))
    base_ms = max(72, int(round(height * float(layout.get("map_size_ratio", 0.135)))))
    map_size = max(72, int(round(base_ms * scale * (1.10 if scale > 1.05 else 1.0))))

    accent = _rgba_tuple(layout.get("accent_color"), (255, 90, 31, 245))
    text_primary = _rgba_tuple(layout.get("text_primary"), (255, 255, 255, 245))
    text_secondary = _rgba_tuple(layout.get("text_secondary"), (210, 218, 228, 195))
    if float(layout.get("hud_opacity", 1.0)) < 0.95:
        # 降低整体透明度时略微提亮次级标签初始 Alpha，避免叠加浅色沥青路面时标签文字发灰难辨
        text_secondary = (
            min(255, text_secondary[0] + 18),
            min(255, text_secondary[1] + 18),
            min(255, text_secondary[2] + 15),
            min(245, int(round(text_secondary[3] * 1.18))),
        )
    track_color = _rgba_tuple(layout.get("track_color"), (255, 255, 255, 130))
    done_color = _rgba_tuple(layout.get("track_done_color"), (255, 90, 31, 235))

    f_speed = _resolve_font("primary", speed_px, hud_config, ttc_index=2)
    f_unit = _resolve_font("label", max(11, int(round(lbl_px * 1.08))), hud_config, ttc_index=1)
    f_val = _resolve_font("primary", val_px, hud_config, ttc_index=2)
    f_lbl = _resolve_font("label", lbl_px, hud_config, ttc_index=1 if scale > 1.05 else 0)

    canvas = base_scrim.copy()
    draw = ImageDraw.Draw(canvas)
    shadow_off = max(1, int(round((height / 450.0) * max(1.0, scale * 0.9))))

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

        spd_y = base_y - spd_h - unit_h - int(round(height * 0.012 * scale))
        _draw_text_with_shadow(draw, (cursor_x, spd_y - bbox[1]), spd_str, f_speed, text_primary, shadow_off)

        bar_y = base_y - unit_h - int(round(height * 0.004 * scale))
        bar_w = max(26, int(round(height * 0.036 * scale)))
        bar_h = max(2, int(round(height * 0.0035 * scale)))
        draw.rectangle([(cursor_x, bar_y - bar_h - 3), (cursor_x + bar_w, bar_y - 3)], fill=accent)
        _draw_text_with_shadow(
            draw, (cursor_x, bar_y - ubbox[1]), unit_str, f_unit, text_secondary, max(1, shadow_off - 1)
        )
        min_spd_col = int(round(speed_px * 2.15))
        cursor_x += max(spd_w, min_spd_col) + int(round(width * 0.024 * min(1.28, max(0.85, scale))))

    sep_h = int(round(speed_px * 0.85))
    sep_y0 = base_y - sep_h - int(round(height * 0.006 * scale))
    sep_gap = int(round(width * 0.012 * min(1.25, max(0.85, scale))))
    draw.line(
        [(cursor_x - sep_gap, sep_y0), (cursor_x - sep_gap, base_y - 4)],
        fill=(255, 255, 255, 68),
        width=max(1, int(round((height / 720.0) * max(1.0, scale * 0.85)))),
    )

    metrics: list[tuple[str, str]] = []
    if fields.get("grade", True):
        metrics.append(("GRADE", f"{float(sample.get('grade_pct') or 0.0):+.1f}%"))
    if fields.get("elevation", True) and sample.get("elevation_m") is not None:
        metrics.append(("ELEV", f"{float(sample.get('elevation_m') or 0.0):.0f} m"))
    if fields.get("distance", True):
        metrics.append(("DIST", f"{float(sample.get('distance_km') or 0.0):.1f} km"))
    if fields.get("heart_rate", "auto") in (True, "auto") and sample.get("hr") is not None:
        metrics.append(("HR", f"{int(sample['hr'])} bpm"))
    if fields.get("power", "auto") in (True, "auto") and sample.get("power") is not None:
        metrics.append(("POWER", f"{int(sample['power'])} W"))
    if fields.get("cadence", "auto") in (True, "auto") and sample.get("cadence") is not None:
        metrics.append(("CAD", f"{int(sample['cadence'])} rpm"))

    max_item_w = 0
    for m_lbl, m_val in metrics:
        vb = draw.textbbox((0, 0), m_val, font=f_val)
        lb = draw.textbbox((0, 0), m_lbl, font=f_lbl)
        max_item_w = max(max_item_w, vb[2] - vb[0], lb[2] - lb[0])
    col_step = max(
        int(round(width * 0.088 * min(1.38, max(0.85, scale)))),
        max_item_w + int(round(width * 0.024)),
    )
    val_ref = draw.textbbox((0, 0), "888.8", font=f_val)
    lbl_ref = draw.textbbox((0, 0), "GRADE", font=f_lbl)
    val_y = base_y - (val_ref[3] - val_ref[1]) - int(round(height * 0.008 * scale))
    lbl_y = val_y - (lbl_ref[3] - lbl_ref[1]) - int(round(height * 0.009 * scale))
    max_metrics_x = width - margin_x - (map_size + int(round(width * 0.03)) if projected_route else 0)
    if metrics:
        avail_w = max(120, max_metrics_x - cursor_x)
        if col_step * len(metrics) > avail_w:
            col_step = max(max_item_w + int(round(width * 0.014)), avail_w // len(metrics))

    for m_lbl, m_val in metrics:
        if cursor_x + col_step * 0.7 > max_metrics_x:
            break
        _draw_text_with_shadow(draw, (cursor_x, lbl_y - lbl_ref[1]), m_lbl, f_lbl, text_secondary, max(1, shadow_off - 1), shadow_alpha=165)
        _draw_text_with_shadow(draw, (cursor_x, val_y - val_ref[1]), m_val, f_val, text_primary, shadow_off, shadow_alpha=165)
        cursor_x += col_step

    if fields.get("route_map", True) and len(projected_route) >= 2:
        map_size = min(map_size, max(72, int(round(min(width, height) * 0.34))))
        if map_size != base_ms:
            scale_r = map_size / float(max(1, base_ms))
            map_pts = [(p[0] * scale_r, p[1] * scale_r) for p in projected_route]
        else:
            map_pts = projected_route
        map_img = _render_route_map_layer(map_pts, progress_ratio, map_size, track_color, done_color, accent)
        mx = max(0, min(width - map_size, width - margin_x - map_size))
        my = max(0, min(height - map_size, height - margin_bottom - map_size + int(round(height * 0.008 * scale))))
        canvas.alpha_composite(map_img, dest=(mx, my))

    return canvas


# ==============================================================================
# Theme 2: Velon / Tour de France Pro Peloton Broadcast Strip (环法职业赛事条)
# ==============================================================================
def _render_theme_velon_peloton(
    sample: dict[str, Any],
    projected_route: list[tuple[float, float]],
    elev_series: list[float] | None,
    progress_ratio: float,
    width: int,
    height: int,
    hud_config: dict[str, Any],
) -> Image.Image:
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    layout = hud_config.get("layout") or {}
    scale = max(0.6, min(1.8, float(layout.get("hud_scale", 1.0))))
    eff_scale = max(0.70, min(1.45, scale))
    ref_h = min(height, int(round(width * 0.72)))

    margin_x = int(round(width * 0.032))
    margin_b = int(round(height * 0.038))
    bar_h = max(52, int(round(ref_h * 0.128 * eff_scale)))
    bar_h = min(bar_h, max(52, int(round(height * 0.24))))
    max_bar_w = max(240, width - 2 * margin_x)
    if eff_scale < 1.0:
        bar_w = max(240, int(round(max_bar_w * (0.82 + 0.18 * eff_scale))))
    else:
        bar_w = max_bar_w
    bx0 = max(margin_x, (width - bar_w) // 2)
    by0 = max(0, height - margin_b - bar_h)
    bx1 = min(width, bx0 + bar_w)
    by1 = min(height, by0 + bar_h)
    bar_w = max(1, bx1 - bx0)
    bar_h = max(1, by1 - by0)
    rad = min(bar_h // 2, max(7, bar_h // 9))

    spd = float(sample.get("speed_kmh") or 0.0)
    grd = float(sample.get("grade_pct") or 0.0)
    elev = float(sample.get("elevation_m") or 0.0)
    dist = float(sample.get("distance_km") or 0.0)
    pwr = sample.get("power")
    hr = sample.get("hr")
    cad = sample.get("cadence")
    profile = _resolve_athlete_profile(hud_config)
    rider_kg = profile["weight_kg"]
    ftp_w = profile["ftp"]
    max_hr_bpm = profile["max_hr"]

    grd_col = _grade_accent_color(grd)
    _, pwr_z_lbl, pwr_col = _power_zone_info(float(pwr or 0.0), ftp=ftp_w) if pwr is not None else (2, "", grd_col)
    accent = pwr_col if pwr is not None else grd_col

    # 深黑播报玻璃主条 + 顶部 1px 银白高光线 + 左侧动态区间色竖杠
    draw.rounded_rectangle(
        [(bx0, by0), (bx1, by1)],
        radius=rad,
        fill=(9, 13, 22, 206),
        outline=(255, 255, 255, 36),
        width=max(1, int(round((ref_h / 720.0) * max(1.0, eff_scale)))),
    )
    # 顶部高光细线
    draw.line([(bx0 + rad, by0 + 1), (bx1 - rad, by0 + 1)], fill=(255, 255, 255, 62), width=1)
    # 左侧车队/区间强调色条
    stripe_w = max(4, int(round((width / 220.0) * eff_scale)))
    draw.rounded_rectangle([(bx0, by0), (bx0 + stripe_w + 4, by1)], radius=rad, fill=accent)
    draw.rectangle([(bx0 + stripe_w, by0 + 1), (bx0 + stripe_w + 6, by1 - 1)], fill=(9, 13, 22, 215))

    f_big = _resolve_font("primary", max(22, int(round(bar_h * 0.56))), hud_config, ttc_index=2)
    f_val = _resolve_font("primary", max(14, int(round(bar_h * 0.34))), hud_config, ttc_index=2)
    f_lbl = _resolve_font("label", max(9, int(round(bar_h * 0.145))), hud_config, ttc_index=1)
    f_tag = _resolve_font("mono", max(9, int(round(bar_h * 0.14))), hud_config, ttc_index=0)

    cx = bx0 + stripe_w + int(round(bar_w * 0.02))
    # 1. SPEED 区块
    spd_str = f"{spd:0.1f}"
    sb = draw.textbbox((0, 0), spd_str, font=f_big)
    sh_txt = sb[3] - sb[1]
    sy = by0 + int(round(bar_h * 0.14))
    draw.text((cx, sy - sb[1]), spd_str, font=f_big, fill=(255, 255, 255, 252))
    draw.text((cx, sy + sh_txt + int(round(bar_h * 0.08))), "KM/H · LIVE", font=f_lbl, fill=(168, 180, 198, 210))
    # 底部细速度条
    vbar_w = max(56, int(round(bar_w * 0.105 * min(1.25, eff_scale))))
    vbar_h = max(3, int(round(4 * eff_scale)))
    vbar_y = by1 - int(round(bar_h * 0.11))
    draw.rounded_rectangle([(cx, vbar_y), (cx + vbar_w, vbar_y + vbar_h)], radius=max(1, vbar_h // 2), fill=(42, 50, 66, 220))
    draw.rounded_rectangle(
        [(cx, vbar_y), (cx + max(8, int(round(vbar_w * min(1.0, spd / 65.0)))), vbar_y + vbar_h)],
        radius=max(1, vbar_h // 2),
        fill=grd_col,
    )
    cx += max(sb[2] - sb[0], vbar_w) + int(round(bar_w * 0.026))

    def _draw_div(x_pos: int) -> None:
        draw.line([(x_pos, by0 + int(bar_h * 0.18)), (x_pos, by1 - int(bar_h * 0.18))], fill=(255, 255, 255, 34), width=1)

    # 右侧预留：路线小地图 + 彩色海拔剖面图（避免放大时挤占数据格）
    right_pad = int(round(bar_w * 0.018))
    map_gap = int(round(bar_w * 0.016))
    map_sz = min(int(round(bar_h * 0.84)), max(36, int(round(bar_w * 0.16)))) if len(projected_route) >= 2 else 0
    raw_elev_w = int(round(bar_w * 0.23)) if (elev_series and len(elev_series) >= 2) else 0
    rem_for_right = max(0, bx1 - right_pad - (map_sz + map_gap if map_sz else 0) - cx - int(round(bar_w * 0.18)))
    elev_w = min(raw_elev_w, rem_for_right) if raw_elev_w > 0 else 0
    if elev_w < 72:
        elev_w = 0
    right_zone_x = bx1 - right_pad - map_sz - (map_gap if (map_sz and elev_w) else 0) - elev_w

    # 2. 播报数据格：GRADE / POWER(+W/kg) / HR(+Zone) / CAD or DIST / ELEV
    cells: list[dict[str, Any]] = [
        {
            "label": "GRADE",
            "value": f"{grd:+.1f}%",
            "color": grd_col,
            "pill": ("CLIMB" if grd >= 2.0 else ("DESCENT" if grd <= -2.0 else "FLAT")),
            "pill_col": grd_col,
        }
    ]
    if pwr is not None:
        wkg = float(pwr) / rider_kg
        cells.append(
            {
                "label": "POWER 3S",
                "value": f"{int(pwr)} W",
                "color": (255, 255, 255, 252),
                "pill": f"{wkg:.1f} W/kg · {pwr_z_lbl[:2]}",
                "pill_col": pwr_col,
            }
        )
    if hr is not None:
        _, hzl, hz_col = _hr_zone_info(float(hr), max_hr=max_hr_bpm)
        cells.append(
            {
                "label": "HEART RATE",
                "value": f"{int(hr)} bpm",
                "color": (255, 255, 255, 252),
                "pill": hzl,
                "pill_col": hz_col,
            }
        )
    if cad is not None:
        cells.append({"label": "CADENCE", "value": f"{int(cad)} rpm", "color": (235, 242, 250, 245), "pill": None})
    cells.append({"label": "ELEVATION", "value": f"{elev:.0f} m", "color": (235, 242, 250, 245), "pill": f"{dist:.1f} km", "pill_col": (148, 163, 184, 210)})

    pill_pad_x = max(5, int(round(6 * eff_scale)))
    pill_pad_y = max(2, int(round(3 * eff_scale)))
    avail_w = max(80, right_zone_x - cx - int(round(bar_w * 0.015)))
    base_cell_w = max(
        int(round(92 * eff_scale)),
        min(int(round(bar_w * 0.135 * min(1.28, eff_scale))), avail_w // max(1, min(len(cells), 4))),
    )
    div_gap = int(round(bar_w * 0.011))

    for cell in cells:
        lb_c = draw.textbbox((0, 0), cell["label"], font=f_lbl)
        vb = draw.textbbox((0, 0), cell["value"], font=f_val)
        req_w = max(lb_c[2] - lb_c[0], vb[2] - vb[0])
        if cell.get("pill"):
            pb_c = draw.textbbox((0, 0), str(cell["pill"]), font=f_tag)
            req_w = max(req_w, (pb_c[2] - pb_c[0]) + pill_pad_x * 2)
        step_w = max(base_cell_w, req_w + int(round(bar_w * 0.022)))
        if cx + req_w + 6 > right_zone_x:
            break
        _draw_div(cx - div_gap)
        ly = by0 + int(round(bar_h * 0.17))
        vy = by0 + int(round(bar_h * 0.37))
        draw.text((cx, ly), cell["label"], font=f_lbl, fill=(148, 163, 184, 215))
        draw.text((cx, vy - vb[1]), cell["value"], font=f_val, fill=cell["color"])
        if cell.get("pill"):
            pcol = cell.get("pill_col") or accent
            ptxt = str(cell["pill"])
            pb = draw.textbbox((0, 0), ptxt, font=f_tag)
            pw = (pb[2] - pb[0]) + pill_pad_x * 2
            ph = (pb[3] - pb[1]) + pill_pad_y * 2
            py = by1 - ph - int(round(bar_h * 0.10))
            # 预混合不透明深底色，防止 PIL 在 RGBA 画布上打穿玻璃底板形成透明洞
            pill_bg = (
                int(10 * 0.72 + pcol[0] * 0.28),
                int(14 * 0.72 + pcol[1] * 0.28),
                int(24 * 0.72 + pcol[2] * 0.28),
                238,
            )
            draw.rounded_rectangle(
                [(cx, py), (cx + pw, py + ph)],
                radius=max(3, int(round(4 * eff_scale))),
                fill=pill_bg,
                outline=(pcol[0], pcol[1], pcol[2], 215),
                width=1,
            )
            draw.text((cx + pill_pad_x, py + pill_pad_y - pb[1]), ptxt, font=f_tag, fill=(255, 255, 255, 248))
        cx += step_w

    # 3. 彩色坡度分级海拔剖面图
    if elev_w > 0 and elev_series:
        elev_h = max(36, int(round(bar_h * 0.76)))
        elev_img = _draw_graded_elevation_widget(elev_series, progress_ratio, elev_w, elev_h, accent, show_backdrop=True)
        ex = max(bx0, min(bx1 - elev_w, right_zone_x))
        ey = max(0, min(height - elev_h, by0 + (bar_h - elev_h) // 2))
        canvas.alpha_composite(elev_img, dest=(ex, ey))

    # 4. 路线小地图
    if map_sz > 0:
        base_ms = max(72, int(round(height * float(layout.get("map_size_ratio", 0.135)))))
        scale_r = map_sz / float(max(1, base_ms))
        scaled_pts = [(p[0] * scale_r, p[1] * scale_r) for p in projected_route]
        map_img = _render_route_map_layer(scaled_pts, progress_ratio, map_sz, (255, 255, 255, 115), accent, accent)
        mx = max(bx0, min(bx1 - map_sz, bx1 - right_pad - map_sz))
        my = max(0, min(height - map_sz, by0 + (bar_h - map_sz) // 2))
        canvas.alpha_composite(map_img, dest=(mx, my))

    return canvas


# ==============================================================================
# Theme 3: NorCal Crit Race Cockpit (NorCal 绕圈赛紧凑数据舱)
# ==============================================================================
def _render_theme_norcal_crit(
    sample: dict[str, Any],
    projected_route: list[tuple[float, float]],
    progress_ratio: float,
    width: int,
    height: int,
    hud_config: dict[str, Any],
) -> Image.Image:
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    layout = hud_config.get("layout") or {}
    scale = max(0.6, min(1.8, float(layout.get("hud_scale", 1.0))))
    eff_scale = max(0.70, min(1.45, scale))
    ref_h = min(height, int(round(width * 0.72)))

    margin_x = int(round(width * 0.032))
    margin_b = int(round(height * 0.042))
    card_w = max(175, int(round(width * 0.235 * eff_scale)))
    card_w = min(card_w, max(175, int(round((width - 2 * margin_x) * 0.56))))
    top_h = max(58, int(round(ref_h * 0.132 * eff_scale)))
    sub_h = max(40, int(round(ref_h * 0.088 * eff_scale)))
    gap = max(4, int(round((ref_h / 110.0) * eff_scale)))
    max_total_h = max(110, height - 2 * margin_b)
    if top_h + sub_h + gap > max_total_h:
        shrink = max_total_h / float(max(1, top_h + sub_h + gap))
        top_h = max(48, int(round(top_h * shrink)))
        sub_h = max(34, int(round(sub_h * shrink)))
        gap = max(3, int(round(gap * shrink)))
    rad = min(sub_h // 2, max(7, int(round((ref_h / 72.0) * eff_scale))))
    stroke_w = max(1, int(round((ref_h / 720.0) * max(1.0, eff_scale))))

    spd = float(sample.get("speed_kmh") or 0.0)
    grd = float(sample.get("grade_pct") or 0.0)
    elev = float(sample.get("elevation_m") or 0.0)
    dist = float(sample.get("distance_km") or 0.0)
    pwr = sample.get("power")
    hr = sample.get("hr")
    cad = sample.get("cadence")

    profile = _resolve_athlete_profile(hud_config)
    has_pwr = pwr is not None
    z_idx, z_lbl, z_col = _power_zone_info(float(pwr), ftp=profile["ftp"]) if has_pwr else (
        min(7, max(1, int(spd // 8) + 1)),
        f"{spd:.0f} KM/H",
        _grade_accent_color(grd),
    )

    x0 = margin_x
    y_sub = max(0, height - margin_b - sub_h)
    y_top = max(0, y_sub - gap - top_h)

    # 主战术卡（功率 3s 或 速度主显 + 7 段 Z1–Z7 能量格）
    draw.rounded_rectangle(
        [(x0, y_top), (x0 + card_w, y_top + top_h)],
        radius=rad,
        fill=(9, 12, 20, 212),
        outline=(255, 255, 255, 42),
        width=stroke_w,
    )
    f_hero = _resolve_font("primary", max(22, int(round(top_h * 0.56))), hud_config, ttc_index=2)
    f_sub_v = _resolve_font("primary", max(14, int(round(sub_h * 0.44))), hud_config, ttc_index=2)
    f_lbl = _resolve_font("label", max(9, int(round(top_h * 0.145))), hud_config, ttc_index=1)
    f_mono = _resolve_font("mono", max(9, int(round(top_h * 0.135))), hud_config, ttc_index=0)

    pad = max(9, card_w // 20)
    hero_lbl = "POWER · 3S AVG" if has_pwr else "SPEED · CRIT PACE"
    hero_val = f"{int(pwr)}" if has_pwr else f"{spd:0.1f}"
    hero_unit = "W" if has_pwr else "KM/H"

    draw.text((x0 + pad, y_top + int(top_h * 0.11)), hero_lbl, font=f_lbl, fill=(148, 163, 184, 215))
    # 右上角区间胶囊（预混合深色不透明底，确保高亮清晰）
    tag_px = max(5, int(round(7 * eff_scale)))
    tag_py = max(2, int(round(3 * eff_scale)))
    pb = draw.textbbox((0, 0), z_lbl, font=f_mono)
    pw_tag = (pb[2] - pb[0]) + tag_px * 2
    ph_tag = (pb[3] - pb[1]) + tag_py * 2
    tx_tag = x0 + card_w - pad - pw_tag
    ty_tag = y_top + int(top_h * 0.095)
    tag_bg = (
        int(10 * 0.68 + z_col[0] * 0.32),
        int(14 * 0.68 + z_col[1] * 0.32),
        int(24 * 0.68 + z_col[2] * 0.32),
        240,
    )
    draw.rounded_rectangle(
        [(tx_tag, ty_tag), (tx_tag + pw_tag, ty_tag + ph_tag)],
        radius=max(3, int(round(4 * eff_scale))),
        fill=tag_bg,
        outline=(z_col[0], z_col[1], z_col[2], 220),
        width=1,
    )
    draw.text((tx_tag + tag_px, ty_tag + tag_py - pb[1]), z_lbl, font=f_mono, fill=(255, 255, 255, 250))

    hb = draw.textbbox((0, 0), hero_val, font=f_hero)
    hy = y_top + int(top_h * 0.28)
    draw.text((x0 + pad, hy - hb[1]), hero_val, font=f_hero, fill=(255, 255, 255, 252))
    draw.text((x0 + pad + (hb[2] - hb[0]) + max(4, int(round(6 * eff_scale))), hy + (hb[3] - hb[1]) - int(top_h * 0.22)), hero_unit, font=f_lbl, fill=z_col)

    # 峰值提示
    peak_txt = (
        f"PK {sample.get('peak_power', int(pwr))}W"
        if has_pwr
        else f"PK {sample.get('peak_speed_kmh', round(spd, 1))} km/h"
    )
    pkb = draw.textbbox((0, 0), peak_txt, font=f_mono)
    draw.text(
        (x0 + card_w - pad - (pkb[2] - pkb[0]), hy + (hb[3] - hb[1]) - (pkb[3] - pkb[1])),
        peak_txt,
        font=f_mono,
        fill=(148, 163, 184, 195),
    )

    # 7 段 Z1–Z7 功率/速度能量格
    seg_colors = [
        (148, 163, 184, 240),
        (56, 189, 248, 245),
        (52, 211, 153, 245),
        (250, 204, 21, 250),
        (249, 115, 22, 250),
        (239, 68, 68, 250),
        (217, 70, 239, 252),
    ]
    seg_gap = max(2, int(round(4 * eff_scale)))
    bar_total_w = max(28, card_w - 2 * pad)
    seg_w = max(2, (bar_total_w - seg_gap * 6) // 7)
    seg_h = max(4, top_h // 15)
    seg_y = y_top + top_h - pad // 2 - seg_h - 2
    for s_i in range(7):
        sx = x0 + pad + s_i * (seg_w + seg_gap)
        lit = (s_i + 1) <= z_idx
        fill_c = seg_colors[s_i] if lit else (38, 46, 62, 220)
        draw.rounded_rectangle([(sx, seg_y), (sx + seg_w, seg_y + seg_h)], radius=max(1, seg_h // 3), fill=fill_c)

    # 下排双副卡：左(速度 + 坡度) / 右(心率 + 踏频或距离)
    half_w = (card_w - gap) // 2
    left_card = (x0, y_sub, x0 + half_w, y_sub + sub_h)
    right_card = (x0 + half_w + gap, y_sub, x0 + card_w, y_sub + sub_h)
    for box in (left_card, right_card):
        draw.rounded_rectangle(
            [(box[0], box[1]), (box[2], box[3])],
            radius=rad,
            fill=(9, 12, 20, 204),
            outline=(255, 255, 255, 34),
            width=stroke_w,
        )

    # 左副卡：速度或坡度
    l_lbl = "SPEED" if has_pwr else "GRADE"
    l_val = f"{spd:0.1f}" if has_pwr else f"{grd:+.1f}%"
    l_sub = f"{grd:+.1f}%" if has_pwr else f"{elev:.0f}m"
    draw.text((left_card[0] + pad, y_sub + int(sub_h * 0.14)), l_lbl, font=f_lbl, fill=(148, 163, 184, 210))
    lb = draw.textbbox((0, 0), l_val, font=f_sub_v)
    draw.text((left_card[0] + pad, y_sub + int(sub_h * 0.44) - lb[1]), l_val, font=f_sub_v, fill=(255, 255, 255, 250))
    lsb = draw.textbbox((0, 0), l_sub, font=f_mono)
    draw.text(
        (left_card[2] - pad - (lsb[2] - lsb[0]), y_sub + int(sub_h * 0.16)),
        l_sub,
        font=f_mono,
        fill=_grade_accent_color(grd),
    )

    # 右副卡：HR + CAD / DIST
    if hr is not None:
        _, hzl, hzc = _hr_zone_info(float(hr), max_hr=profile["max_hr"])
        r_lbl, r_val, r_sub, r_dot = f"HR · {hzl}", f"{int(hr)}", (f"{int(cad)}rpm" if cad is not None else "bpm"), hzc
    else:
        r_lbl, r_val, r_sub, r_dot = "DISTANCE", f"{dist:.1f}", "km", (56, 189, 248, 240)

    dot_sz = max(5, int(round(7 * eff_scale)))
    draw.ellipse(
        [(right_card[0] + pad, y_sub + int(sub_h * 0.18)), (right_card[0] + pad + dot_sz, y_sub + int(sub_h * 0.18) + dot_sz)],
        fill=r_dot,
    )
    draw.text(
        (right_card[0] + pad + dot_sz + max(3, int(round(4 * eff_scale))), y_sub + int(sub_h * 0.14)),
        r_lbl,
        font=f_lbl,
        fill=(148, 163, 184, 210),
    )
    rb = draw.textbbox((0, 0), r_val, font=f_sub_v)
    draw.text((right_card[0] + pad, y_sub + int(sub_h * 0.44) - rb[1]), r_val, font=f_sub_v, fill=(255, 255, 255, 250))
    rsb = draw.textbbox((0, 0), r_sub, font=f_mono)
    draw.text(
        (right_card[2] - pad - (rsb[2] - rsb[0]), y_sub + int(sub_h * 0.56)),
        r_sub,
        font=f_mono,
        fill=(180, 192, 208, 210),
    )

    # 右下角：高反差磨砂绕圈路线小卡
    if len(projected_route) >= 2:
        max_map_w = max(72, width - 2 * margin_x - card_w - max(12, gap * 2))
        map_card_sz = max(80, int(round(ref_h * 0.20 * eff_scale)))
        map_card_sz = min(map_card_sz, max_map_w, max(80, height - 2 * margin_b))
        mx0 = max(0, width - margin_x - map_card_sz)
        my0 = max(0, height - margin_b - map_card_sz)
        draw.rounded_rectangle(
            [(mx0, my0), (mx0 + map_card_sz, my0 + map_card_sz)],
            radius=min(rad, map_card_sz // 2),
            fill=(9, 12, 20, 198),
            outline=(255, 255, 255, 38),
            width=stroke_w,
        )
        m_pad_x = max(7, int(round(10 * eff_scale)))
        m_pad_top = max(5, int(round(7 * eff_scale)))
        hdr_h = max(14, int(round(18 * eff_scale)))
        draw.text((mx0 + m_pad_x, my0 + m_pad_top), f"COURSE · {dist:.1f}KM", font=f_mono, fill=(168, 180, 198, 210))
        inner_sz = max(36, map_card_sz - hdr_h - max(4, int(round(4 * eff_scale))))
        base_ms = max(72, int(round(height * float(layout.get("map_size_ratio", 0.135)))))
        scale_r = inner_sz / float(max(1, base_ms))
        scaled_pts = [(p[0] * scale_r, p[1] * scale_r) for p in projected_route]
        map_img = _render_route_map_layer(scaled_pts, progress_ratio, inner_sz, (255, 255, 255, 115), z_col, z_col)
        ix = max(0, min(width - inner_sz, mx0 + (map_card_sz - inner_sz) // 2))
        iy = max(0, min(height - inner_sz, my0 + hdr_h))
        canvas.alpha_composite(map_img, dest=(ix, iy))

    return canvas


# ==============================================================================
# Theme 4: F1 / MotoGP Alpine Descent Arc (极速放坡 240° 细弧表)
# ==============================================================================
def _render_theme_alpine_arc(
    sample: dict[str, Any],
    projected_route: list[tuple[float, float]],
    elev_series: list[float] | None,
    progress_ratio: float,
    width: int,
    height: int,
    hud_config: dict[str, Any],
) -> Image.Image:
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    layout = hud_config.get("layout") or {}
    scale = max(0.6, min(1.8, float(layout.get("hud_scale", 1.0))))
    eff_scale = max(0.70, min(1.45, scale))
    ref_h = min(height, int(round(width * 0.72)))

    margin_x = int(round(width * 0.036))
    margin_b = int(round(height * 0.042))
    spd = float(sample.get("speed_kmh") or 0.0)
    grd = float(sample.get("grade_pct") or 0.0)
    elev = float(sample.get("elevation_m") or 0.0)
    dist = float(sample.get("distance_km") or 0.0)
    hr = sample.get("hr")
    pwr = sample.get("power")

    # 速度弧语义色：巡航极速青 -> 高速琥珀 -> 冲刺/放坡橙红
    if spd >= 52.0:
        arc_col = (249, 115, 22, 252)
    elif spd >= 38.0:
        arc_col = (34, 211, 238, 252)
    else:
        arc_col = (56, 189, 248, 245)
    grd_col = _grade_accent_color(grd)

    # 1. 左下 2x 超采样 240° 细几何速度弧
    dial_sz = max(92, int(round(ref_h * 0.215 * eff_scale)))
    dial_sz = min(dial_sz, max(92, int(round(min(width * 0.30, height * 0.38)))))
    ss = 2
    ds = dial_sz * ss
    dial = Image.new("RGBA", (ds, ds), (0, 0, 0, 0))
    ddraw = ImageDraw.Draw(dial)
    cx, cy = ds // 2, ds // 2
    r_outer = int(ds * 0.46)
    r_arc = int(ds * 0.40)
    arc_w = max(6, ds // 24)

    # 深色半透明磨砂圆盘底 + 极细外圈
    ddraw.ellipse([(cx - r_outer, cy - r_outer), (cx + r_outer, cy + r_outer)], fill=(8, 12, 20, 182), outline=(255, 255, 255, 36), width=2)

    # 240° 弧（150° 左下顺时针扫到 390° 右下）
    start_deg = 150.0
    sweep_total = 240.0
    bbox_arc = [(cx - r_arc, cy - r_arc), (cx + r_arc, cy + r_arc)]
    ddraw.arc(bbox_arc, start=start_deg, end=start_deg + sweep_total, fill=(255, 255, 255, 42), width=arc_w)

    # 细刻度线（0..70 km/h，每 10 一刻度）
    tick_maj = max(6, int(round(ds * 0.032)))
    tick_min = max(4, int(round(ds * 0.019)))
    for k in range(8):
        ang = math.radians(start_deg + (k / 7.0) * sweep_total)
        r0 = r_arc - arc_w // 2 - max(3, ds // 76)
        r1 = r0 - (tick_maj if k % 2 == 0 else tick_min)
        ddraw.line(
            [(cx + r0 * math.cos(ang), cy + r0 * math.sin(ang)), (cx + r1 * math.cos(ang), cy + r1 * math.sin(ang))],
            fill=(255, 255, 255, 115 if k % 2 == 0 else 60),
            width=2,
        )

    frac = max(0.02, min(1.0, spd / 70.0))
    end_deg = start_deg + sweep_total * frac
    # 柔和发光底弧 + 锐利主弧
    glow = Image.new("RGBA", (ds, ds), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    gdraw.arc(bbox_arc, start=start_deg, end=end_deg, fill=(arc_col[0], arc_col[1], arc_col[2], 140), width=arc_w + 8)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(3, int(round(6 * eff_scale)))))
    dial = Image.alpha_composite(dial, glow)
    ddraw = ImageDraw.Draw(dial)
    ddraw.arc(bbox_arc, start=start_deg, end=end_deg, fill=arc_col, width=arc_w)

    # 弧端发光亮点
    tip_rad = math.radians(end_deg)
    tx, ty = cx + r_arc * math.cos(tip_rad), cy + r_arc * math.sin(tip_rad)
    tr = max(5, arc_w // 2 + 2)
    ddraw.ellipse([(tx - tr, ty - tr), (tx + tr, ty + tr)], fill=(255, 255, 255, 252), outline=arc_col, width=2)

    # 居中超大速度数字 + KM/H + 底部距离
    f_dspd = _resolve_font("primary", max(26, int(round(ds * 0.28))), hud_config, ttc_index=2)
    f_dunit = _resolve_font("label", max(12, int(round(ds * 0.085))), hud_config, ttc_index=1)
    f_dsub = _resolve_font("mono", max(11, int(round(ds * 0.075))), hud_config, ttc_index=0)
    spd_s = f"{spd:0.1f}"
    sb = ddraw.textbbox((0, 0), spd_s, font=f_dspd)
    ddraw.text((cx - (sb[2] - sb[0]) // 2, cy - (sb[3] - sb[1]) // 2 - int(ds * 0.05) - sb[1]), spd_s, font=f_dspd, fill=(255, 255, 255, 252))
    ub = ddraw.textbbox((0, 0), "KM/H", font=f_dunit)
    ddraw.text((cx - (ub[2] - ub[0]) // 2, cy + int(ds * 0.13) - ub[1]), "KM/H", font=f_dunit, fill=arc_col)
    db = ddraw.textbbox((0, 0), f"{dist:.1f} KM", font=f_dsub)
    ddraw.text((cx - (db[2] - db[0]) // 2, cy + int(ds * 0.27) - db[1]), f"{dist:.1f} KM", font=f_dsub, fill=(180, 192, 210, 210))

    dial_final = dial.resize((dial_sz, dial_sz), Image.Resampling.LANCZOS)
    dx0 = margin_x
    dy0 = max(0, height - margin_b - dial_sz)
    canvas.alpha_composite(dial_final, dest=(dx0, dy0))

    # 2. 相邻悬浮坡度倾角 + 核心指标条
    pitch_gap = max(8, int(round(width * 0.016 * min(1.25, eff_scale))))
    pitch_x = dx0 + dial_sz + pitch_gap
    pitch_h = max(52, int(round(dial_sz * 0.56)))
    pitch_w = max(125, int(round(width * 0.165 * eff_scale)))
    pitch_w = min(pitch_w, max(120, width - margin_x - pitch_x))
    pitch_y = max(0, height - margin_b - pitch_h - int(round(dial_sz * 0.08)))
    rad_p = min(pitch_h // 2, max(7, int(round(10 * eff_scale))))
    draw.rounded_rectangle(
        [(pitch_x, pitch_y), (pitch_x + pitch_w, pitch_y + pitch_h)],
        radius=rad_p,
        fill=(9, 13, 22, 192),
        outline=(255, 255, 255, 38),
        width=1,
    )
    f_val = _resolve_font("primary", max(14, int(round(pitch_h * 0.36))), hud_config, ttc_index=2)
    f_lbl = _resolve_font("label", max(9, int(round(pitch_h * 0.16))), hud_config, ttc_index=1)
    f_mono = _resolve_font("mono", max(9, int(round(pitch_h * 0.16))), hud_config, ttc_index=0)

    # 坡度倾角几何示意线（夸张 2.8x 角度便于肉眼一眼辨别上坡/下坡）
    ang_rad = math.radians(max(-28.0, min(28.0, -grd * 2.8)))
    lx_c = pitch_x + int(round(pitch_h * 0.39))
    ly_c = pitch_y + pitch_h // 2 + max(2, int(round(pitch_h * 0.045)))
    llen = max(12, int(round(pitch_h * 0.25)))
    dot_r = max(3, int(round(pitch_h * 0.046)))
    draw.line([(lx_c - llen, ly_c), (lx_c + llen, ly_c)], fill=(255, 255, 255, 42), width=1)
    draw.line(
        [(lx_c - llen * math.cos(ang_rad), ly_c - llen * math.sin(ang_rad)), (lx_c + llen * math.cos(ang_rad), ly_c + llen * math.sin(ang_rad))],
        fill=grd_col,
        width=max(2, int(round(3 * eff_scale))),
    )
    draw.ellipse([(lx_c - dot_r, ly_c - dot_r), (lx_c + dot_r, ly_c + dot_r)], fill=(255, 255, 255, 245))

    tx_g = pitch_x + int(round(pitch_h * 0.78))
    draw.text((tx_g, pitch_y + int(round(pitch_h * 0.115))), "SLOPE · ELEV", font=f_lbl, fill=(148, 163, 184, 215))
    gb = draw.textbbox((0, 0), f"{grd:+.1f}%", font=f_val)
    draw.text((tx_g, pitch_y + int(round(pitch_h * 0.30)) - gb[1]), f"{grd:+.1f}%", font=f_val, fill=grd_col)
    extra_s = f"{elev:.0f}m" + (f" · {int(pwr)}W" if pwr is not None else (f" · {int(hr)}bpm" if hr is not None else ""))
    draw.text((tx_g, pitch_y + pitch_h - max(12, int(round(pitch_h * 0.22)))), extra_s, font=f_mono, fill=(215, 224, 236, 225))

    # 3. 右下：滚动海拔落差剖面 + 透明路线图（自适应余量防止与左侧倾角卡碰撞）
    right_gap = max(8, int(round(14 * eff_scale)))
    left_end = pitch_x + pitch_w + max(12, int(round(width * 0.015)))
    avail_right = max(0, width - margin_x - left_end)

    map_sz = max(58, int(round(ref_h * 0.135 * eff_scale))) if len(projected_route) >= 2 else 0
    if map_sz > 0:
        map_sz = min(map_sz, max(48, min(avail_right, height - 2 * margin_b)))
        if avail_right < 48:
            map_sz = 0

    elev_w = max(96, int(round(width * 0.19 * eff_scale))) if (elev_series and len(elev_series) >= 2) else 0
    if elev_w > 0:
        rem_for_elev = avail_right - (map_sz + right_gap if map_sz else 0)
        elev_w = min(elev_w, rem_for_elev)
        if elev_w < 72:
            elev_w = 0

    if elev_w > 0 and elev_series:
        elev_h = max(46, int(round(dial_sz * 0.50)))
        elev_img = _draw_graded_elevation_widget(elev_series, progress_ratio, elev_w, elev_h, arc_col, show_backdrop=True)
        ex = max(0, min(width - elev_w, width - margin_x - (map_sz + right_gap if map_sz else 0) - elev_w))
        ey = max(0, min(height - elev_h, height - margin_b - elev_h - max(4, int(round(6 * eff_scale)))))
        canvas.alpha_composite(elev_img, dest=(ex, ey))

    if map_sz > 0:
        base_ms = max(72, int(round(height * float(layout.get("map_size_ratio", 0.135)))))
        scale_r = map_sz / float(max(1, base_ms))
        scaled_pts = [(p[0] * scale_r, p[1] * scale_r) for p in projected_route]
        map_img = _render_route_map_layer(scaled_pts, progress_ratio, map_sz, (255, 255, 255, 115), arc_col, arc_col)
        mx = max(0, min(width - map_sz, width - margin_x - map_sz))
        my = max(0, min(height - map_sz, height - margin_b - map_sz))
        canvas.alpha_composite(map_img, dest=(mx, my))

    return canvas


# ==============================================================================
# Theme 5: 9:16 Vertical Glass Pill (抖音 / 小红书 / Reels 安全区悬浮胶囊)
# ==============================================================================
def _render_theme_vertical_pill(
    sample: dict[str, Any],
    projected_route: list[tuple[float, float]],
    progress_ratio: float,
    width: int,
    height: int,
    hud_config: dict[str, Any],
) -> Image.Image:
    is_portrait = height > width
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))

    layout = hud_config.get("layout") or {}
    scale = max(0.6, min(1.8, float(layout.get("hud_scale", 1.0))))
    eff_scale = max(0.70, min(1.45, scale))

    spd = float(sample.get("speed_kmh") or 0.0)
    grd = float(sample.get("grade_pct") or 0.0)
    elev = float(sample.get("elevation_m") or 0.0)
    hr = sample.get("hr")
    pwr = sample.get("power")
    grd_col = _grade_accent_color(grd)
    accent = (168, 85, 247, 250)  # 柔和霓虹紫点缀

    # 2x 超采样绘制圆角磨砂悬浮胶囊（支持 hud_scale 均匀缩放并严守画幅安全边距）
    max_pill_w = int(round(width * (0.94 if is_portrait else 0.90)))
    pill_w = min(max_pill_w, max(240, int(round(width * (0.82 if is_portrait else 0.44) * eff_scale))))
    base_h_ref = width if is_portrait else height
    max_pill_h = int(round(base_h_ref * (0.145 if is_portrait else 0.16)))
    pill_h = min(max_pill_h, max(42, int(round(base_h_ref * (0.095 if is_portrait else 0.092) * eff_scale))))
    ss = 2
    pw, ph = pill_w * ss, pill_h * ss
    pill = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    pdraw = ImageDraw.Draw(pill)

    # 磨砂深色胶囊底 + 1px 银白高光描边
    pdraw.rounded_rectangle(
        [(2, 2), (pw - 3, ph - 3)],
        radius=min(ph // 2, max(4, (pw - 5) // 2)),
        fill=(10, 14, 24, 196),
        outline=(255, 255, 255, 62),
        width=2,
    )

    f_spd = _resolve_font("primary", max(22, int(round(ph * 0.48))), hud_config, ttc_index=2)
    f_val = _resolve_font("primary", max(16, int(round(ph * 0.34))), hud_config, ttc_index=2)
    f_lbl = _resolve_font("label", max(10, int(round(ph * 0.165))), hud_config, ttc_index=1)

    cx = int(round(ph * 0.40))
    # 左侧状态呼吸发光小点
    dot_r = max(5, ph // 14)
    pdraw.ellipse([(cx - dot_r, ph // 2 - dot_r), (cx + dot_r, ph // 2 + dot_r)], fill=accent)
    cx += dot_r * 2 + int(round(pw * 0.02))

    # 速度核心位
    spd_s = f"{spd:0.1f}"
    sb = pdraw.textbbox((0, 0), spd_s, font=f_spd)
    pdraw.text((cx, (ph - (sb[3] - sb[1])) // 2 - sb[1] - int(ph * 0.04)), spd_s, font=f_spd, fill=(255, 255, 255, 252))
    cx += (sb[2] - sb[0]) + max(4, int(round(ph * 0.06)))
    ub = pdraw.textbbox((0, 0), "KM/H", font=f_lbl)
    pdraw.text((cx, ph // 2 + int(ph * 0.06) - ub[1]), "KM/H", font=f_lbl, fill=(180, 192, 210, 215))
    cx += (ub[2] - ub[0]) + int(round(pw * 0.04))

    def _pdiv(xp: int) -> None:
        pdraw.line([(xp, int(ph * 0.24)), (xp, int(ph * 0.76))], fill=(255, 255, 255, 48), width=2)

    profile = _resolve_athlete_profile(hud_config)
    # 中段 2–3 项精炼指标（坡度 + 心率/功率 + 海拔）
    chips: list[tuple[str, str, tuple[int, int, int, int]]] = [
        ("GRADE", f"{grd:+.1f}%", grd_col),
    ]
    if pwr is not None:
        chips.append(("POWER", f"{int(pwr)}W", (255, 255, 255, 248)))
    elif hr is not None:
        _, _, hc = _hr_zone_info(float(hr), max_hr=profile["max_hr"])
        chips.append(("HR", f"{int(hr)}bpm", hc))
    else:
        chips.append(("ELEV", f"{elev:.0f}m", (235, 242, 250, 245)))

    if hr is not None and pwr is not None:
        _, _, hc = _hr_zone_info(float(hr), max_hr=profile["max_hr"])
        chips.append(("HR", f"{int(hr)}", hc))

    map_box = max(32, int(round(ph * 0.74))) if len(projected_route) >= 2 else 0
    if map_box >= pw // 3:
        map_box = 0
    right_limit = pw - int(round(ph * 0.32)) - map_box
    chip_min = max(72, int(round(ph * 0.75)))
    chip_step = max(chip_min, (right_limit - cx) // max(1, len(chips)))

    for lbl, val, col in chips:
        lb = pdraw.textbbox((0, 0), lbl, font=f_lbl)
        vb = pdraw.textbbox((0, 0), val, font=f_val)
        chip_w = max(lb[2] - lb[0], vb[2] - vb[0])
        if cx + chip_w + 8 > right_limit:
            break
        _pdiv(cx - int(round(pw * 0.018)))
        pdraw.text((cx, int(ph * 0.18) - lb[1]), lbl, font=f_lbl, fill=(148, 163, 184, 215))
        pdraw.text((cx, int(ph * 0.48) - vb[1]), val, font=f_val, fill=col)
        cx += max(chip_step, chip_w + int(round(pw * 0.036)))

    # 右端嵌入迷你路线矢量图
    if map_box > 0:
        base_ms = max(72, int(round(height * float(layout.get("map_size_ratio", 0.135)))))
        mini_sz = max(16, map_box // 2)
        scale_r = mini_sz / float(max(1, base_ms))
        scaled_pts = [(p[0] * scale_r, p[1] * scale_r) for p in projected_route]
        mini_map = _render_route_map_layer(scaled_pts, progress_ratio, mini_sz, (255, 255, 255, 115), accent, accent)
        mini_map_2x = mini_map.resize((map_box, map_box), Image.Resampling.LANCZOS)
        mx_p = max(0, min(pw - map_box, pw - int(round(ph * 0.28)) - map_box))
        my_p = max(0, min(ph - map_box, (ph - map_box) // 2))
        pill.alpha_composite(mini_map_2x, dest=(mx_p, my_p))

    pill_final = pill.resize((pill_w, pill_h), Image.Resampling.LANCZOS)
    # 竖屏置于顶部安全区（避开顶部状态栏 8% 与底部文案/右侧按钮区，且不遮挡车把码表）；横屏居中于底部安全区
    px = max(0, min(width - pill_w, (width - pill_w) // 2))
    py = int(round(height * 0.095)) if is_portrait else (height - int(round(height * 0.052)) - pill_h)
    py = max(0, min(height - pill_h, py))
    canvas.alpha_composite(pill_final, dest=(px, py))
    return canvas


def _apply_hud_overrides(
    hud_config: dict[str, Any] | None,
    hud_scale: float | None = None,
    hud_opacity: float | None = None,
    episode_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = copy.deepcopy(hud_config or load_hud_config())
    layout = cfg.setdefault("layout", {})
    if hud_scale is not None:
        layout["hud_scale"] = max(0.6, min(1.8, float(hud_scale)))
    if hud_opacity is not None:
        layout["hud_opacity"] = max(0.05, min(1.0, float(hud_opacity)))
    if episode_state is not None:
        prof = _resolve_athlete_profile(cfg, episode_state=episode_state)
        cfg["ftp_w"] = prof["ftp"]
        cfg["max_hr_bpm"] = prof["max_hr"]
        cfg["rider_weight_kg"] = prof["weight_kg"]
        cfg["athlete"] = {
            "ftp": prof["ftp"],
            "max_heart_rate": prof["max_hr"],
            "weight_kg": prof["weight_kg"],
        }
    return cfg


def _apply_layer_opacity(img: Image.Image, opacity: float) -> Image.Image:
    op = max(0.05, min(1.0, float(opacity)))
    if op >= 0.999:
        return img
    arr = np.array(img, dtype=np.uint8)
    arr[:, :, 3] = np.clip(np.round(arr[:, :, 3].astype(np.float32) * op), 0, 255).astype(np.uint8)
    return Image.fromarray(arr, mode="RGBA")


def _compose_hud_on_base(
    base_layer: Image.Image,
    sample: dict[str, Any],
    projected_route: list[tuple[float, float]],
    progress_ratio: float,
    width: int,
    height: int,
    hud_config: dict[str, Any],
    hud_style: str = "safa_minimal",
    elev_series: list[float] | None = None,
) -> Image.Image:
    theme = normalize_hud_theme(hud_style)
    if theme == "velon_peloton":
        out = _render_theme_velon_peloton(sample, projected_route, elev_series, progress_ratio, width, height, hud_config)
    elif theme == "norcal_crit":
        out = _render_theme_norcal_crit(sample, projected_route, progress_ratio, width, height, hud_config)
    elif theme == "alpine_arc":
        out = _render_theme_alpine_arc(sample, projected_route, elev_series, progress_ratio, width, height, hud_config)
    elif theme == "vertical_pill":
        out = _render_theme_vertical_pill(sample, projected_route, progress_ratio, width, height, hud_config)
    else:
        out = _render_theme_safa_minimal(base_layer, sample, projected_route, progress_ratio, width, height, hud_config)
    opacity = float((hud_config.get("layout") or {}).get("hud_opacity", 1.0))
    return _apply_layer_opacity(out, opacity)


def render_hud_frame_image(
    sample: dict[str, Any],
    route_coords: list[tuple[float, float]],
    progress_ratio: float,
    width: int,
    height: int,
    hud_config: dict[str, Any] | None = None,
    hud_style: str = "safa_minimal",
    elev_series: list[float] | None = None,
    hud_scale: float | None = None,
    hud_opacity: float | None = None,
    episode_state: dict[str, Any] | None = None,
) -> Image.Image:
    """绘制单帧指定皮肤的透明 RGBA HUD 叠层（5 套电影/赛事皮肤）。"""
    cfg = _apply_hud_overrides(
        hud_config, hud_scale=hud_scale, hud_opacity=hud_opacity, episode_state=episode_state
    )
    layout = cfg.get("layout", {})
    theme = normalize_hud_theme(hud_style)
    scale = max(0.6, min(1.8, float(layout.get("hud_scale", 1.0))))
    scrim_ratio = float(layout.get("bottom_scrim_height_ratio", 0.16)) * min(1.45, max(0.85, scale))
    scrim = (
        _build_bottom_scrim(
            width,
            height,
            scrim_ratio,
            int(layout.get("bottom_scrim_max_alpha", 105)),
        )
        if theme == "safa_minimal"
        else Image.new("RGBA", (width, height), (0, 0, 0, 0))
    )
    map_size = max(72, int(round(height * float(layout.get("map_size_ratio", 0.135)))))
    projected = _project_route_coords(route_coords, map_size) if route_coords else []
    return _compose_hud_on_base(
        scrim,
        sample,
        projected,
        progress_ratio,
        width,
        height,
        cfg,
        hud_style=theme,
        elev_series=elev_series,
    )


def _synthesize_road_backdrop(width: int, height: int) -> Image.Image:
    """无背景视频帧时生成深色暮光公路渐变底图用于预览 HUD 排版。"""
    y = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    x = np.linspace(-1.0, 1.0, width, dtype=np.float32)[None, :]
    r = np.clip(22 + 58 * np.exp(-((y - 0.38) ** 2) / 0.04) * np.exp(-(x**2) / 0.8) + 12 * (1 - y), 0, 255)
    g = np.broadcast_to(
        np.clip(28 + 38 * np.exp(-((y - 0.42) ** 2) / 0.05) + 16 * (1 - y), 0, 255), (height, width)
    )
    b = np.broadcast_to(
        np.clip(42 + 44 * (1 - y) - 18 * np.maximum(0.0, y - 0.5), 0, 255), (height, width)
    )
    rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
    img = Image.fromarray(rgb, mode="RGB")
    draw = ImageDraw.Draw(img)
    horizon_y = int(height * 0.48)
    draw.line([(width // 2, horizon_y), (int(width * 0.12), height)], fill=(70, 78, 92), width=2)
    draw.line([(width // 2, horizon_y), (int(width * 0.88), height)], fill=(70, 78, 92), width=2)
    return img


def _demo_route_and_sample() -> tuple[dict[str, Any], list[tuple[float, float]], float, list[float]]:
    ts = np.linspace(0.0, 2.0 * math.pi * 0.85, 160)
    coords = [
        (31.220 + 0.015 * math.sin(t) + 0.004 * math.cos(2.3 * t), 121.480 + 0.020 * math.cos(t * 0.8))
        for t in ts
    ]
    elev_series = [
        42.0 + 185.0 * (0.5 - 0.5 * math.cos(math.pi * (i / 59.0) * 1.45)) + 16.0 * math.sin(i / 4.2)
        for i in range(60)
    ]
    sample = {
        "t_rel_sec": 640.0,
        "speed_kmh": 43.8,
        "grade_pct": 5.6,
        "elevation_m": 248.0,
        "distance_km": 18.4,
        "hr": 162,
        "power": 276,
        "cadence": 89,
        "peak_speed_kmh": 58.2,
        "peak_power": 524,
    }
    return sample, coords, 0.62, elev_series


def _load_preview_context(
    episode_name: str,
    telemetry_file: str | None = None,
    sample_t_sec: float | None = None,
    width: int = 1280,
    height: int = 720,
    bg_frame_path: str | None = None,
) -> tuple[dict[str, Any], list[tuple[float, float]], float, list[float], Image.Image, bool, list[Path] | None]:
    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")

    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None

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
        if len(route_coords) > 260:
            idxs = np.linspace(0, len(route_coords) - 1, 260).round().astype(int)
            route_coords = [route_coords[int(i)] for i in idxs]
        dur = max(1.0, float(points[-1]["t_rel_sec"]))
        target_t = float(sample_t_sec) if sample_t_sec is not None else dur * 0.55
        sample = lookup_telemetry_at(points, target_t)
        # 预览阶段补全峰值展示字段
        spds = [float(p.get("speed_kmh") or 0.0) for p in points]
        pwrs = [float(p.get("power")) for p in points if p.get("power") is not None]
        if spds:
            sample["peak_speed_kmh"] = round(max(spds), 1)
        if pwrs:
            sample["peak_power"] = int(round(max(pwrs)))
        progress_ratio = max(0.0, min(1.0, target_t / dur))
        elev_series = [float(p["elevation_m"]) for p in points if p.get("elevation_m") is not None]
        if len(elev_series) > 80:
            e_idxs = np.linspace(0, len(elev_series) - 1, 80).round().astype(int)
            elev_series = [elev_series[int(i)] for i in e_idxs]
    else:
        sample, route_coords, progress_ratio, elev_series = _demo_route_and_sample()
        is_demo = True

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
                    src_im = im.convert("RGB")
                    # 居中裁切适配目标画幅（支持 16:9 与 9:16 预览底图不拉伸变形）
                    sw, sh = src_im.size
                    tgt_ratio = width / float(height)
                    src_ratio = sw / float(sh)
                    if src_ratio > tgt_ratio:
                        nw = int(round(sh * tgt_ratio))
                        x0 = max(0, (sw - nw) // 2)
                        src_im = src_im.crop((x0, 0, x0 + nw, sh))
                    elif src_ratio < tgt_ratio:
                        nh = int(round(sw / tgt_ratio))
                        y0 = max(0, (sh - nh) // 2)
                        src_im = src_im.crop((0, y0, sw, y0 + nh))
                    bg_img = src_im.resize((width, height), Image.Resampling.LANCZOS)
                break
            except OSError:
                continue

    if bg_img is None:
        bg_img = _synthesize_road_backdrop(width, height)

    return sample, route_coords, progress_ratio, elev_series, bg_img, is_demo, raw_dirs


def render_hud_preview_png(
    episode_name: str,
    telemetry_file: str | None = None,
    sample_t_sec: float | None = None,
    width: int = 1280,
    height: int = 720,
    bg_frame_path: str | None = None,
    hud_style: str | None = None,
    hud_scale: float | None = None,
    hud_opacity: float | None = None,
    out_filename: str = "hud_preview.png",
) -> dict[str, Any]:
    """生成带实景骑行背景的 HUD 预览 PNG 到 02_work/hud_overlay/<out_filename>（支持全部 5 套皮肤）。"""
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name)
    hud_cfg = _apply_hud_overrides(
        load_hud_config(), hud_scale=hud_scale, hud_opacity=hud_opacity, episode_state=state
    )
    eff_style = normalize_hud_theme(
        hud_style or ("velon_peloton" if state.get("video_mode") == "kom_descent" else "safa_minimal")
    )

    sample, route_coords, progress_ratio, elev_series, bg_img, is_demo, raw_dirs = _load_preview_context(
        episode_name=episode_name,
        telemetry_file=telemetry_file,
        sample_t_sec=sample_t_sec,
        width=width,
        height=height,
        bg_frame_path=bg_frame_path,
    )

    hud_layer = render_hud_frame_image(
        sample,
        route_coords,
        progress_ratio,
        width,
        height,
        hud_config=hud_cfg,
        hud_style=eff_style,
        elev_series=elev_series,
    )
    composed = Image.alpha_composite(bg_img.convert("RGBA"), hud_layer)

    out_png = ep_dir / "02_work" / "hud_overlay" / out_filename
    assert_not_raw_write(out_png, raw_dirs=raw_dirs)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    composed.save(out_png, format="PNG")

    return {
        "rel_path": safe_rel_path(out_png),
        "abs_path": str(out_png.resolve()),
        "sample": sample,
        "hud_style": eff_style,
        "hud_scale": float((hud_cfg.get("layout") or {}).get("hud_scale", 1.0)),
        "hud_opacity": float((hud_cfg.get("layout") or {}).get("hud_opacity", 1.0)),
        "width": width,
        "height": height,
        "is_demo_sample": is_demo,
    }


def render_hud_theme_gallery(
    episode_name: str,
    telemetry_file: str | None = None,
    sample_t_sec: float | None = None,
    width: int = 1280,
    height: int = 720,
    bg_frame_path: str | None = None,
    hud_scale: float | None = None,
    hud_opacity: float | None = None,
) -> dict[str, Any]:
    """一键在同张实景骑行画面上渲染全部 5 套 HUD 皮肤对比图，保存至 02_work/hud_overlay/themes/。"""
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name)
    hud_cfg = _apply_hud_overrides(
        load_hud_config(), hud_scale=hud_scale, hud_opacity=hud_opacity, episode_state=state
    )
    sample, route_coords, progress_ratio, elev_series, bg_img, is_demo, raw_dirs = _load_preview_context(
        episode_name=episode_name,
        telemetry_file=telemetry_file,
        sample_t_sec=sample_t_sec,
        width=width,
        height=height,
        bg_frame_path=bg_frame_path,
    )

    themes_dir = ep_dir / "02_work" / "hud_overlay" / "themes"
    assert_not_raw_write(themes_dir, raw_dirs=raw_dirs)
    themes_dir.mkdir(parents=True, exist_ok=True)

    items: list[dict[str, Any]] = []
    bg_rgba = bg_img.convert("RGBA")
    for t in HUD_THEMES:
        tid = t["id"]
        hud_layer = render_hud_frame_image(
            sample,
            route_coords,
            progress_ratio,
            width,
            height,
            hud_config=hud_cfg,
            hud_style=tid,
            elev_series=elev_series,
        )
        composed = Image.alpha_composite(bg_rgba, hud_layer)
        out_png = themes_dir / f"theme_{tid}.png"
        composed.save(out_png, format="PNG")
        items.append(
            {
                **t,
                "rel_path": safe_rel_path(out_png),
                "abs_path": str(out_png.resolve()),
                "width": width,
                "height": height,
            }
        )

    return {
        "episode": episode_name,
        "is_demo_sample": is_demo,
        "sample": sample,
        "items": items,
    }


def _elapsed(seconds: float) -> str:
    minutes, sec = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return (f"{hours}:" if hours else "") + f"{minutes:02d}:{sec:02d}"


def _segment_text(draw: ImageDraw.ImageDraw, text: str, x: float, y: float, size: float, max_width: float,
                  cfg: dict, role: str = "mono", color: tuple = (250, 250, 248)) -> None:
    font = _resolve_font(role, round(size), cfg)
    length = draw.textlength(text, font=font)
    if length > max_width:
        font = _resolve_font(role, int(size * max_width / length), cfg)
    draw.text((x, y), text, font=font, anchor="mm", fill=color, stroke_width=1, stroke_fill=(13, 15, 15))


def segment_card_metrics(stats: dict) -> list[tuple[str, str]]:
    """只使用同一份赛段统计，不带整程数据、估计功率或示例字段。"""
    fields = [
        ("用时", _elapsed(stats["duration_sec"])),
        ("距离", f"{stats['distance_km']:.3f} km"),
        ("爬升", f"{stats['ascent_m']:.1f} m"),
        ("均坡", f"{stats['avg_grade_pct']:+.1f}%"),
        ("均速", f"{stats['avg_speed_kmh']:.1f} km/h"),
        ("爬升速度  VAM", f"{stats['vam']:.0f} m/h"),
    ]
    if stats.get("avg_hr") is not None:
        fields.append(("平均心率", f"{stats['avg_hr']:g} bpm"))
    if stats.get("avg_power") is not None:
        fields.append(("平均功率", f"{stats['avg_power']:g} W"))
    return fields


def segment_scorecard(selection: dict, profile: dict, width: int, height: int) -> Image.Image:
    cfg = load_hud_config()
    image = Image.new("RGB", (width, height), (22, 24, 23))
    draw = ImageDraw.Draw(image)
    _segment_text(draw, selection["name"], width / 2, height * .16, height * .064, width * .85, cfg, "cjk")
    chart = _draw_graded_elevation_widget(profile["elevation"], 1, int(width * .90), int(height * .21),
                                          (255, 90, 31, 245), False, profile)
    image.paste(chart, (int(width * .05), int(height * .23)), chart)
    metrics = segment_card_metrics(selection["stats"])
    cols = (len(metrics) + 1) // 2
    for i, (label, value) in enumerate(metrics):
        row, col = divmod(i, cols)
        count = cols if row == 0 else len(metrics) - cols
        cell = width * .86 / cols
        x = width / 2 + (col + .5 - count / 2) * cell
        y = height * (.53 + row * .20)
        _segment_text(draw, label, x, y, height * .031, cell * .95, cfg, "cjk", (191, 194, 188))
        _segment_text(draw, value, x, y + height * .075, height * .050, cell * .95, cfg)
    return image


def _segment_overlay(base: Image.Image, sample: dict, progress: float, profile: dict, cfg: dict) -> Image.Image:
    image = base.copy()
    w, h = image.size
    chart = _draw_graded_elevation_widget(profile["elevation"], progress, int(w * .30), int(h * .13),
                                          (255, 90, 31, 245), True, profile)
    image.alpha_composite(chart, (int(w * .036), int(h * .825)))
    dist = sample["remaining_m"]
    fields = [
        ("已用时间", _elapsed(sample["elapsed_sec"])),
        ("剩余距离", f"{dist / 1000:.2f} km" if dist >= 1000 else f"{dist:.0f} m"),
        ("剩余爬升", f"{sample['remaining_ascent_m']:.0f} m"),
        ("坡度", f"{sample['grade_pct']:+.1f}%"),
        ("速度  km/h", f"{sample['speed_kmh']:.1f}"),
    ]
    if sample.get("hr") is not None:
        fields.append(("心率  bpm", str(sample["hr"])))
    if sample.get("power") is not None:
        fields.append(("功率  W", str(sample["power"])))
    draw = ImageDraw.Draw(image)
    cell = w * .62 / len(fields)
    for i, (label, value) in enumerate(fields):
        x = w * .35 + (i + .5) * cell
        _segment_text(draw, label, x, h * .858, h * .024, cell * .94, cfg, "cjk", (222, 226, 220))
        _segment_text(draw, value, x, h * .919, h * .039, cell * .94, cfg)
    return image


def _segment_pts(samples: list[dict], fps: int) -> str:
    # 每镜起点可能不在 4Hz 网格上，按实际切点校正后再升帧，防止切到下一镜还显示上一镜进度。
    ticks = fps * 4
    expr = f"N*{fps}"
    shift = 0
    for i, entry in enumerate(samples):
        delta = round(entry["t_timeline_sec"] * ticks) - i * fps - shift
        if delta:
            expr += f"{delta:+d}*gte(N,{i})"
            shift += delta
    return f"settb=1/{ticks},setpts='{expr}',fps={fps}"


def render_hud_overlay_video(
    episode_name: str,
    telemetry_points: list[dict[str, Any]],
    timeline_samples: list[dict[str, Any]],
    width: int,
    height: int,
    fps: int,
    out_mov: Path,
    hud_config: dict[str, Any] | None = None,
    hud_style: str = "safa_minimal",
    hud_scale: float | None = None,
    hud_opacity: float | None = None,
    progress_cb: Callable[[str, float], None] | None = None,
    segment_profile: dict[str, Any] | None = None,
) -> Path:
    """高效渲染带 Alpha 通道的透明 HUD 视频（3s 平滑滤波 + 4Hz 遥测刷新 + ffmpeg 管道升帧至目标 fps）。"""
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name) if ep_dir.is_dir() else {}
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    out_path = Path(out_mov)
    assert_not_raw_write(out_path, raw_dirs=raw_dirs)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cfg = _apply_hud_overrides(
        hud_config, hud_scale=hud_scale, hud_opacity=hud_opacity, episode_state=state
    )
    layout = cfg.get("layout", {})
    theme = normalize_hud_theme(hud_style)
    hud_fps = 4
    smooth_sec = float((cfg.get("sync_policy") or {}).get("default_smooth_window_sec", 3.0))

    if not timeline_samples:
        raise ValueError("timeline_samples 为空，无法渲染 HUD 透明视频层")

    smoothed_samples = timeline_samples if segment_profile else smooth_timeline_samples(
        timeline_samples, hud_fps=hud_fps, window_sec=smooth_sec
    )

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

    elev_series = [float(p["elevation_m"]) for p in (telemetry_points or []) if p.get("elevation_m") is not None]
    if len(elev_series) > 80:
        e_idxs = np.linspace(0, len(elev_series) - 1, 80).round().astype(int)
        elev_series = [elev_series[int(i)] for i in e_idxs]

    scale = max(0.6, min(1.8, float(layout.get("hud_scale", 1.0))))
    scrim_ratio = float(layout.get("bottom_scrim_height_ratio", 0.16)) * min(1.45, max(0.85, scale))
    base_scrim = (
        _build_bottom_scrim(
            width,
            height,
            scrim_ratio,
            int(layout.get("bottom_scrim_max_alpha", 105)),
        )
        if theme == "safa_minimal"
        else Image.new("RGBA", (width, height), (0, 0, 0, 0))
    )
    if segment_profile:
        base_scrim = _build_bottom_scrim(width, height, .30, 220)
    blank_bytes = bytes(width * height * 4)
    total_steps = len(smoothed_samples)

    is_cancel_fn = getattr(_config, "is_cancelled", None)
    reg_fn = getattr(_config, "register_subprocess", None)
    unreg_fn = getattr(_config, "unregister_subprocess", None)
    drain_fn = getattr(_config, "start_pipe_drainer", None)

    def _run_pipe(codec_args: list[str]) -> tuple[int, str]:
        if episode_name and callable(is_cancel_fn) and is_cancel_fn(episode_name):
            raise RuntimeError("任务已被用户中止")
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
            _segment_pts(smoothed_samples, fps) if segment_profile else f"fps={fps}",
            *codec_args,
            str(out_path),
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        drain_thread, stderr_chunks = drain_fn(proc.stderr) if callable(drain_fn) else (None, [])
        if episode_name and callable(reg_fn):
            reg_fn(episode_name, proc)
        assert proc.stdin is not None
        try:
            try:
                for idx, entry in enumerate(smoothed_samples):
                    if episode_name and callable(is_cancel_fn) and is_cancel_fn(episode_name):
                        try:
                            proc.terminate()
                        except OSError:
                            pass
                        raise RuntimeError("任务已被用户中止")
                    if entry.get("hud_enabled", True) is False:
                        frame_bytes = blank_bytes
                    elif segment_profile:
                        frame_bytes = _segment_overlay(
                            base_scrim, entry["sample"], entry["progress_ratio"], segment_profile, cfg
                        ).tobytes()
                    else:
                        sample = entry.get("sample") or entry
                        pr = float(entry.get("progress_ratio", 0.0))
                        frame_img = _compose_hud_on_base(
                            base_scrim, sample, projected, pr, width, height, cfg, hud_style=theme, elev_series=elev_series
                        )
                        frame_bytes = frame_img.tobytes()
                    try:
                        proc.stdin.write(frame_bytes)
                    except OSError as exc:
                        if isinstance(exc, BrokenPipeError) or exc.errno in (errno.EPIPE, errno.EINVAL):
                            break
                        raise
                    if progress_cb and (idx % max(1, total_steps // 20) == 0 or idx == total_steps - 1):
                        emit_progress(progress_cb, (idx + 1) / float(total_steps), f"渲染透明 HUD ({theme}) {idx + 1}/{total_steps}...")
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
            out_path.unlink(missing_ok=True)
            raise RuntimeError("任务已被用户中止")
        err_text = b"".join(stderr_chunks).decode("utf-8", errors="ignore")
        return proc.returncode, err_text

    rc, err = _run_pipe(["-c:v", "qtrle", "-pix_fmt", "argb"])
    if rc != 0 or not out_path.is_file():
        rc, err = _run_pipe(["-c:v", "png", "-pix_fmt", "rgba"])
        if rc != 0 or not out_path.is_file():
            raise RuntimeError(f"透明 HUD 视频渲染失败：{err}")

    return out_path
