"""VeloTrace 网页直连 VeloCut 的桥接接口（一键互通）：列期次、列 / 下载高光片段、校验跨域来源。

VeloTrace 是另一个源（如 ``http://localhost:8080``）上的单页应用，浏览器直接请求 ``/api/bridge/*``：

- 跨域只放行主机名为本机的源，或与 ``VELOTRACE_URL`` 完全一致的源（仅在设置了该环境变量时）。
- 高光片段只能下载 ``03_export/highlights-vN/`` 清单里列出的 ``.mp4``，路径解析后必须仍在该目录内。
- 这里只做只读列举与校验；导入 VeloTrace 实况复用 ``velotrace_film.import_film``，路由在 ``studio_server``。
"""

from __future__ import annotations

import os
import re
import urllib.parse
from pathlib import Path
from typing import Any, Iterable, Optional

from pipeline import episode_store
from pipeline.config import load_json
from pipeline.velotrace_link import get_config

BRIDGE_VERSION = 1
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})
URL_PREFIX = "/api/bridge/highlights"

_EXPORT_NAME_RE = re.compile(r"^highlights-v(\d+)$")


def configured_velotrace_origin() -> Optional[str]:
    """``VELOTRACE_URL`` 显式设置时返回其源（scheme://host[:port]，小写）；未设置返回 None。"""
    if not (os.environ.get("VELOTRACE_URL") or "").strip():
        return None
    base = get_config().get("base_url")
    if not base:
        return None
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}".lower()


def is_allowed_bridge_origin(origin: Optional[str], local_hosts: Iterable[str] = LOCAL_HOSTS) -> bool:
    """跨域来源校验：http(s) 且主机名为本机，或与 ``VELOTRACE_URL`` 的源完全一致。"""
    raw = (origin or "").strip()
    if not raw or raw.lower() == "null":
        return False
    try:
        parsed = urllib.parse.urlparse(raw)
        host = (parsed.hostname or "").lower()
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not host:
        return False
    # 合法 Origin 只有 scheme://host[:port]，带路径、参数或账号的一律拒绝
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment or "@" in parsed.netloc:
        return False
    if host in set(local_hosts):
        return True
    configured = configured_velotrace_origin()
    return configured is not None and raw.rstrip("/").lower() == configured


def status() -> dict[str, Any]:
    return {"app": "velocut", "bridge_version": BRIDGE_VERSION}


def _iter_episode_names() -> list[str]:
    root = episode_store.EPISODES_DIR
    if not root.is_dir():
        return []
    return sorted(
        (p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")),
        reverse=True,
    )


def _safe_state(ep_name: str) -> Optional[dict[str, Any]]:
    try:
        return episode_store.get_episode_state(ep_name)
    except (OSError, ValueError):
        return None


def _linked_activity_id(state: dict[str, Any]) -> Optional[str]:
    link = state.get("velotrace") if isinstance(state.get("velotrace"), dict) else {}
    value = (link or {}).get("activity_id")
    return str(value) if value else None


def _iter_exports(ep_dir: Path) -> list[tuple[int, Path, dict[str, Any]]]:
    """本期全部有效高光导出：(版本号, 目录, 清单)，版本号从新到旧。"""
    export_dir = ep_dir / "03_export"
    if not export_dir.is_dir():
        return []
    items: list[tuple[int, Path, dict[str, Any]]] = []
    for hdir in export_dir.iterdir():
        m = _EXPORT_NAME_RE.match(hdir.name)
        if not m or not hdir.is_dir():
            continue
        manifest = load_json(hdir / "highlights.json", default=None)
        if isinstance(manifest, dict):
            items.append((int(m.group(1)), hdir, manifest))
    items.sort(key=lambda it: it[0], reverse=True)
    return items


def _is_plain_mp4_name(filename: str) -> bool:
    return (
        bool(filename)
        and filename == Path(filename).name
        and filename not in (".", "..")
        and not filename.startswith(".")
        and "/" not in filename
        and "\\" not in filename
        and "\x00" not in filename
        and filename.lower().endswith(".mp4")
    )


def _manifest_filenames(manifest: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for clip in manifest.get("clips") or []:
        if isinstance(clip, dict):
            name = str(clip.get("filename") or "")
            if _is_plain_mp4_name(name):
                names.append(name)
    return names


def list_episodes() -> dict[str, Any]:
    """期次摘要，供 VeloTrace 选择“送到哪一期”。"""
    episodes: list[dict[str, Any]] = []
    for name in _iter_episode_names():
        state = _safe_state(name)
        if state is None:
            continue
        film = state.get("velotrace_film") if isinstance(state.get("velotrace_film"), dict) else None
        has_film = bool(film and film.get("file") and Path(str(film["file"])).is_file())
        try:
            export_count = len(_iter_exports(episode_store.get_episode_dir(name)))
        except (OSError, ValueError):
            export_count = 0
        episodes.append(
            {
                "name": name,
                "title": str(state.get("title") or "").strip() or name,
                "intro_source": str(state.get("intro_source") or "route"),
                "has_film": has_film,
                "velotrace_activity_id": _linked_activity_id(state),
                "highlight_export_count": export_count,
            }
        )
    return {"episodes": episodes}


def _file_url(ep_name: str, export_name: str, filename: str) -> str:
    q = urllib.parse.quote
    return f"{URL_PREFIX}/{q(ep_name, safe='')}/{q(export_name, safe='')}/{q(filename, safe='')}"


def list_highlight_exports(activity_id: Optional[str] = None) -> dict[str, Any]:
    """全部期次的高光导出，按导出时间从新到旧；给了活动 ID 时只留清单或期次关联到该活动的导出。"""
    wanted = (activity_id or "").strip() or None
    exports: list[dict[str, Any]] = []
    for ep_name in _iter_episode_names():
        state = _safe_state(ep_name)
        if state is None:
            continue
        ep_dir = episode_store.get_episode_dir(ep_name)
        linked = _linked_activity_id(state)
        for version, hdir, manifest in _iter_exports(ep_dir):
            manifest_activity = manifest.get("velotrace_activity_id")
            if wanted and str(manifest_activity or "") != wanted and linked != wanted:
                continue
            clip_by_name = {
                str(c.get("filename")): c for c in (manifest.get("clips") or []) if isinstance(c, dict)
            }
            files: list[dict[str, Any]] = []
            for filename in _manifest_filenames(manifest):
                if not (hdir / filename).is_file():
                    continue
                clip = clip_by_name.get(filename) or {}
                files.append(
                    {
                        "filename": filename,
                        "url": _file_url(ep_name, hdir.name, filename),
                        "size_mb": clip.get("size_mb"),
                        "duration_sec": clip.get("duration_sec"),
                        "recorded_at": clip.get("recorded_at"),
                    }
                )
            exports.append(
                {
                    "episode": ep_name,
                    "name": hdir.name,
                    "exported_at": manifest.get("exported_at"),
                    "count": len(files),
                    "resolution": manifest.get("resolution"),
                    "offset_sec": manifest.get("offset_sec"),
                    "offset_verified": bool(manifest.get("offset_verified")),
                    "velotrace_activity_id": manifest_activity or None,
                    "manifest": manifest,
                    "files": files,
                    "_version": version,
                }
            )
    # 导出时间为 ISO 字符串，同一时间再按版本号
    exports.sort(key=lambda e: (str(e.get("exported_at") or ""), e["_version"]), reverse=True)
    for e in exports:
        e.pop("_version", None)
    return {"exports": exports}


def resolve_highlight_file(ep_name: str, export_name: str, filename: str) -> Path:
    """校验并解析待下载的高光片段路径；任何不合规一律按“不存在”处理（FileNotFoundError）。"""
    not_found = FileNotFoundError(f"高光片段不存在：{ep_name}/{export_name}/{filename}")
    if not _EXPORT_NAME_RE.match(export_name or "") or not _is_plain_mp4_name(filename or ""):
        raise not_found
    try:
        ep_dir = episode_store.get_episode_dir(ep_name)
    except ValueError:
        raise not_found from None
    export_dir = (ep_dir / "03_export" / export_name).resolve()
    if not export_dir.is_dir():
        raise not_found
    try:
        export_dir.relative_to(ep_dir.resolve())
    except ValueError:
        raise not_found from None
    manifest = load_json(export_dir / "highlights.json", default=None)
    if not isinstance(manifest, dict) or filename not in _manifest_filenames(manifest):
        raise not_found
    target = (export_dir / filename).resolve()
    if target.parent != export_dir or not target.is_file():
        raise not_found
    return target
