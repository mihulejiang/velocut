"""VeloCut 桌面版启动器：启动本机服务、登记实例、打开浏览器，并在系统托盘提供打开 / 退出。

源码运行：``python desktop/launcher.py``（数据默认放到用户数据目录，见下）。
打包后由 PyInstaller 生成的可执行文件直接运行本模块。

数据目录优先级：环境变量 ``VELOCUT_DATA_DIR`` → ``<应用数据>/VeloCut/launcher.json`` 中的 ``data_dir``
→ ``<应用数据>/VeloCut``（macOS ``~/Library/Application Support``，Windows ``%LOCALAPPDATA%``）。
"""

from __future__ import annotations

import json
import os
import signal
import socket
import sys
import threading
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from pipeline import __version__, desktop_registry  # 只依赖标准库，不会提前确定数据目录

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
PORT_SEARCH = 20


def app_settings_dir() -> Path:
    return desktop_registry.platform_data_root() / "VeloCut"


def load_launcher_settings() -> dict[str, Any]:
    try:
        data = json.loads((app_settings_dir() / "launcher.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def resolve_data_dir() -> Path:
    env = (os.environ.get("VELOCUT_DATA_DIR") or "").strip()
    if env:
        return Path(env).expanduser().resolve()
    configured = str(load_launcher_settings().get("data_dir") or "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return app_settings_dir().resolve()


def pick_port(preferred: int) -> int:
    """从首选端口起找一个本机可绑定的端口。"""
    for port in range(preferred, preferred + PORT_SEARCH):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((HOST, port))
            except OSError:
                continue
            return port
    raise RuntimeError(f"端口 {preferred}–{preferred + PORT_SEARCH - 1} 都被占用，无法启动 VeloCut")


def redirect_output(log_dir: Path) -> None:
    """窗口化打包程序没有控制台（stdout/stderr 为 None），HTTP 访问日志会因此报错，统一写到日志文件。"""
    if sys.stdout is not None and sys.stderr is not None and sys.stdout.isatty():
        return
    log_dir.mkdir(parents=True, exist_ok=True)
    # 替换 stdout / stderr，随进程存活，不关闭
    stream = (log_dir / "velocut.log").open("a", encoding="utf-8", buffering=1)
    sys.stdout = stream
    sys.stderr = stream


def open_folder(path: Path) -> None:
    import subprocess

    if sys.platform == "darwin":
        subprocess.run(["open", str(path)], check=False)
    elif os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        subprocess.run(["xdg-open", str(path)], check=False)


def _tray_icon_image() -> Any:
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(255, 106, 0, 255))
    draw.polygon([(24, 18), (24, 46), (46, 32)], fill=(255, 255, 255, 255))
    return img


_TRAY: dict[str, Any] = {"icon": None}


def install_signal_handlers(stop: threading.Event) -> None:
    """SIGTERM / SIGINT（系统关机、kill、Ctrl+C）时走正常退出流程，删除登记文件。"""

    def _handler(_signum: int, _frame: Any) -> None:
        stop.set()
        icon = _TRAY.get("icon")
        if icon is not None:
            icon.stop()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _handler)
        except (ValueError, OSError):
            pass


def run_tray(url: str, data_dir: Path, stop: threading.Event) -> bool:
    """显示托盘图标并阻塞到用户选择退出；pystray 不可用时返回 False（调用方改为无托盘运行）。"""
    try:
        import pystray
    except ImportError:  # 当前系统没有可用的托盘后端，不带托盘运行
        return False

    def _quit(icon: Any, _item: Any) -> None:
        stop.set()
        icon.stop()

    icon = pystray.Icon(
        "VeloCut",
        _tray_icon_image(),
        "VeloCut",
        menu=pystray.Menu(
            pystray.MenuItem("打开 VeloCut", lambda *_: webbrowser.open(url), default=True),
            pystray.MenuItem("打开数据目录", lambda *_: open_folder(data_dir)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", _quit),
        ),
    )
    _TRAY["icon"] = icon
    icon.run()
    return True


def main(argv: Optional[list[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    no_browser = "--no-browser" in args
    no_tray = "--no-tray" in args

    existing = desktop_registry.read_instance("velocut")
    if existing:
        if not no_browser:
            webbrowser.open(existing["url"])
        return 0

    data_dir = resolve_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    os.environ["VELOCUT_DATA_DIR"] = str(data_dir)
    redirect_output(data_dir / "logs")

    import studio_server  # 必须在设置 VELOCUT_DATA_DIR 之后导入

    studio_server.prepare_workspace()
    port = pick_port(int(os.environ.get("STUDIO_PORT") or DEFAULT_PORT))
    server = studio_server.create_server(HOST, port)
    url = f"http://{HOST}:{port}"
    print(f"VeloCut {__version__} listening on {url} (data: {data_dir})", flush=True)

    worker = threading.Thread(target=server.serve_forever, name="velocut-http", daemon=True)
    worker.start()
    desktop_registry.write_instance(
        "velocut",
        url=url,
        health_url=f"{url}/api/bridge/status",
        version=__version__,
        started_at=datetime.now().astimezone().isoformat(timespec="seconds"),
    )
    stop = threading.Event()
    install_signal_handlers(stop)
    try:
        if not no_browser:
            webbrowser.open(url)
        if no_tray or not run_tray(url, data_dir, stop):
            while not stop.wait(0.5):
                pass
    finally:
        desktop_registry.remove_instance("velocut")
        server.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
