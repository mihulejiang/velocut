"""VeloTrace 骑行实况进 VeloCut：导入 VeloTrace 导出的实况短片，渲染时放在成片开场或片尾。

VeloTrace 的骑行实况（3D 路线飞越 + 实时数据仪表）只能在浏览器里渲染，导出后是一个 MP4。这里：

- 导入：上传的文件存到 ``episodes/<期次>/01_analysis/velotrace/film-vN.<ext>``（该目录已 gitignore），
  不覆盖、不写 ``00_raw``；期次状态记录文件信息并把开场来源切到 ``velotrace_film``。
- 渲染：位置 ``film_position`` 为 ``intro`` 时替代内置的 2D 轨迹开场；为 ``outro`` 时接在正片之后、
  片尾账单卡之前，开场仍按原逻辑（2D 轨迹开场等）。横屏成片与竖屏高光都用；只做缩放补边到成片分辨率
  与帧率（竖屏实况铺满竖屏，横屏实况上下补黑边），不调色、不叠 VeloCut HUD（实况自带仪表）。
- 声音：默认去掉原声（VeloTrace 实况多带自己的配乐，与 VeloCut 配乐冲突），换成静音轨，配乐照常铺；
  ``film_keep_audio`` 为真时保留原声（无音轨时仍用静音），配乐在实况这段按 ``FILM_BGM_DUCK_DB`` 压低。
- 选了 VeloTrace 实况但文件缺失时直接报错，不悄悄退回 2D 开场。
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any, BinaryIO, Callable

from pipeline.config import (
    FFMPEG_BIN,
    FFPROBE_BIN,
    assert_not_raw_write,
    next_version_path,
    now_iso,
    safe_rel_path,
)
from pipeline.episode_store import (
    append_production_log,
    get_episode_dir,
    get_episode_state,
    update_episode_state,
)

INTRO_SOURCES = ("route", "velotrace_film")
FILM_POSITIONS = ("intro", "outro")
# 保留实况原声时配乐在实况段的闪避量：与正片里“有原声的镜头按音频分组 bgm_duck_db 压低配乐”同一机制，
# 实况原声多是成品配乐或解说，按最强一档（口播 voiceover 约 -10.5 dB）再略深一点，避免两段音乐打架。
FILM_BGM_DUCK_DB = -12.0
ALLOWED_EXTS = (".mp4", ".mov", ".m4v", ".webm")
MAX_FILM_BYTES = 1024 * 1024 * 1024
_CHUNK = 1024 * 1024


def _probe(path: Path) -> dict[str, Any]:
    proc = subprocess.run(
        [FFPROBE_BIN, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise ValueError(f"无法读取视频信息：{path.name}")
    data = json.loads(proc.stdout)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if video is None:
        raise ValueError(f"文件里没有视频画面：{path.name}")
    duration = float((data.get("format") or {}).get("duration") or video.get("duration") or 0.0)
    if duration <= 0.2:
        raise ValueError(f"视频时长无效：{path.name}")
    return {
        "duration_sec": round(duration, 3),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "vcodec": video.get("codec_name"),
        "has_audio": any(s.get("codec_type") == "audio" for s in data.get("streams", [])),
    }


def import_film(episode_name: str, filename: str, stream: BinaryIO, length: int) -> dict[str, Any]:
    """把上传的 VeloTrace 实况存进期次并设为开场；返回期次里记录的片段信息。"""
    ep_dir = get_episode_dir(episode_name)
    if not ep_dir.is_dir():
        raise FileNotFoundError(f"期次目录不存在：{episode_name}")
    name = Path(str(filename or "")).name
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise ValueError(f"只支持 {' / '.join(ALLOWED_EXTS)} 视频：{name or '（无文件名）'}")
    if length <= 0:
        raise ValueError("上传的视频内容为空")
    if length > MAX_FILM_BYTES:
        raise ValueError(f"视频超过大小上限（最大 {MAX_FILM_BYTES // (1024 * 1024)} MB）")

    state = get_episode_state(episode_name)
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    out_dir = ep_dir / "01_analysis" / "velotrace"
    assert_not_raw_write(out_dir, raw_dirs=raw_dirs)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = next_version_path(out_dir, "film", ext)
    tmp = out_dir / f".tmp_{target.name}"
    assert_not_raw_write(tmp, raw_dirs=raw_dirs)

    remaining = length
    try:
        with tmp.open("wb") as fh:
            while remaining > 0:
                chunk = stream.read(min(_CHUNK, remaining))
                if not chunk:
                    raise ValueError("上传中断：收到的内容比声明的短")
                fh.write(chunk)
                remaining -= len(chunk)
        info = _probe(tmp)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)

    film = {
        "file": str(target),
        "rel_path": safe_rel_path(target),
        "source_name": name,
        **info,
        "imported_at": now_iso(),
    }

    def _apply(latest: dict[str, Any]) -> None:
        latest["velotrace_film"] = film
        latest["intro_source"] = "velotrace_film"

    update_episode_state(episode_name, _apply)
    append_production_log(
        episode_name,
        "导入 VeloTrace 骑行实况（作为开场）",
        "\n".join(
            [
                f"- **来源文件**：`{name}` -> `{film['rel_path']}`",
                f"- **规格**：{info['width']}×{info['height']} · {info['duration_sec']:.1f}s · {info['vcodec']}",
                "- **用法**：渲染时按设置放在开场（替代内置 2D 轨迹开场）或片尾；不调色、不叠 HUD，默认去掉原声，配乐照常铺。",
            ]
        ),
    )
    return film


def resolve_film_intro(state: dict[str, Any], intro_source: str | None) -> Path | None:
    """开场来源为 VeloTrace 实况时返回片段路径；文件缺失直接报错，不退回 2D 开场。"""
    if (intro_source or "route") != "velotrace_film":
        return None
    film = state.get("velotrace_film") if isinstance(state.get("velotrace_film"), dict) else None
    path = Path(film["file"]) if film and film.get("file") else None
    if path is None or not path.is_file():
        raise FileNotFoundError("开场选了 VeloTrace 实况，但期次里找不到导入的实况文件，请重新导入或改回轨迹开场")
    return path


def resolve_film_options(state: dict[str, Any], opts: dict[str, Any]) -> tuple[str, bool]:
    """读取实况位置（intro / outro）与是否保留原声；渲染参数优先，其次期次设置。"""
    position = str(opts.get("film_position") or state.get("film_position") or "intro").strip().lower()
    if position not in FILM_POSITIONS:
        raise ValueError(f"不支持的 VeloTrace 实况位置：{position}（可选 intro / outro）")
    raw_keep = opts.get("film_keep_audio")
    keep_audio = bool(raw_keep if raw_keep is not None else state.get("film_keep_audio", False))
    return position, keep_audio


def film_segment_fingerprint(
    film: Path,
    out_w: int,
    out_h: int,
    fps: int,
    fade_in: bool,
    fade_out: bool,
    keep_audio: bool,
    enc_args: list[str],
) -> str:
    st = film.stat()
    payload = json.dumps(
        {"v": 2, "f": str(film.resolve()), "s": st.st_size, "m": st.st_mtime_ns, "w": out_w, "h": out_h,
         "fps": fps, "fin": fade_in, "fout": fade_out, "audio": keep_audio, "enc": enc_args},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def build_film_segment_cmd(
    film: Path,
    out_mp4: Path,
    *,
    out_w: int,
    out_h: int,
    fps: int,
    duration_sec: float,
    fade_out: bool,
    enc_args: list[str],
    fade_in: bool = False,
    keep_audio: bool = False,
) -> list[str]:
    """把实况规格化成与其它分段一致的片段：同分辨率、帧率、时间基、像素格式与 AAC 48k 立体声轨，便于拼接。

    ``keep_audio`` 为真时用实况原声（重采样到 48k 立体声，按片段时长补静音/截断，随画面淡入淡出）；
    否则（或实况没有音轨）用静音轨。
    """
    n_frames = max(1, int(round(duration_sec * fps)))
    dur = n_frames / float(fps)
    fade_d = min(0.6, dur * 0.2)
    vf = (
        f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease:flags=lanczos,"
        f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps={fps},format=yuv420p"
    )
    if fade_in:
        vf += f",fade=t=in:st=0:d={fade_d:.3f}"
    if fade_out:
        vf += f",fade=t=out:st={max(0.0, dur - fade_d):.3f}:d={fade_d:.3f}"
    if keep_audio:
        af = (
            f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=PTS-STARTPTS,"
            f"apad=whole_dur={dur:.6f},atrim=0:{dur:.6f}"
        )
        if fade_in:
            af += f",afade=t=in:st=0:d={fade_d:.3f}"
        if fade_out:
            af += f",afade=t=out:st={max(0.0, dur - fade_d):.3f}:d={fade_d:.3f}"
        audio_args = ["-map", "0:v:0", "-map", "0:a:0", "-af", af]
        silence_input: list[str] = []
    else:
        audio_args = ["-map", "0:v:0", "-map", "1:a:0"]
        silence_input = ["-f", "lavfi", "-t", f"{dur:.6f}", "-i", "anullsrc=r=48000:cl=stereo"]
    pix_fmt_args = [] if "-pix_fmt" in enc_args else ["-pix_fmt", "yuv420p"]
    return [
        FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(film),
        *silence_input,
        *audio_args,
        "-frames:v", str(n_frames), "-vf", vf,
        "-video_track_timescale", str(fps * 1000),
        *enc_args,
        *pix_fmt_args,
        "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2",
        "-map_metadata", "-1",
        str(out_mp4),
    ]


def prepare_film_segment(
    film: Path,
    *,
    cache_dir: Path | None,
    fallback_path: Path,
    out_w: int,
    out_h: int,
    fps: int,
    fade_in: bool,
    fade_out: bool,
    keep_audio: bool,
    enc_args: list[str],
    raw_dirs: list[Path] | None,
    run: Callable[[list[str]], None],
) -> tuple[Path, float, bool, bool]:
    """规格化实况片段（横屏成片与竖屏高光共用）；有缓存目录时按参数指纹复用。

    返回 (片段路径, 片段时长, 是否命中缓存, 是否带实况原声)。``run`` 由调用方传入实际执行 ffmpeg 的函数（带取消与报错）。
    """
    info = _probe(film)
    n_frames = max(1, int(round(info["duration_sec"] * fps)))
    seg_dur = round(n_frames / float(fps), 3)
    use_audio = bool(keep_audio and info["has_audio"])
    if cache_dir is not None:
        key = film_segment_fingerprint(film, out_w, out_h, fps, fade_in, fade_out, use_audio, enc_args)
        target = cache_dir / f"vtfilm_{key}.mp4"
        if target.is_file() and target.stat().st_size > 1024:
            return target, seg_dur, True, use_audio
    else:
        target = fallback_path
    tmp = target.with_name(f".tmp_{target.name}")
    assert_not_raw_write(tmp, raw_dirs=raw_dirs)
    run(
        build_film_segment_cmd(
            film,
            tmp,
            out_w=out_w,
            out_h=out_h,
            fps=fps,
            duration_sec=info["duration_sec"],
            fade_in=fade_in,
            fade_out=fade_out,
            keep_audio=use_audio,
            enc_args=enc_args,
        )
    )
    tmp.replace(target)
    return target, seg_dur, False, use_audio
