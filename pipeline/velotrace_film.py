"""骑迹（VeloTrace）骑行实况进 VeloCut：导入骑迹导出的实况短片，渲染时作为成片开场。

骑迹的骑行实况（3D 路线飞越 + 实时数据仪表）只能在浏览器里渲染，导出后是一个 MP4。这里：

- 导入：上传的文件存到 ``episodes/<期次>/01_analysis/velotrace/film-vN.<ext>``（该目录已 gitignore），
  不覆盖、不写 ``00_raw``；期次状态记录文件信息并把开场来源切到 ``velotrace_film``。
- 渲染：替代内置的 2D 轨迹开场。只做缩放补边到成片分辨率与帧率，不调色、不叠 VeloCut HUD
  （实况自带仪表），原声去掉（骑迹实况多带自己的配乐，与 VeloCut 配乐冲突），换成静音轨，配乐照常铺。
- 选了骑迹开场但文件缺失时直接报错，不悄悄退回 2D 开场。
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any, BinaryIO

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
    }


def import_film(episode_name: str, filename: str, stream: BinaryIO, length: int) -> dict[str, Any]:
    """把上传的骑迹实况存进期次并设为开场；返回期次里记录的片段信息。"""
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
        "导入骑迹骑行实况（作为开场）",
        "\n".join(
            [
                f"- **来源文件**：`{name}` -> `{film['rel_path']}`",
                f"- **规格**：{info['width']}×{info['height']} · {info['duration_sec']:.1f}s · {info['vcodec']}",
                "- **用法**：渲染时替代内置 2D 轨迹开场；不调色、不叠 HUD，原声去掉，配乐照常铺。",
            ]
        ),
    )
    return film


def resolve_film_intro(state: dict[str, Any], intro_source: str | None) -> Path | None:
    """开场来源为骑迹实况时返回片段路径；文件缺失直接报错，不退回 2D 开场。"""
    if (intro_source or "route") != "velotrace_film":
        return None
    film = state.get("velotrace_film") if isinstance(state.get("velotrace_film"), dict) else None
    path = Path(film["file"]) if film and film.get("file") else None
    if path is None or not path.is_file():
        raise FileNotFoundError("开场选了骑迹实况，但期次里找不到导入的实况文件，请重新导入或改回轨迹开场")
    return path


def film_segment_fingerprint(film: Path, out_w: int, out_h: int, fps: int, fade_out: bool, vcodec: str) -> str:
    st = film.stat()
    payload = json.dumps(
        {"v": 1, "f": str(film.resolve()), "s": st.st_size, "m": st.st_mtime_ns, "w": out_w, "h": out_h,
         "fps": fps, "fade": fade_out, "codec": vcodec},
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
) -> list[str]:
    """把实况规格化成与其它分段一致的片段：同分辨率、帧率、时间基、像素格式与静音 AAC 轨，便于拼接。"""
    n_frames = max(1, int(round(duration_sec * fps)))
    dur = n_frames / float(fps)
    vf = (
        f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease:flags=lanczos,"
        f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps={fps},format=yuv420p"
    )
    if fade_out:
        fade_d = min(0.6, dur * 0.2)
        vf += f",fade=t=out:st={max(0.0, dur - fade_d):.3f}:d={fade_d:.3f}"
    return [
        FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(film),
        "-f", "lavfi", "-t", f"{dur:.6f}", "-i", "anullsrc=r=48000:cl=stereo",
        "-map", "0:v:0", "-map", "1:a:0",
        "-frames:v", str(n_frames), "-vf", vf,
        "-video_track_timescale", str(fps * 1000),
        *enc_args,
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2",
        "-map_metadata", "-1",
        str(out_mp4),
    ]
