"""VeloCut 桌面版启动器：启动本机服务并登记实例。

默认（源码运行）：打开浏览器并运行到 SIGINT / SIGTERM。``--shell``（由 Electron 外壳启动）：不打开浏览器，服务可访问后
向 stdout 写一行 JSON ``{"event": "ready", "url": ..., "data_dir": ...}``，stdin 到达 EOF（或收到 SIGINT / SIGTERM）时退出。
已有实例在运行时不再启动：默认模式在浏览器打开它，``--shell`` 输出它的 ready 行，均以 0 退出。
服务线程意外退出时返回 1，以免外壳把崩溃当作交给已运行实例。

源码运行：``python3 desktop/launcher.py [--shell]``（数据默认放到用户数据目录，见下）。
安装包由自带的 Python 运行本文件（``python -I -B desktop/launcher.py --shell``）。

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


LOG_MAX_BYTES = 5 * 1024 * 1024  # 5 MB
LOG_BACKUP_COUNT = 3


class _RotatingLogStream:
    """线程安全的按体积轮转日志流，避免桌面版长期运行导致 velocut.log 无限增长。"""

    encoding = "utf-8"

    def __init__(self, path: Path, max_bytes: int = LOG_MAX_BYTES, backup_count: int = LOG_BACKUP_COUNT) -> None:
        self._path = path
        self._max_bytes = max_bytes
        self._backup_count = backup_count
        self._lock = threading.Lock()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._rotate_if_needed(force_check=True)
        self._fh = self._path.open("a", encoding="utf-8", buffering=1)

    def _rotate_files(self) -> None:
        for i in range(self._backup_count, 0, -1):
            src = self._path.with_name(f"{self._path.name}.{i}")
            dst = self._path.with_name(f"{self._path.name}.{i + 1}")
            if i == self._backup_count:
                src.unlink(missing_ok=True)
            elif src.exists():
                os.replace(src, dst)
        if self._path.exists():
            os.replace(self._path, self._path.with_name(f"{self._path.name}.1"))

    def _rotate_if_needed(self, *, force_check: bool = False) -> None:
        try:
            size = self._path.stat().st_size if self._path.exists() else 0
        except OSError:
            return
        if size < self._max_bytes:
            return
        if not force_check and hasattr(self, "_fh") and self._fh:
            try:
                self._fh.flush()
                self._fh.close()
            except OSError:
                pass
        try:
            self._rotate_files()
        except OSError:
            pass
        finally:
            if not force_check and (not hasattr(self, "_fh") or self._fh is None or self._fh.closed):
                self._fh = self._path.open("a", encoding="utf-8", buffering=1)

    def write(self, data: str) -> int:
        if not data:
            return 0
        with self._lock:
            self._rotate_if_needed()
            written = self._fh.write(data)
            return written

    def writelines(self, lines: Any) -> None:
        for line in lines:
            self.write(line)

    def flush(self) -> None:
        with self._lock:
            try:
                self._fh.flush()
            except OSError:
                pass

    def close(self) -> None:
        with self._lock:
            try:
                self._fh.flush()
                self._fh.close()
            except OSError:
                pass

    def isatty(self) -> bool:
        return False


def redirect_output(log_dir: Path) -> None:
    """窗口化打包程序没有控制台（stdout/stderr 为 None），HTTP 访问日志会因此报错，统一写到轮转日志文件。"""
    if sys.stdout is not None and sys.stderr is not None and sys.stdout.isatty():
        return
    log_dir.mkdir(parents=True, exist_ok=True)
    # 替换 stdout / stderr，随进程存活并按体积自动轮转
    stream: Any = _RotatingLogStream(log_dir / "velocut.log")
    sys.stdout = stream
    sys.stderr = stream


def install_signal_handlers(stop: threading.Event) -> None:
    """SIGTERM / SIGINT（系统关机、kill、Ctrl+C）时走正常退出流程，删除登记文件。"""

    def _handler(_signum: int, _frame: Any) -> None:
        stop.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _handler)
        except (ValueError, OSError):
            pass


def stop_on_stdin_eof(stdin: Any, stop: threading.Event) -> None:
    """父进程关闭 stdin 时置位 ``stop``（Electron 外壳退出时会关闭，Windows 同样适用）。"""

    def _watch() -> None:
        try:
            while stdin.read(65536):
                pass
        finally:
            stop.set()

    threading.Thread(target=_watch, name="velocut-stdin", daemon=True).start()


def announce_ready(stdout: Any, url: str, data_dir: Path) -> None:
    """告诉 Electron 外壳界面地址：这是写到原始 stdout 的唯一一行。"""
    stdout.write(json.dumps({"event": "ready", "url": url, "data_dir": str(data_dir)}) + "\n")
    stdout.flush()


def main(argv: Optional[list[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    shell = "--shell" in args
    # 在 redirect_output 之前保存：外壳从 stdout 读 ready 行，并通过关闭 stdin 让本进程退出
    shell_stdin, shell_stdout = sys.stdin, sys.stdout

    existing = desktop_registry.read_instance("velocut")
    if existing:
        if shell:
            announce_ready(shell_stdout, existing["url"], resolve_data_dir())
        else:
            webbrowser.open(existing["url"])
        return 0

    stop = threading.Event()
    if shell:  # 一开始就监听，外壳在启动期间退出时，服务起来后也会立即停止
        stop_on_stdin_eof(shell_stdin, stop)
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
    install_signal_handlers(stop)
    try:
        if shell:
            announce_ready(shell_stdout, url, data_dir)
        else:
            webbrowser.open(url)
        while not stop.wait(0.5) and worker.is_alive():
            pass
    finally:
        desktop_registry.remove_instance("velocut")
        studio_server.ORCHESTRATOR.bus.close()
        server.shutdown()
        server.server_close()
    # 服务线程自行退出时返回非 0，以免外壳误当作交给已运行的实例
    return 0 if stop.is_set() else 1


if __name__ == "__main__":
    raise SystemExit(main())
