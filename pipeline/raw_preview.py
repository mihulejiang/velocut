"""受控只读原片预览：只开放当前期次已登记的原片，浏览器解码不了时生成低码率 H.264 预览代理。

- 只认 ``01_analysis/media_inventory.json`` 里登记过的片段，且实际路径必须仍在期次 ``raw_dir`` 内。
- 原片只读打开；预览代理写到 ``02_work/preview_proxy/``，可随时清理，不碰 ``00_raw`` 与原片目录。
"""

from __future__ import annotations

import hashlib
import os
import threading
import uuid
from pathlib import Path
from typing import Any

from pipeline import config as _config
from pipeline.config import (
    FFMPEG_BIN,
    assert_not_raw_write,
    detect_environment,
    h264_hw_args,
    load_json,
    preferred_h264_hw_encoder,
)
from pipeline.episode_store import get_episode_dir, get_episode_state

PREVIEW_EXTENSIONS = {".mp4", ".mov"}
PROXY_WIDTH = 960
_ENV_CACHE_LOCK = threading.Lock()
_CACHED_ENV: dict[str, Any] | None = None


def _get_cached_env() -> dict[str, Any]:
    global _CACHED_ENV
    with _ENV_CACHE_LOCK:
        if _CACHED_ENV is None:
            _CACHED_ENV = detect_environment()
        return _CACHED_ENV


def resolve_raw_clip(episode_name: str, filename: Any) -> Path:
    """按文件名或安全相对路径找到期次登记过的原片；不在清单里、不在 raw_dir 内或不是视频时拒绝。"""
    fname = str(filename or "").strip()
    if (
        not fname
        or "\\" in fname
        or "\x00" in fname
        or fname.startswith("/")
        or fname.startswith(".")
        or ".." in fname.split("/")
        or any(seg == "" or seg.startswith(".") for seg in fname.split("/"))
    ):
        raise ValueError("请提供期次素材清单中的原片文件名")
    ep_dir = get_episode_dir(episode_name)
    inventory = load_json(ep_dir / "01_analysis" / "media_inventory.json", default=None)
    clips = inventory.get("clips") if isinstance(inventory, dict) else None
    if not isinstance(clips, list):
        raise FileNotFoundError("尚未生成素材清单，请先运行素材体检")
    clip = next(
        (
            c
            for c in clips
            if isinstance(c, dict) and (c.get("filename") == fname or c.get("rel_path") == fname)
        ),
        None,
    )
    if clip is None:
        raise FileNotFoundError(f"素材清单中没有该片段：{fname}")

    state = get_episode_state(episode_name)
    raw_dir_text = str(state.get("raw_dir") or "").strip()
    if not raw_dir_text:
        raise PermissionError("期次未登记原片目录")
    raw_root = Path(raw_dir_text).resolve()
    candidate = Path(str(clip.get("abs_path") or (raw_root / str(clip.get("rel_path") or fname)))).resolve()
    try:
        candidate.relative_to(raw_root)
    except ValueError as exc:
        raise PermissionError(f"片段不在期次原片目录内：{fname}") from exc
    if candidate.suffix.lower() not in PREVIEW_EXTENSIONS:
        raise PermissionError(f"不支持预览的文件类型：{candidate.suffix}")
    if not candidate.is_file():
        raise FileNotFoundError(f"原片不存在（目录可能已移动）：{candidate}")
    return candidate


def ensure_preview_proxy(episode_name: str, filename: Any) -> Path:
    """生成（或复用）片段的 960 宽 H.264 预览代理，返回代理文件路径。"""
    source = resolve_raw_clip(episode_name, filename)
    ep_dir = get_episode_dir(episode_name)
    state = get_episode_state(episode_name)
    raw_root = Path(str(state.get("raw_dir") or "")).resolve() if state.get("raw_dir") else None
    raw_dirs = [Path(state["raw_dir"])] if state.get("raw_dir") else None
    out_dir = ep_dir / "02_work" / "preview_proxy"
    proxy_name = f"{source.stem}-{PROXY_WIDTH}.mp4"
    if raw_root is not None and source.parent.resolve() != raw_root:
        try:
            rel_key = source.resolve().relative_to(raw_root).as_posix()
        except ValueError:
            rel_key = str(source)
        tag = hashlib.sha1(rel_key.encode("utf-8")).hexdigest()[:8]
        proxy_name = f"{source.stem}-{tag}-{PROXY_WIDTH}.mp4"
    out_path = out_dir / proxy_name
    assert_not_raw_write(out_path, raw_dirs=raw_dirs)
    if out_path.is_file() and out_path.stat().st_mtime >= source.stat().st_mtime:
        return out_path
    out_dir.mkdir(parents=True, exist_ok=True)

    hw = (_get_cached_env().get("ffmpeg") or {}).get("hw_encoders") or []
    hw_enc = preferred_h264_hw_encoder(hw)
    video_args = (
        h264_hw_args(hw_enc, "3M", profile_high=False)
        if hw_enc
        else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "26"]
    )
    pix_fmt_args = [] if "-pix_fmt" in video_args else ["-pix_fmt", "yuv420p"]
    tmp_path = out_path.with_name(f"{out_path.stem}.{os.getpid()}.{uuid.uuid4().hex[:8]}.partial.mp4")
    assert_not_raw_write(tmp_path, raw_dirs=raw_dirs)
    cmd = [
        FFMPEG_BIN,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-vf",
        f"scale={PROXY_WIDTH}:-2",
        *pix_fmt_args,
        *video_args,
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        "-movflags",
        "+faststart",
        str(tmp_path),
    ]
    try:
        proc = _config.run_cancellable_subprocess(cmd, episode_name=episode_name, text=True, timeout=600)
        if proc.returncode != 0 or not tmp_path.is_file():
            raise RuntimeError(f"生成预览代理失败：{(proc.stderr or '').strip()[-300:]}")
        tmp_path.replace(out_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return out_path
