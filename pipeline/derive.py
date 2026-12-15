"""从已选终版或已审预览派生发布素材。只裁切已审画面与混音，不重跑原片流程。"""
from __future__ import annotations

import json
import math
import re
import shutil
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from . import beat_sync, config, episode_store, qa_publish, renderer, vertical_export

_EXT = {"vertical": ".mp4", "teaser": ".mp4", "cover": ".jpg", "copy": ".md"}
_LABEL = {"vertical": "竖屏短切", "teaser": "预告", "cover": "封面", "copy": "发布文案"}
_LAYOUTS = ["cinema_blur", "crop_fill"]


def _source(ep: Path, state: dict) -> str:
    selected = (state.get("selected_final") or {}).get("filename")
    gate = (state.get("gates") or {}).get("gate_2_preview") or {}
    preview = gate.get("version") if gate.get("status") == "approved" else None
    for name, kind in [(selected, "final"), (preview, "preview")]:
        if isinstance(name, str) and re.fullmatch(rf"(?:{kind}|vertical)-v\d+\.mp4", name):
            path = ep / "03_export" / name
            if path.resolve() == path and path.is_file():
                return name
    return ""


def _directory(ep: Path, source: str = "") -> Path:
    base = ep / "03_export" / "derivatives"
    return base / f"approved-{Path(source).stem}" if source else base


def _check_path(path: Path, state: dict) -> None:
    if path.resolve() != path:
        raise PermissionError("派生目录和文件不能是符号链接")
    config.assert_not_raw_write(path, raw_dirs=[Path(state["raw_dir"])] if state.get("raw_dir") else None)


def get_derivatives(episode_name: str, state: dict) -> dict:
    """只读投影。重选来源时保留所有历史审批；重命名期次时按新目录解析文件。"""
    ep = episode_store.get_episode_dir(episode_name)
    source = _source(ep, state)
    items = []
    for record in (state.get("derivatives") or {}).get("items", []):
        item = {**record, "stale": source != record.get("source_final")}
        if item.get("file"):
            item["file"] = config.safe_rel_path(_directory(ep) / Path(item["file"]).name)
        items.append(item)
    result = {"source_final": source, "items": items}
    if source and any(not i["stale"] and i["status"] == "approved" for i in items):
        result["package_dir"] = config.safe_rel_path(_directory(ep, source))
    return result


def _find(items: list[dict], item_id: str, source: str) -> dict:
    item = next((i for i in items if i["id"] == item_id), None)
    if item is None:
        raise ValueError("未找到指定派生项")
    if not source or item["source_final"] != source:
        raise ValueError("该派生项基于旧成片，请切换回原成片")
    return item


def _requests(options: dict, state: dict, source: str) -> list[dict]:
    if "item_id" in options:
        previous = _find((state.get("derivatives") or {}).get("items", []), options["item_id"], source)
        if previous["status"] not in ("rejected", "failed"):
            raise ValueError("只能重跑被退回或生成失败的派生项")
        return [{**previous["request"], "retry_of": previous["id"]}]
    kind = options.get("kind")
    if kind is not None and (not isinstance(kind, str) or kind not in _EXT):
        raise ValueError("请指定 vertical、teaser、cover 或 copy")
    jobs = []
    if kind in (None, "vertical"):
        count = options.get("count", 2)
        duration = options.get("duration_sec", 25)
        layouts = options.get("layouts", _LAYOUTS)
        if type(count) is not int or not 1 <= count <= 6:
            raise ValueError("竖屏条数应为 1–6 的整数")
        if type(duration) not in (float, int) or not 10 <= duration <= 60:
            raise ValueError("竖屏时长应在 10–60 秒内")
        if not isinstance(layouts, list) or not layouts or any(v not in _LAYOUTS for v in layouts):
            raise ValueError("竖屏版式仅支持 cinema_blur 和 crop_fill")
        for idx in range(count):
            layout = layouts[idx % len(layouts)]
            take = sum(1 for j in jobs if j["layout"] == layout)
            jobs.append({"kind": "vertical", "layout": layout, "duration_sec": duration, "take": take})
    if kind in (None, "teaser"):
        jobs.append({"kind": "teaser"})
    if kind in (None, "cover"):
        jobs.extend({"kind": "cover", "take": i} for i in range(3))
    if kind in (None, "copy"):
        jobs.append({"kind": "copy"})
    return jobs


def _inputs(episode_name: str, options: dict, state: dict) -> tuple[str, dict, list[dict]]:
    ep = episode_store.get_episode_dir(episode_name)
    source = _source(ep, state)
    if not source:
        raise ValueError("请先选定终版或通过闸门 2 审批预览")
    _check_path(_directory(ep), state)
    plan = (state.get("export_plans") or {}).get(source)
    if not plan:
        # 旧版本未记录剪辑快照，只能复用已审分镜。
        if state["gates"]["gate_1_shotlist"]["status"] != "approved":
            raise ValueError("历史成片缺少已批分镜，请先核对闸门 1")
        sl, _ = episode_store.load_shotlist(episode_name)
        beats = config.load_json(ep / "01_analysis" / "beats.json", default={}) or {}
        start = state.get("bgm_start_sec")
        if start is None:
            start = ((sl or {}).get("bgm") or {}).get("bgm_start_sec", beats.get("selected_bgm_start_sec"))
        plan = {"shotlist": sl, "beats": beats, "bgm_start_sec": start or 0, "intro_sec": 0}
    if not (plan.get("shotlist") or {}).get("shots"):
        raise ValueError("成片缺少可用的分镜时间线")
    music = episode_store.get_export_music(ep, state, source)
    beat_file = (plan.get("beats") or {}).get("file")
    if music == {} or (music is None and state.get("disable_bgm")) or (
        music and beat_file and Path(music.get("file") or "").name != Path(beat_file).name
    ):
        plan = {**plan, "beats": {}}
    return source, plan, _requests(options, state, source)


def validate_run(episode_name: str, options: dict) -> None:
    _inputs(episode_name, options, episode_store.get_episode_state(episode_name))


def _bounds(plan: dict, duration: float) -> tuple[float, float]:
    shots = plan["shotlist"]["shots"]
    intro = float(plan.get("intro_sec") or 0)
    lo = intro + float(shots[0].get("timeline_in_sec") or 0)
    hi = min(duration, intro + float(shots[-1].get("timeline_out_sec") or duration))
    if hi <= lo:
        raise ValueError("分镜时间线超出成片范围")
    return lo, hi


def _highlight(plan: dict, take: int = 0, duration: float = 25.0) -> float:
    picks = vertical_export.pick_vertical_highlight_shots(plan["shotlist"], duration)
    ordered = sorted(enumerate(picks), key=lambda p: -beat_sync._score_climax_shot(p[1], p[0], len(picks)))
    shot = ordered[take % len(ordered)][1]
    return float(plan.get("intro_sec") or 0) + (float(shot["timeline_in_sec"]) + float(shot["timeline_out_sec"])) / 2


def plan_teaser(plan: dict, duration: float, fps: float) -> dict:
    """在实际配乐时间轴上找包含 Drop 且最接近 15s 的连续窗口，首尾分别整帧量化。"""
    lo, hi = _bounds(plan, duration)
    if hi - lo < 12 - 1e-5:
        raise ValueError("分镜覆盖不足 12 秒，无法生成预告")
    beats = plan.get("beats") or {}
    start_music = float(plan.get("bgm_start_sec") or 0)
    lock = plan["shotlist"].get("drop_lock_report") or {}
    drop = None
    if beats and lock.get("locked") and lock.get("target_drop_sec") is not None:
        old_start = (plan["shotlist"].get("bgm") or {}).get("bgm_start_sec", start_music)
        drop = float(lock["target_drop_sec"]) + float(old_start) - start_music
    grid = float(beats.get("strong_beat_interval_sec") or beats.get("beat_interval_sec") or 0)
    phase = float(beats.get("phase_sec") or 0)
    if drop is None and beats:
        section = beats.get("sections") or beat_sync._derive_bgm_sections(
            beats.get("rms_1s_db") or [], beats.get("drop_points") or [], phase, grid, duration
        )
        if section.get("primary_drop_sec") is not None and (section.get("climax_drops") or beats.get("sections")):
            drop = float(section["primary_drop_sec"]) - start_music
    if drop is None or not lo <= drop < hi:
        drop = min(hi - 1 / fps, max(lo, _highlight(plan)))
    # 优先使用完整检拍列表，避免按已舍入的拍间隔累积误差。
    points = [float(b["time_sec"]) - start_music for b in beats.get("beats") or []]
    if not points and 0.05 < grid <= 6:
        first = phase - start_music
        last = min(hi, float(beats["duration_sec"]) - start_music) if beats.get("duration_sec") else hi
        points = [first + i * grid for i in range(max(0, math.ceil((lo - first) / grid - 1e-7)),
                                                  math.floor((last - first) / grid + 1e-7) + 1)]
    result = {"fps": fps, "drop_sec": drop, "beat_aligned": bool(points)}
    if points:
        starts = [p for p in points if max(lo, drop - 18) - 1e-6 <= p <= drop]
        ends = [p for p in points if drop < p <= min(hi, drop + 18) + 1e-6]
        pairs = [(s, e) for s in starts for e in ends if 12 <= (round(e * fps) - round(s * fps)) / fps <= 18]
        if not pairs:
            raise ValueError("高潮附近没有满足 12–18 秒的拍点窗口")
        left, right = min(pairs, key=lambda pair: (abs(pair[1] - pair[0] - 15), abs(sum(pair) / 2 - drop)))
        start, end = round(left * fps) / fps, round(right * fps) / fps
        result.update(beat_start_sec=left, beat_end_sec=right,
                      start_error_ms=(start - left) * 1000, end_error_ms=(end - right) * 1000)
    else:
        length = min(15, hi - lo)
        start = round(min(hi - length, max(lo, drop - length / 2)) * fps) / fps
        end = start + round(length * fps) / fps
        result["note"] = "该成片无可用配乐拍点，按分镜高潮截取，未对拍"
    return {**result, "start_sec": start, "end_sec": end, "duration_sec": end - start}


def _probe(name: str, path: Path) -> tuple[float, float, bool]:
    result = config.run_cancellable_subprocess(
        [config.FFPROBE_BIN, "-v", "error", "-show_streams", "-of", "json", str(path)],
        episode_name=name, text=True,
    )
    streams = json.loads(result.stdout or "{}").get("streams", [])
    video = next((s for s in streams if s["codec_type"] == "video"), {})
    duration = float(video.get("duration") or 0)
    fps = qa_publish._parse_fps(video.get("avg_frame_rate"))
    if not duration or not fps:
        raise ValueError("无法读取成片时长和帧率")
    return duration, fps, any(s["codec_type"] == "audio" for s in streams)


def _publish(src: Path, dest: Path) -> None:
    # 审批目录保留独立副本，发布前手动调整不会改写已评版本或缓存。
    with src.open("rb") as inp, dest.open("xb") as out:
        try:
            shutil.copyfileobj(inp, out)
            out.flush()
        except OSError:
            out.close()
            dest.unlink(missing_ok=True)
            raise


def _render_slice(name: str, source: Path, dest: Path, plan: dict, layout: str, has_audio: bool, state: dict) -> None:
    """直接截取已审连续区间，保留原混音和 HUD；柔焦只应用于竖屏的背景。"""
    dur, fps = plan["duration_sec"], plan["fps"]
    fade = f"fade=t=out:st={dur - 0.5:.6f}:d=0.5"
    if layout:
        fg = "scale=1080:-2" if layout == "cinema_blur" else "scale=-2:1080"
        vf = vertical_export.vertical_layout_filter(layout, fg, 1080, "," + fade)
    else:
        vf = f"[0:v]scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1,{fade}[vout]"
    master = config.load_audio_profiles()["master"]
    cache = episode_store.get_episode_dir(name) / "02_work" / "segment_cache"
    key = renderer._cache_key("derive_v1", {"source": renderer._path_sig(source), "plan": plan, "vf": vf, "audio": master})
    cached = cache / f"derive_{key}.mp4"
    _check_path(cached, state)
    if not renderer._cache_usable(cached):
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as tmp:
            work = Path(tmp)
            ff = [config.FFMPEG_BIN, "-hide_banner", "-loglevel", "error", "-nostdin"]
            cut = ["-ss", f"{plan['start_sec']:.9f}", "-t", f"{dur:.9f}", "-i", str(source)]
            audio_args, audio_map = [], []
            if has_audio:
                wav, aac = work / "audio.wav", work / "mix.m4a"
                renderer._run_ffmpeg(
                    [*ff, *cut, "-vn", "-af", "a" + fade, "-ac", "2", "-ar", "48000", str(wav)],
                    "截取成片混音失败", episode_name=name,
                )
                renderer._two_pass_loudnorm(
                    wav, aac, master.get("target_lufs", -14), master.get("target_tp", -1.2),
                    master.get("target_lra", 7), raw_dirs=[Path(state["raw_dir"])], episode_name=name,
                )
                audio_args = ["-i", str(aac)]
                audio_map = ["-map", "1:a", "-c:a", "copy"]
            clip = work / "clip.mp4"
            renderer._run_ffmpeg([
                *ff, *cut, *audio_args, "-filter_complex", vf, "-map", "[vout]", *audio_map,
                "-frames:v", str(round(dur * fps)), "-c:v", "libx264", "-preset", "veryfast", "-crf", "17",
                "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(clip),
            ], "裁切成片失败", episode_name=name)
            clip.replace(cached)
    _publish(cached, dest)


def _generate(name: str, source: Path, dest: Path, request: dict, plan: dict, state: dict) -> dict:
    kind = request["kind"]
    _check_path(dest, state)
    renderer._check_cancelled(name)
    if kind == "copy":
        kit = qa_publish.generate_publish_kit(name, source.name, plan["intro_sec"], copy_only=True,
                                              source_shotlist=plan["shotlist"])
        with dest.open("x", encoding="utf-8") as out:
            out.write(kit["markdown_content"])
        return {}

    duration, fps, has_audio = _probe(name, source)
    lo, hi = _bounds(plan, duration)
    if kind == "cover":
        # 已审分镜中跨度最大的三个镜头。短片只有一两镜时改在镜头内分三个时刻取帧。
        shots = plan["shotlist"]["shots"]
        picks = sorted(shots, key=lambda shot: -float(shot.get("out_dur_sec", 0)))[:3]
        if len(picks) == 3:
            times = sorted(float(plan["intro_sec"]) + (s["timeline_in_sec"] + s["timeline_out_sec"]) / 2 for s in picks)
        else:
            times = [lo + r * (hi - lo) for r in (0.2, 0.5, 0.8)]
        time_sec = times[request["take"]]
        cover = qa_publish.generate_custom_cover(name, video_filename=source.name, time_sec=time_sec, output_path=dest)
        return {"time_sec": cover["time_sec"]}

    if kind == "teaser":
        window = plan_teaser(plan, duration, fps)
    else:
        target = request["duration_sec"]
        center = _highlight(plan, request["take"], target)
        length = round(min(target, hi - lo) * fps) / fps
        start = round(max(lo, min(hi - length, center - length / 2)) * fps) / fps
        window = {"fps": fps, "start_sec": start, "end_sec": start + length, "duration_sec": length}
    _render_slice(name, source, dest, window, request.get("layout", ""), has_audio, state)
    return {"duration_sec": window["duration_sec"], "plan": window}


def run_derivatives(episode_name: str, options: dict, progress_cb: Callable[[int, str], None] | None = None) -> dict:
    ep = episode_store.get_episode_dir(episode_name)
    directory = _directory(ep)
    jobs = []

    def reserve(state: dict) -> None:
        source_name, plan, requests = _inputs(episode_name, options, state)
        directory.mkdir(parents=True, exist_ok=True)
        data = state.setdefault("derivatives", {})
        data["source_final"] = source_name
        items = data.setdefault("items", [])
        # 旧文件被手动移走后也不复用已审过的版本号。
        names = [p.name for p in directory.iterdir()] + [Path(i["file"]).name for i in items]
        for request in requests:
            kind = request["kind"]
            pattern = re.compile(rf"{kind}-v(\d+){re.escape(_EXT[kind])}")
            version = max((int(m[1]) for f in names if (m := pattern.fullmatch(f))), default=0) + 1
            dest = directory / f"{kind}-v{version}{_EXT[kind]}"
            names.append(dest.name)
            item = {
                "id": uuid.uuid4().hex, "kind": kind, "source_final": source_name, "status": "pending",
                "file": config.safe_rel_path(dest), "comment": "", "created_at": config.now_iso(), "request": request,
            }
            if kind == "vertical":
                item.update(layout=request["layout"], duration_sec=request["duration_sec"])
            items.append(item)
            jobs.append((item, dest, plan))

    state = episode_store.update_episode_state(episode_name, reserve)
    source = ep / "03_export" / state["derivatives"]["source_final"]
    finished = 0
    errors = []
    lock = threading.Lock()

    def mark(item: dict, status: str, **fields: Any) -> None:
        nonlocal finished

        def update(latest: dict) -> None:
            current = next(i for i in latest["derivatives"]["items"] if i["id"] == item["id"])
            current.update(status=status, **fields)

        with lock:
            episode_store.update_episode_state(episode_name, update)
            if status != "running":
                finished += 1
            if status == "failed":
                errors.append(f"{_LABEL[item['kind']]}生成失败，{fields['error']}")
            verb = {"running": "生成中", "ready": "待审批", "failed": "失败"}[status]
            config.emit_progress(progress_cb, round(100 * finished / len(jobs)),
                                 f"{_LABEL[item['kind']]}{verb} · {finished}/{len(jobs)}")

    def run_kind(kind: str) -> None:
        for item, dest, plan in jobs:
            if item["kind"] != kind:
                continue
            mark(item, "running")
            try:
                result = _generate(episode_name, source, dest, item["request"], plan, state)
            except Exception as exc:
                mark(item, "failed", error=str(exc))
            else:
                mark(item, "ready", **result)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(run_kind, dict.fromkeys(job[0]["kind"] for job in jobs)))
    episode_store.append_production_log(
        episode_name, "成片派生", f"- 来源 `{source.name}`\n- 本批 " + "、".join(dest.name for _, dest, _ in jobs)
        + ("\n- " + "；".join(errors) if errors else "\n- 待逐项审批"),
    )
    if errors:
        raise RuntimeError("；".join(errors))
    return get_derivatives(episode_name, episode_store.get_episode_state(episode_name))


def review_derivative(episode_name: str, body: dict) -> dict:
    status = body.get("status")
    comment = body.get("comment", "")
    if status not in ("approved", "rejected") or not isinstance(comment, str):
        raise ValueError("请选择通过或退回，意见应为文字")
    ep = episode_store.get_episode_dir(episode_name)

    def review(state: dict) -> None:
        source = _source(ep, state)
        item = _find((state.get("derivatives") or {}).get("items", []), body.get("item_id"), source)
        if item["status"] != "ready":
            raise ValueError("仅可审批当前待审项")
        if status == "approved":
            filename = Path(item["file"]).name
            if not re.fullmatch(r"(?:cover-v\d+\.jpg|copy-v\d+\.md|(?:vertical|teaser)-v\d+\.mp4)", filename):
                raise ValueError("非法派生文件名")
            src = _directory(ep) / filename
            dst = _directory(ep, source) / filename
            _check_path(src, state)
            _check_path(dst, state)
            dst.parent.mkdir(parents=True, exist_ok=True)
            _publish(src, dst)
        item.update(status=status, comment=comment.strip(), reviewed_at=config.now_iso())

    state = episode_store.update_episode_state(episode_name, review)
    episode_store.append_production_log(episode_name, "派生审批",
                                        f"- 项目 `{body['item_id']}` · {status}\n- 意见 {' '.join(comment.splitlines())}")
    return get_derivatives(episode_name, state)


def package_path(episode_name: str) -> Path:
    state = episode_store.get_episode_state(episode_name)
    data = get_derivatives(episode_name, state)
    if not data.get("package_dir"):
        raise ValueError("当前成片尚无通过审批的派生项")
    path = _directory(episode_store.get_episode_dir(episode_name), data["source_final"])
    _check_path(path, state)
    if not path.is_dir():
        raise FileNotFoundError("当前成片的派生发布目录不存在")
    return path
