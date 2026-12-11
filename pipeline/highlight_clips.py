"""高光片段导出：把分镜里的镜头逐段导出成带真实拍摄时间的短视频，交给 VeloTrace 路线影片使用。

VeloTrace 的骑行实况可以插入运动相机片段，按视频里的拍摄时间（MP4 ``mvhd`` creation time，精确到秒）或
文件名里的时间放到路线对应位置。这里导出的每段：

- 画面：与成片同一套 HDR 调色（不叠 HUD、不加淡入淡出，VeloTrace 自己画仪表与转场），默认 1920×1080 H.264。
- 时间：原片 ``creation_time`` + 镜头入点 + 已核验的 ``offset_sec``（视频时钟到码表时钟的校正）。入点向后
  挪到整秒，使写入的整秒时间就是片段第一帧的真实时刻。
- 文件名：相机风格 ``VID_YYYYMMDD_HHMMSS_<镜头号>.mp4``（骑行当地时间），容器时间缺失时 VeloTrace 仍能按名定位。
- 版本目录 ``03_export/highlights-vN/``，附 ``highlights.json`` 清单；不覆盖历史版本，不碰原片。
"""

from __future__ import annotations

import errno
import math
import os
import re
import shutil
import uuid
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, Callable

from pipeline.config import (
    FFMPEG_BIN,
    assert_not_raw_write,
    detect_environment,
    h264_hw_args,
    preferred_h264_hw_encoder,
    emit_progress,
    load_audio_profiles,
    load_color_presets,
    load_json,
    now_iso,
    safe_rel_path,
    save_json,
)
from pipeline.episode_store import (
    append_production_log,
    get_episode_dir,
    get_episode_state,
    load_shotlist,
    update_episode_state,
)
from pipeline.renderer import _parse_resolution, _pick_preset_for_shot, _run_ffmpeg, build_hdr_vf
from pipeline.telemetry import _parse_iso_epoch

DEFAULT_RESOLUTION = "1920x1080"
#: 整秒对齐后短于这个长度的镜头不导出（VeloTrace 最短截取约 2 秒）。
MIN_CLIP_SEC = 1.0


def _ride_timezone(state: dict[str, Any]) -> tzinfo | None:
    """VeloTrace 数据包里的骑行当地时区；没有关联 VeloTrace 活动时返回 None。"""
    link = state.get("velotrace") if isinstance(state.get("velotrace"), dict) else {}
    package_file = link.get("package_file") if link else None
    if package_file and Path(package_file).is_file():
        package = load_json(Path(package_file), default={}) or {}
        zone = (package.get("activity") or {}).get("timezone")
        if zone:
            try:
                from zoneinfo import ZoneInfo

                return ZoneInfo(str(zone))
            except Exception:
                pass
    return None


def _camera_timezone(source_name: str, clip_epoch: float) -> tzinfo | None:
    """相机所在时区：原片文件名里的本地时间（如 Insta360 的 VID_20261115_082052）减去文件记录的 UTC 时间。"""
    m = re.search(r"(\d{4})(\d{2})(\d{2})[_-]?(\d{2})(\d{2})(\d{2})", source_name)
    if not m:
        return None
    try:
        named = datetime(*map(int, m.groups()), tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None
    # 文件名只到秒、相机写入可能差几秒：按 15 分钟取整，且限定在合法时区范围内
    quarter_hours = round((named - clip_epoch) / 900.0)
    if abs(quarter_hours) > 14 * 4:
        return None
    return timezone(timedelta(minutes=15 * quarter_hours))


def _next_highlights_dir(export_dir: Path) -> Path:
    """``highlights-vN`` 递增目录，永不复用已有目录。"""
    version = 1
    if export_dir.is_dir():
        for entry in export_dir.iterdir():
            name = entry.name
            if name.startswith("highlights-v") and name[len("highlights-v") :].isdigit():
                version = max(version, int(name[len("highlights-v") :]) + 1)
    candidate = export_dir / f"highlights-v{version}"
    while candidate.exists():
        version += 1
        candidate = export_dir / f"highlights-v{version}"
    return candidate


def _verified_offset(ep_dir: Path) -> tuple[float, bool]:
    """已核验的视频 -> 码表时钟偏移；未核验时为 0。"""
    sync = load_json(ep_dir / "01_analysis" / "hud_sync_verified.json", default=None)
    if isinstance(sync, dict) and sync.get("verified") and len(sync.get("events", [])) >= 2:
        try:
            return float(sync["offset_sec"]), True
        except (KeyError, TypeError, ValueError):
            pass
    return 0.0, False


def plan_highlight_clips(
    episode_name: str,
    shot_ids: list[str] | None = None,
    fps_override: int | None = None,
) -> dict[str, Any]:
    """按分镜算出每段的源文件、整秒对齐后的入点、帧数与真实拍摄时间（不编码）。"""
    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")
    state = get_episode_state(episode_name)
    shotlist, shotlist_name = load_shotlist(episode_name)
    if not isinstance(shotlist, dict) or not shotlist.get("shots"):
        raise ValueError("未找到有效分镜单（shots 为空），请先完成分镜编排")

    fps = int(fps_override or shotlist.get("target_fps", 24) or 24)
    raw_dir = Path(state.get("raw_dir") or (ep_dir / "00_raw" / "video"))
    media_inv = load_json(ep_dir / "01_analysis" / "media_inventory.json", default=None)
    clip_lookup: dict[str, dict[str, Any]] = {}
    if isinstance(media_inv, dict):
        for c in media_inv.get("clips", []):
            clip_lookup[str(c.get("filename", ""))] = c
            if c.get("rel_path"):
                clip_lookup[str(c.get("rel_path"))] = c
            clip_lookup[str(c.get("id", ""))] = c

    offset_sec, offset_verified = _verified_offset(ep_dir)
    ride_zone = _ride_timezone(state)
    system_zone = datetime.now().astimezone().tzinfo or timezone.utc
    zone_sources: set[str] = set()
    wanted = {str(s).strip() for s in shot_ids} if shot_ids else None

    planned: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    used_names: set[str] = set()
    for idx, shot in enumerate(shotlist["shots"]):
        shot_id = str(shot.get("shot_id") or f"C{idx + 1:02d}")
        if wanted is not None and shot_id not in wanted:
            continue
        cinfo = clip_lookup.get(str(shot.get("filename", ""))) or clip_lookup.get(str(shot.get("clip_id", ""))) or {}
        src = Path(cinfo["abs_path"]) if cinfo.get("abs_path") else raw_dir / str(shot.get("filename", ""))
        if not src.is_file():
            skipped.append({"shot_id": shot_id, "reason": f"找不到原片：{src.name}"})
            continue
        clip_epoch = _parse_iso_epoch(cinfo.get("creation_time"))
        if clip_epoch is None:
            skipped.append({"shot_id": shot_id, "reason": "原片没有拍摄时间（creation_time），VeloTrace 无法定位"})
            continue

        start_sec = float(shot.get("start_sec", 0.0))
        end_sec = float(shot.get("end_sec", start_sec + 4.0))
        true_start = clip_epoch + start_sec + offset_sec
        # 入点挪到下一个整秒：mvhd 只记整秒，这样写入的时间就是第一帧的真实时刻
        whole = math.ceil(true_start - 1e-6)
        shift = max(0.0, whole - true_start)
        aligned_start = start_sec + shift
        n_frames = int(math.floor((end_sec - aligned_start) * fps + 1e-6))
        if n_frames < MIN_CLIP_SEC * fps:
            skipped.append({"shot_id": shot_id, "reason": "镜头太短，整秒对齐后不足 1 秒"})
            continue

        recorded = datetime.fromtimestamp(whole, tz=timezone.utc)
        # 文件名用骑行当地时间（VeloTrace 按骑行时区读文件名）：VeloTrace 时区 > 相机文件名推算 > 本机时区
        camera_zone = None if ride_zone else _camera_timezone(src.name, clip_epoch)
        zone = ride_zone or camera_zone or system_zone
        zone_sources.add("velotrace" if ride_zone else "camera_filename" if camera_zone else "system")
        local_name = recorded.astimezone(zone).strftime("VID_%Y%m%d_%H%M%S")
        filename = f"{local_name}_{shot_id}.mp4"
        while filename in used_names:  # 同一秒的两个镜头（多机位）
            filename = filename.replace(".mp4", "-b.mp4")
        used_names.add(filename)

        planned.append(
            {
                "shot_id": shot_id,
                "filename": filename,
                "source_file": src.name,
                "source_path": str(src),
                "source_in_sec": round(aligned_start, 3),
                "n_frames": n_frames,
                "duration_sec": round(n_frames / float(fps), 3),
                "recorded_at": recorded.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "recorded_local": recorded.astimezone(zone).isoformat(),
                "src_width": int(cinfo.get("width") or 0),
                "src_height": int(cinfo.get("height") or 0),
                "has_audio": bool(cinfo.get("acodec")) if cinfo else True,
                "notes": str(shot.get("notes") or ""),
                "act": str(shot.get("act") or ""),
                "_shot": shot,
            }
        )

    return {
        "episode_name": episode_name,
        "shotlist": shotlist_name,
        "fps": fps,
        "offset_sec": round(offset_sec, 3),
        "offset_verified": offset_verified,
        "timezone": str(ride_zone) if ride_zone else None,
        "timezone_sources": sorted(zone_sources),
        "clips": planned,
        "skipped": skipped,
    }


def export_highlight_clips(
    episode_name: str,
    options: dict[str, Any] | None = None,
    progress_cb: Callable[..., None] | None = None,
) -> dict[str, Any]:
    """导出 ``03_export/highlights-vN/``：每个镜头一段调色短片 + ``highlights.json`` 清单。"""
    opts = dict(options or {})
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None

    shot_ids = opts.get("shot_ids")
    plan = plan_highlight_clips(episode_name, shot_ids=list(shot_ids) if shot_ids else None)
    if not plan["clips"]:
        reasons = "；".join(f"{s['shot_id']} {s['reason']}" for s in plan["skipped"]) or "分镜里没有可导出的镜头"
        raise ValueError(f"没有可导出的高光片段：{reasons}")

    out_w, out_h = _parse_resolution(str(opts.get("resolution") or DEFAULT_RESOLUTION), (1920, 1080))
    fps = int(plan["fps"])

    color_data = load_color_presets()
    presets_map = color_data.get("presets", {})
    default_daylight = str(opts.get("color_preset") or color_data.get("default_preset") or "safa_hdr_daylight")
    default_golden = str(opts.get("golden_preset") or "safa_hdr_golden_hour")
    audio_groups = load_audio_profiles().get("groups", {})

    hw_encoders = detect_environment().get("ffmpeg", {}).get("hw_encoders", [])
    hw_enc = None if opts.get("force_software") else preferred_h264_hw_encoder(hw_encoders)
    enc_args = (
        h264_hw_args(hw_enc, "16M")
        if hw_enc
        else ["-c:v", "libx264", "-preset", "fast", "-crf", "18", "-profile:v", "high"]
    )

    export_dir = ep_dir / "03_export"
    assert_not_raw_write(export_dir, raw_dirs=raw_dirs)
    export_dir.mkdir(parents=True, exist_ok=True)
    staging_dir = export_dir / f".staging_highlights_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    assert_not_raw_write(staging_dir, raw_dirs=raw_dirs)
    staging_dir.mkdir(parents=True)

    pix_fmt_args = [] if "-pix_fmt" in enc_args else ["-pix_fmt", "yuv420p"]
    exported: list[dict[str, Any]] = []
    total = len(plan["clips"])
    try:
        for i, clip in enumerate(plan["clips"]):
            emit_progress(progress_cb, 0.05 + 0.9 * (i / total), f"导出高光 {i + 1}/{total}：{clip['shot_id']}")
            shot = clip.pop("_shot")
            _, preset = _pick_preset_for_shot(shot, presets_map, default_daylight, default_golden)
            vf = build_hdr_vf(preset, clip["src_width"], clip["src_height"], out_w, out_h, fps)
            dur = clip["n_frames"] / float(fps)
            target = staging_dir / clip["filename"]
            tmp = staging_dir / f".tmp_{clip['filename']}"
            assert_not_raw_write(tmp, raw_dirs=raw_dirs)

            cmd = [FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{clip['source_in_sec']:.3f}"]
            cmd += ["-i", clip["source_path"]]
            if clip["has_audio"]:
                group = audio_groups.get(str(shot.get("audio_group") or "wind")) or audio_groups.get("wind") or {}
                # 只做风噪低切 / 高切；音量留给 VeloTrace 混音
                af = (
                    f"atrim=0:{dur:.6f},asetpts=PTS-STARTPTS,aresample=48000,"
                    f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                    f"highpass=f={int(group.get('highpass_hz', 240))},lowpass=f={int(group.get('lowpass_hz', 12000))},"
                    f"apad=whole_dur={dur:.6f},atrim=0:{dur:.6f}"
                )
                cmd += ["-map", "0:v:0", "-map", "0:a:0", "-af", af, "-c:a", "aac", "-b:a", "192k"]
            else:
                cmd += ["-map", "0:v:0", "-an"]
            cmd += ["-frames:v", str(clip["n_frames"]), "-vf", vf, *enc_args, *pix_fmt_args]
            # 不继承原片元数据，只写校正后的拍摄时间
            cmd += ["-map_metadata", "-1", "-metadata", f"creation_time={clip['recorded_at']}"]
            cmd += ["-movflags", "+faststart", "-f", "mp4", str(tmp)]
            _run_ffmpeg(cmd, f"导出高光 {clip['shot_id']} 失败", episode_name=episode_name)
            os.replace(tmp, target)

            exported.append(
                {
                    k: clip[k]
                    for k in (
                        "shot_id",
                        "filename",
                        "source_file",
                        "source_in_sec",
                        "duration_sec",
                        "recorded_at",
                        "recorded_local",
                        "act",
                        "notes",
                    )
                }
                | {"size_mb": round(target.stat().st_size / (1024 * 1024), 2)}
            )

        link = state.get("velotrace") if isinstance(state.get("velotrace"), dict) else {}
        manifest = {
            "format": "velocut.highlight-clips",
            "format_version": 1,
            "episode_name": episode_name,
            "exported_at": now_iso(),
            "shotlist": plan["shotlist"],
            "resolution": f"{out_w}x{out_h}",
            "fps": fps,
            "time_basis": "原片 creation_time + 镜头入点 + offset_sec，入点对齐到整秒",
            "offset_sec": plan["offset_sec"],
            "offset_verified": plan["offset_verified"],
            "timezone": plan["timezone"],
            "timezone_sources": plan["timezone_sources"],
            "velotrace_activity_id": (link or {}).get("activity_id"),
            "velotrace_web_url": (link or {}).get("web_url"),
            "clips": exported,
            "skipped": plan["skipped"],
        }
        save_json(staging_dir / "highlights.json", manifest, raw_dirs=raw_dirs)

        out_dir = _next_highlights_dir(export_dir)
        assert_not_raw_write(out_dir, raw_dirs=raw_dirs)
        for attempt in range(32):
            try:
                os.rename(staging_dir, out_dir)
                break
            except OSError as exc:
                if exc.errno in (errno.EEXIST, errno.ENOTEMPTY, errno.EACCES) and attempt < 31:
                    out_dir = _next_highlights_dir(export_dir)
                    assert_not_raw_write(out_dir, raw_dirs=raw_dirs)
                    continue
                raise
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    rel_dir = safe_rel_path(out_dir)
    update_episode_state(
        episode_name,
        lambda latest: latest.update(
            last_highlight_export={"dir": rel_dir, "count": len(exported), "exported_at": manifest["exported_at"]}
        ),
    )
    append_production_log(
        episode_name,
        "导出高光片段（供 VeloTrace 路线影片）",
        "\n".join(
            [
                f"- **目录**：`{rel_dir}`（{len(exported)} 段，{out_w}×{out_h} {fps}fps）",
                f"- **时间校正**：offset_sec = {plan['offset_sec']:+.3f}s"
                + ("（已核验）" if plan["offset_verified"] else "（未核验，按 0 处理）"),
                f"- **跳过**：{'；'.join(s['shot_id'] + ' ' + s['reason'] for s in plan['skipped']) or '无'}",
                "- **用法**：VeloTrace → 骑行实况 → 插入相机片段，选择该目录里的 mp4，按拍摄时间自动落位。",
            ]
        ),
    )
    emit_progress(progress_cb, 100, f"高光片段导出完成：{len(exported)} 段")
    return {"dir": rel_dir, "abs_dir": str(out_dir), "manifest": manifest}
