"""桌面版实例登记：VeloCut 与 VeloTrace 在本机互相发现对方的地址。

两个程序是独立仓库、只经 HTTP 通信。桌面版启动后各自在共享登记目录写一个 JSON 文件，
另一方读取并做健康检查后使用。格式（``velo.instance`` 第 1 版）在两个仓库中各有一份说明，改动须同步：

    {"format": "velo.instance", "format_version": 1, "app": "velotrace",
     "version": "0.21.0", "url": "http://127.0.0.1:8080",
     "health_url": "http://127.0.0.1:8080/api/v1/desktop/status",
     "pid": 12345, "started_at": "2026-12-03T10:00:00+08:00"}

登记目录：macOS ``~/Library/Application Support/Velo/instances``；Windows ``%LOCALAPPDATA%\\Velo\\instances``；
其它系统 ``$XDG_DATA_HOME/Velo/instances``。可用 ``VELO_REGISTRY_DIR`` 覆盖（测试用）。
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Optional

FORMAT = "velo.instance"
FORMAT_VERSION = 1
HEALTH_TIMEOUT_SEC = 1.5


def platform_data_root() -> Path:
    """当前用户的应用数据根目录（不含应用名）。Windows 用 LOCALAPPDATA：视频数据大，不应随漫游配置同步。"""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))


def registry_dir() -> Path:
    override = (os.environ.get("VELO_REGISTRY_DIR") or "").strip()
    if override:
        return Path(override).expanduser()
    return platform_data_root() / "Velo" / "instances"


def _instance_path(app: str) -> Path:
    if app not in ("velocut", "velotrace"):
        raise ValueError(f"未知应用：{app}")
    return registry_dir() / f"{app}.json"


def write_instance(app: str, *, url: str, health_url: str, version: str, started_at: str) -> Path:
    """原子写入本程序的登记文件。"""
    target = _instance_path(app)
    target.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "app": app,
        "version": version,
        "url": url.rstrip("/"),
        "health_url": health_url,
        "pid": os.getpid(),
        "started_at": started_at,
    }
    tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)
    return target


def remove_instance(app: str) -> None:
    """退出时删除登记文件；只删本进程写的那份，避免误删后启动的新实例。"""
    target = _instance_path(app)
    try:
        record = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if record.get("pid") == os.getpid():
        try:
            target.unlink()
        except OSError:
            pass


def _healthy(record: dict[str, Any], app: str) -> bool:
    health_url = str(record.get("health_url") or "")
    if not health_url.startswith(("http://127.0.0.1:", "http://localhost:")):
        return False
    try:
        with urllib.request.urlopen(health_url, timeout=HEALTH_TIMEOUT_SEC) as resp:  # noqa: S310 - 仅本机地址
            body = json.loads(resp.read(65536).decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        return False
    return isinstance(body, dict) and body.get("app") == app


def read_instance(app: str, *, check_health: bool = True) -> Optional[dict[str, Any]]:
    """读取另一方的登记；格式不符、地址不是本机或健康检查失败时返回 None。"""
    path = _instance_path(app)
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or record.get("format") != FORMAT or record.get("app") != app:
        return None
    if record.get("format_version") != FORMAT_VERSION:
        return None
    url = str(record.get("url") or "")
    if not url.startswith(("http://127.0.0.1:", "http://localhost:")):
        return None
    if check_health and not _healthy(record, app):
        return None
    return record
