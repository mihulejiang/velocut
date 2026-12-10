"""全局路径常量、环境检测、预设读写与红线安全护栏。"""

from __future__ import annotations

import copy
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

# 程序资源目录：源码运行时为仓库根目录；桌面版打包后为只读的程序目录。
RESOURCE_ROOT: Path = Path(__file__).resolve().parent.parent


def _resolve_workspace_root() -> Path:
    """用户数据目录：``VELOCUT_DATA_DIR`` 指定时使用该目录（桌面版由启动器设置），否则与程序目录相同。"""
    raw = (os.environ.get("VELOCUT_DATA_DIR") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return RESOURCE_ROOT


# 用户数据目录（期次、可编辑预设、曲库）。所有 rel_path 与 /media/workspace/ 都相对于它。
WORKSPACE_ROOT: Path = _resolve_workspace_root()
EPISODES_DIR: Path = WORKSPACE_ROOT / "episodes"
ASSETS_DIR: Path = WORKSPACE_ROOT / "assets"
BGM_DIR: Path = ASSETS_DIR / "bgm"
PRESETS_DIR: Path = WORKSPACE_ROOT / "presets"
VENV_DIR: Path = RESOURCE_ROOT / ".venv"

# 数据目录与程序目录分离时，从程序资源补齐（只复制缺失文件，不覆盖用户改过的）的子目录
_SEEDED_SUBDIRS: tuple[str, ...] = ("presets", "assets/bgm")


def ensure_workspace() -> list[str]:
    """创建用户数据目录结构，并从程序资源复制缺失的预设与曲库文件。返回本次复制的相对路径。

    源码运行（数据目录即程序目录）时不做任何事。已存在的同名文件一律保留，
    因此用户修改过的预设、上传过曲目后的 catalog.json 不会被覆盖。
    """
    if WORKSPACE_ROOT == RESOURCE_ROOT:
        return []
    copied: list[str] = []
    for sub in _SEEDED_SUBDIRS:
        src_dir = RESOURCE_ROOT / sub
        dst_dir = WORKSPACE_ROOT / sub
        dst_dir.mkdir(parents=True, exist_ok=True)
        if not src_dir.is_dir():
            continue
        for src in sorted(src_dir.iterdir()):
            if not src.is_file() or src.name.startswith("."):
                continue
            dst = dst_dir / src.name
            if dst.exists():
                continue
            tmp = dst_dir / f".seed-{uuid.uuid4().hex[:8]}{src.suffix}"
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
            copied.append(f"{sub}/{src.name}")
    EPISODES_DIR.mkdir(parents=True, exist_ok=True)
    return copied


def load_env_file(path: Path | str) -> list[str]:
    """读取 ``KEY=VALUE`` 形式的 .env 文件写入环境变量；已存在的环境变量优先，不被覆盖。"""
    p = Path(path)
    if not p.is_file():
        return []
    loaded: list[str] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or key in os.environ:
            continue
        os.environ[key] = value
        loaded.append(key)
    return loaded

COLOR_PRESETS_PATH: Path = PRESETS_DIR / "color_grades.json"
AUDIO_PROFILES_PATH: Path = PRESETS_DIR / "audio_profiles.json"
HUD_CONFIG_PATH: Path = PRESETS_DIR / "hud_safa_minimal.json"
HUD_XML_PATH: Path = PRESETS_DIR / "hud_safa_minimal.xml"
VIDEO_MODES_PATH: Path = PRESETS_DIR / "video_modes.json"


def _resolve_binary(name: str, preferred_paths: list[str]) -> str:
    for candidate in preferred_paths:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    found = shutil.which(name)
    return found or name


_EXE_SUFFIX = ".exe" if os.name == "nt" else ""


def _binary_candidates(name: str) -> list[str]:
    """查找顺序：环境变量指定 → 随程序附带的 bin/ → Homebrew 等常见位置（其后再查 PATH）。"""
    candidates: list[str] = []
    override = (os.environ.get(f"VELOCUT_{name.upper()}") or "").strip()
    if override:
        candidates.append(override)
    candidates.append(str(RESOURCE_ROOT / "bin" / f"{name}{_EXE_SUFFIX}"))
    if os.name != "nt":
        candidates += [f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}", f"/usr/bin/{name}"]
    return candidates


FFMPEG_BIN: str = _resolve_binary("ffmpeg", _binary_candidates("ffmpeg"))
FFPROBE_BIN: str = _resolve_binary("ffprobe", _binary_candidates("ffprobe"))

# 非 macOS 系统字体回退（macOS 字体路径仍由各模块与 hud 预设给出）。顺序即优先级。
_WINDOWS_FONT_FILES: dict[str, tuple[str, ...]] = {
    "primary": ("bahnschrift.ttf", "segoeuib.ttf", "arialbd.ttf"),
    "label": ("segoeui.ttf", "arial.ttf"),
    "mono": ("consola.ttf", "cour.ttf"),
    "cjk": ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc"),
}


def system_font_candidates(role: str) -> list[str]:
    """返回当前系统可作回退的字体文件路径（随程序附带的 fonts/ 优先）。role：primary / label / mono / cjk。"""
    files = _WINDOWS_FONT_FILES.get(role, _WINDOWS_FONT_FILES["label"])
    cands = [str(RESOURCE_ROOT / "fonts" / name) for name in files]
    if os.name == "nt":
        win_fonts = os.path.join(os.environ.get("WINDIR") or r"C:\Windows", "Fonts")
        cands += [os.path.join(win_fonts, name) for name in files]
    return cands


HARD_POLICY_SUMMARY: dict[str, Any] = {
    "raw_media_read_only": True,
    "skip_lrv_and_hidden": True,
    "digital_nd_allowed": False,
    "allow_step_speed_ramp": False,
    "default_speed": 1.0,
    "versioning_mode": "incremental_non_destructive",
    "hud_sync_min_events": 2,
    "hud_composite_order": "grade_then_hud",
}


def now_iso() -> str:
    """返回带本地时区的 ISO8601 时间戳。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def emit_progress(progress_cb: Any, percent: int | float, message: str) -> None:
    """安全调用进度回调（兼容 (int_percent, message) 签名）。"""
    if progress_cb is None:
        return
    pct = int(round(percent * 100)) if isinstance(percent, float) and 0.0 < percent <= 1.0 else int(round(percent))
    pct = max(0, min(100, pct))
    try:
        progress_cb(pct, str(message))
    except TypeError:
        try:
            progress_cb(str(message), pct / 100.0)
        except Exception:
            pass


def safe_rel_path(path: Path | str) -> str:
    """返回相对于 WORKSPACE_ROOT 的 POSIX 路径；工作区外返回绝对 POSIX 路径。"""
    p = Path(path).resolve()
    root = WORKSPACE_ROOT.resolve()
    try:
        return p.relative_to(root).as_posix()
    except ValueError:
        return p.as_posix()


def assert_not_raw_write(target: Path | str, raw_dirs: list[Path] | None = None) -> None:
    """红线硬护栏：严禁向 00_raw/ 或任意已知 raw_dir 写入、修改或删除文件。"""
    resolved_target = Path(target).resolve()
    if "00_raw" in resolved_target.parts:
        raise PermissionError(
            f"红线拦截：禁止对原始素材隔离区 00_raw 执行写操作：{resolved_target}"
        )
    if raw_dirs:
        for raw_dir in raw_dirs:
            if not raw_dir:
                continue
            resolved_raw = Path(raw_dir).resolve()
            if resolved_target == resolved_raw or resolved_raw in resolved_target.parents:
                raise PermissionError(
                    f"红线拦截：禁止对原始素材目录执行写操作：{resolved_target}（受保护目录：{resolved_raw}）"
                )


def load_json(path: Path | str, default: Any = None) -> Any:
    """安全读取 JSON 文件；不存在或解析失败返回 default 副本。"""
    p = Path(path)
    if not p.is_file():
        return copy.deepcopy(default)
    try:
        with p.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return copy.deepcopy(default)


def save_json(
    path: Path | str,
    data: Any,
    raw_dirs: list[Path] | None = None,
) -> Path:
    """原子保存 JSON 文件，并在写入前执行原始素材目录保护校验。"""
    p = Path(path)
    assert_not_raw_write(p, raw_dirs=raw_dirs)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = p.with_name(
        f".{p.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:6]}.tmp"
    )
    try:
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_path, p)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return p


_ACTIVE_PROCS_LOCK = threading.Lock()
_ACTIVE_PROCS: dict[str, set[subprocess.Popen]] = {}
_CANCEL_EVENTS: dict[str, threading.Event] = {}


def reset_cancel_flag(episode_name: str) -> threading.Event:
    """为指定期次重置协作取消标志并返回新的 Event。"""
    with _ACTIVE_PROCS_LOCK:
        ev = threading.Event()
        _CANCEL_EVENTS[episode_name] = ev
        return ev


def is_cancelled(episode_name: str | None) -> bool:
    """检查指定期次是否已请求取消。"""
    if not episode_name:
        return False
    with _ACTIVE_PROCS_LOCK:
        ev = _CANCEL_EVENTS.get(episode_name)
    return bool(ev is not None and ev.is_set())


def register_subprocess(episode_name: str | None, proc: subprocess.Popen) -> None:
    """登记运行中的子进程；若期次已触发取消则立即终止。"""
    if not episode_name or proc is None:
        return
    should_terminate = False
    with _ACTIVE_PROCS_LOCK:
        ev = _CANCEL_EVENTS.get(episode_name)
        if ev is not None and ev.is_set():
            should_terminate = True
        else:
            _ACTIVE_PROCS.setdefault(episode_name, set()).add(proc)
    if should_terminate and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except (OSError, subprocess.SubprocessError):
                pass
        except OSError:
            pass


def unregister_subprocess(episode_name: str | None, proc: subprocess.Popen) -> None:
    """将已结束的子进程从期次活动进程表移除。"""
    if not episode_name or proc is None:
        return
    with _ACTIVE_PROCS_LOCK:
        procs = _ACTIVE_PROCS.get(episode_name)
        if procs is not None:
            procs.discard(proc)
            if not procs:
                _ACTIVE_PROCS.pop(episode_name, None)


def request_cancel(episode_name: str) -> int:
    """设置期次取消事件并终止/强杀该期次所有已登记子进程，返回被终止的进程数。"""
    with _ACTIVE_PROCS_LOCK:
        ev = _CANCEL_EVENTS.get(episode_name)
        if ev is None:
            ev = threading.Event()
            _CANCEL_EVENTS[episode_name] = ev
        ev.set()
        procs = list(_ACTIVE_PROCS.pop(episode_name, set()))
    alive: list[subprocess.Popen] = []
    for proc in procs:
        if proc.poll() is None:
            try:
                proc.terminate()
                alive.append(proc)
            except OSError:
                pass
    for proc in alive:
        try:
            proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except (OSError, subprocess.SubprocessError):
                pass
        except OSError:
            pass
    return len(alive)


def start_pipe_drainer(
    pipe: Any,
    *,
    max_bytes: int = 256 * 1024,
) -> tuple[threading.Thread, list[bytes]]:
    """后台守护线程持续读取子进程管道（如 stderr），彻底避免向 stdin 写帧时因 64KB 管道写满导致死锁。"""
    chunks: list[bytes] = []

    def _drain() -> None:
        if pipe is None:
            return
        total = 0
        try:
            while True:
                data = pipe.read(8192)
                if not data:
                    break
                if total < max_bytes:
                    keep = data[: max_bytes - total]
                    chunks.append(keep)
                    total += len(keep)
        except OSError:
            pass
        finally:
            try:
                pipe.close()
            except OSError:
                pass

    thread = threading.Thread(target=_drain, name="velocut-pipe-drain", daemon=True)
    thread.start()
    return thread, chunks


def run_cancellable_subprocess(
    cmd: list[str],
    *,
    episode_name: str | None = None,
    text: bool = False,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[Any]:
    """可协作中止的子进程执行封装：登记至活动子进程表，取消时立即终止并在 finally 注销。"""
    if episode_name and is_cancelled(episode_name):
        raise RuntimeError("任务已被用户中止")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=text)
    if episode_name:
        register_subprocess(episode_name, proc)
    try:
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.communicate(timeout=2.0)
            except (OSError, subprocess.SubprocessError):
                pass
            raise
    finally:
        if episode_name:
            unregister_subprocess(episode_name, proc)
    if episode_name and is_cancelled(episode_name):
        raise RuntimeError("任务已被用户中止")
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def load_color_presets() -> dict[str, Any]:
    data = load_json(COLOR_PRESETS_PATH, default={})
    if not isinstance(data, dict):
        data = {}
    policy = data.setdefault("policy", {})
    policy["digital_nd_allowed"] = False
    policy["allow_step_speed_ramp"] = False
    policy["default_speed"] = 1.0
    data.setdefault("default_preset", "safa_hdr_daylight")
    data.setdefault("presets", {})
    return data


def save_color_presets(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("color presets 必须为 JSON 对象")
    sanitized = copy.deepcopy(data)
    policy = sanitized.setdefault("policy", {})
    # 强制维持红线，防止外部请求开启后期假 ND 或阶跃加速
    policy["digital_nd_allowed"] = False
    policy["allow_step_speed_ramp"] = False
    policy["default_speed"] = 1.0
    save_json(COLOR_PRESETS_PATH, sanitized)
    return sanitized


def load_audio_profiles() -> dict[str, Any]:
    data = load_json(AUDIO_PROFILES_PATH, default={})
    if not isinstance(data, dict):
        data = {}
    data.setdefault(
        "master",
        {
            "target_lufs": -14.0,
            "target_tp": -1.0,
            "target_lra": 7.0,
            "sample_rate": 48000,
            "channels": 2,
            "bgm_base_db": -2.5,
            "bgm_fade_in_sec": 0.5,
            "bgm_fade_out_sec": 3.5,
        },
    )
    data.setdefault("groups", {})
    return data


def save_audio_profiles(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("audio profiles 必须为 JSON 对象")
    sanitized = copy.deepcopy(data)
    save_json(AUDIO_PROFILES_PATH, sanitized)
    return sanitized


def load_hud_config() -> dict[str, Any]:
    data = load_json(HUD_CONFIG_PATH, default={})
    if not isinstance(data, dict):
        data = {}
    sync_policy = data.setdefault("sync_policy", {})
    sync_policy["require_min_events"] = max(2, int(sync_policy.get("require_min_events", 2)))
    return data


def save_hud_config(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("HUD config 必须为 JSON 对象")
    sanitized = copy.deepcopy(data)
    sync_policy = sanitized.setdefault("sync_policy", {})
    sync_policy["require_min_events"] = max(2, int(sync_policy.get("require_min_events", 2)))
    save_json(HUD_CONFIG_PATH, sanitized)
    return sanitized


def load_video_modes() -> dict[str, Any]:
    """加载全部骑行视频剪辑模式预设（safa_cinema / kom_descent / voiceover_guide / vertical_sprint / group_multicam / touring_story）。"""
    data = load_json(VIDEO_MODES_PATH, default={})
    if not isinstance(data, dict):
        data = {}
    modes = data.get("modes")
    if not isinstance(modes, list) or not modes:
        modes = [
            {
                "id": "safa_cinema",
                "name": "SAFA 电影高光",
                "short_name": "SAFA 高光",
                "badge": "16:9 · 经典",
                "accent": "orange",
                "aspect": "16:9",
                "default_duration_sec": 90,
                "shot_duration_range": [3.2, 11.2],
                "default_use_hud": False,
                "hud_style": "safa_minimal",
                "default_color_preset": "safa_hdr_daylight",
                "bgm_strategy": "balanced",
                "bgm_base_db": -2.5,
                "lock_climax_to_drop": True,
                "enable_route_intro": False,
                "enable_summary_outro": False,
                "enable_voiceover_vad": False,
                "enable_multicam": False,
                "description": "偏 SAFA Brian 电影速度感：四幕叙事、全 1.0x 原速、≥85% 强拍硬切 + 高潮撞 Drop、通透 HDR 调色与极简底部 HUD。",
            }
        ]
    return {
        "schema_version": int(data.get("schema_version", 1)),
        "default_mode": str(data.get("default_mode") or modes[0]["id"]),
        "modes": modes,
    }


def get_video_mode(mode_id: str | None) -> dict[str, Any]:
    """按 ID 获取骑行视频模式定义，未命中时安全回退至默认模式。"""
    bundle = load_video_modes()
    modes = bundle["modes"]
    target = str(mode_id or bundle["default_mode"]).strip()
    for m in modes:
        if m.get("id") == target:
            return copy.deepcopy(m)
    return copy.deepcopy(modes[0])


def next_version_path(export_dir: Path, prefix: str, ext: str = ".mp4") -> Path:
    """严格递增版本号路径（prefix-v1.ext, prefix-v2.ext...），永不覆盖已有文件。"""
    export_path = Path(export_dir)
    assert_not_raw_write(export_path)
    if ext and not ext.startswith("."):
        ext = f".{ext}"
    pattern = re.compile(rf"^{re.escape(prefix)}-v(\d+){re.escape(ext)}$")
    max_ver = 0
    if export_path.is_dir():
        for entry in export_path.iterdir():
            m = pattern.match(entry.name)
            if m:
                max_ver = max(max_ver, int(m.group(1)))
    ver = max_ver + 1
    candidate = export_path / f"{prefix}-v{ver}{ext}"
    while candidate.exists():
        ver += 1
        candidate = export_path / f"{prefix}-v{ver}{ext}"
    return candidate


def _run_cmd_first_line(cmd: list[str], timeout: float = 5.0) -> str | None:
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            check=False,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        if not out:
            return None
        return out.splitlines()[0].strip()
    except (OSError, subprocess.SubprocessError):
        return None


# H.264 硬件编码器优先级：macOS VideoToolbox；Windows 依次 NVIDIA / Intel / AMD。都不可用时回退 libx264。
HW_H264_ENCODERS: tuple[str, ...] = ("h264_videotoolbox", "h264_nvenc", "h264_qsv", "h264_amf")
_HW_TRIAL_CACHE: dict[str, bool] = {}
_HW_TRIAL_LOCK = threading.Lock()


def _hw_encoder_works(name: str) -> bool:
    """非 VideoToolbox 编码器即使被 ffmpeg 列出，也可能因没有对应显卡/驱动而不可用，需试编码确认（结果缓存）。"""
    if name.endswith("_videotoolbox"):
        return True
    with _HW_TRIAL_LOCK:
        if name in _HW_TRIAL_CACHE:
            return _HW_TRIAL_CACHE[name]
        try:
            proc = subprocess.run(
                [
                    FFMPEG_BIN, "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", "color=c=black:s=320x240:r=30:d=0.2",
                    "-frames:v", "5", "-c:v", name, "-pix_fmt", "yuv420p", "-f", "null", "-",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20.0,
                check=False,
            )
            ok = proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        _HW_TRIAL_CACHE[name] = ok
        return ok


def _detect_hw_encoders() -> list[str]:
    try:
        proc = subprocess.run(
            [FFMPEG_BIN, "-hide_banner", "-encoders"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=6.0,
            check=False,
        )
        found: list[str] = []
        for line in proc.stdout.splitlines():
            parts = line.strip().split()
            if len(parts) < 2:
                continue
            name = parts[1]
            if "videotoolbox" in name or (name in HW_H264_ENCODERS and _hw_encoder_works(name)):
                found.append(name)
        return sorted(set(found))
    except (OSError, subprocess.SubprocessError):
        return []


def preferred_h264_hw_encoder(hw_encoders: list[str] | None) -> str | None:
    """按 HW_H264_ENCODERS 优先级返回可用的 H.264 硬件编码器；没有则返回 None（调用方回退 libx264）。"""
    available = set(hw_encoders or [])
    for name in HW_H264_ENCODERS:
        if name in available:
            return name
    return None


def h264_hw_args(encoder: str, bitrate: str, *, profile_high: bool = True) -> list[str]:
    """硬件 H.264 编码参数。VideoToolbox 保持原有参数；其它编码器补 yuv420p（NVENC 等不收 10bit/RGB 输入）。"""
    args = ["-c:v", encoder, "-b:v", bitrate]
    if profile_high:
        args += ["-profile:v", "high"]
    if not encoder.endswith("_videotoolbox"):
        args += ["-pix_fmt", "yuv420p"]
    return args


def _check_python_pkg(module_name: str, venv_site_dirs: list[Path]) -> dict[str, Any]:
    if importlib.util.find_spec(module_name) is not None:
        return {"installed": True, "source": "active_python"}
    for site_dir in venv_site_dirs:
        if (site_dir / module_name).is_dir() or (site_dir / f"{module_name}.py").is_file():
            return {"installed": True, "source": "workspace_venv"}
    return {"installed": False, "source": None}


def venv_bin_dir(venv_dir: Path | None = None, *, is_windows: bool | None = None) -> Path:
    """返回跨平台 .venv 可执行文件目录：Windows 为 Scripts/，Unix 为 bin/。"""
    base = Path(venv_dir) if venv_dir is not None else VENV_DIR
    win = (os.name == "nt") if is_windows is None else bool(is_windows)
    return base / ("Scripts" if win else "bin")


def venv_python_path(venv_dir: Path | None = None, *, is_windows: bool | None = None) -> Path:
    """返回跨平台 .venv Python 解释器路径：Windows 为 Scripts/python.exe，Unix 为 bin/python。"""
    win = (os.name == "nt") if is_windows is None else bool(is_windows)
    return venv_bin_dir(venv_dir, is_windows=win) / ("python.exe" if win else "python")


def venv_site_packages_dirs(venv_dir: Path | None = None, *, is_windows: bool | None = None) -> list[Path]:
    """返回跨平台 .venv site-packages 目录列表：Windows 检查 Lib/site-packages，Unix 检查 lib/python*/site-packages。"""
    base = Path(venv_dir) if venv_dir is not None else VENV_DIR
    win = (os.name == "nt") if is_windows is None else bool(is_windows)
    if win:
        sp = base / "Lib" / "site-packages"
        return [sp] if sp.is_dir() else []
    lib_dir = base / "lib"
    if not lib_dir.is_dir():
        return []
    return [p for p in sorted(lib_dir.glob("python*/site-packages")) if p.is_dir()]


def detect_camera_label(media_inventory: dict[str, Any] | None) -> str | None:
    """从 media_inventory.json 的 clips 元数据 tags 中提取真实相机型号名称；无可用元数据时返回 None。"""
    if not isinstance(media_inventory, dict):
        return None
    clips = media_inventory.get("clips")
    if not isinstance(clips, list):
        return None
    for clip in clips:
        if not isinstance(clip, dict):
            continue
        tags = clip.get("tags")
        if not isinstance(tags, dict) or not tags:
            continue
        lower_tags = {str(k).lower(): str(v).strip() for k, v in tags.items() if v is not None and str(v).strip()}
        model = (
            lower_tags.get("com.apple.quicktime.model")
            or lower_tags.get("model")
            or lower_tags.get("com.android.model")
            or lower_tags.get("camera_model_name")
        )
        make = (
            lower_tags.get("com.apple.quicktime.make")
            or lower_tags.get("make")
            or lower_tags.get("com.android.manufacturer")
        )
        if model:
            if make and make.lower() not in model.lower():
                return f"{make} {model}".strip()
            return model
        for key in ("encoder", "comment", "firmware"):
            val = lower_tags.get(key, "")
            if not val:
                continue
            vl = val.lower()
            if any(brand in vl for brand in ("gopro", "insta360", "dji", "osmo", "sony", "garmin", "ace pro", "hero")):
                if not vl.startswith("lavf"):
                    return val[:48].strip()
    return None


def _find_venv_site_dirs() -> list[Path]:
    return venv_site_packages_dirs()


def detect_environment() -> dict[str, Any]:
    """检测本机运行环境、编解码能力、.venv 及可选工具状态。"""
    venv_python = venv_python_path()
    venv_exists = venv_python.is_file()
    venv_site_dirs = _find_venv_site_dirs()

    ffmpeg_line = _run_cmd_first_line([FFMPEG_BIN, "-version"])
    ffprobe_line = _run_cmd_first_line([FFPROBE_BIN, "-version"])
    node_bin = shutil.which("node") or "/usr/local/bin/node"
    node_ver = _run_cmd_first_line([node_bin, "-v"]) if os.path.isfile(node_bin) else None

    hw_encoders = _detect_hw_encoders()

    # 检测核心内置库版本
    builtin_libs: dict[str, str | None] = {}
    for mod_name in ("numpy", "scipy", "PIL"):
        try:
            mod = __import__(mod_name)
            builtin_libs[mod_name] = getattr(mod, "__version__", "installed")
        except ImportError:
            builtin_libs[mod_name] = None

    # 可选依赖检测
    fitparse_info = _check_python_pkg("fitparse", venv_site_dirs)
    bin_dir = venv_bin_dir()
    gopro_cli = bin_dir / "gopro-dashboard.py"
    if not gopro_cli.is_file() and os.name == "nt":
        alt_cli = bin_dir / "gopro-dashboard.exe"
        if alt_cli.is_file():
            gopro_cli = alt_cli
    gopro_pkg = _check_python_pkg("gopro_overlay", venv_site_dirs)
    gopro_installed = gopro_pkg["installed"] or gopro_cli.is_file() or bool(
        shutil.which("gopro-dashboard.py")
    )
    librosa_info = _check_python_pkg("librosa", venv_site_dirs)
    whisper_info = _check_python_pkg("faster_whisper", venv_site_dirs)
    gyroflow_bin = shutil.which("gyroflow")
    gyroflow_app = Path("/Applications/Gyroflow.app").exists()

    optional_tools = {
        "fitparse": {
            "installed": fitparse_info["installed"],
            "source": fitparse_info["source"],
            "fallback": "builtin_fit_binary_parser",
        },
        "gopro_overlay": {
            "installed": gopro_installed,
            "cli_path": str(gopro_cli) if gopro_cli.is_file() else shutil.which("gopro-dashboard.py"),
            "fallback": "builtin_pil_safa_hud",
        },
        "librosa": {
            "installed": librosa_info["installed"],
            "source": librosa_info["source"],
            "fallback": "builtin_numpy_scipy_beat_sync",
        },
        "faster_whisper": {
            "installed": whisper_info["installed"],
            "source": whisper_info["source"],
            "fallback": None,
        },
        "gyroflow": {
            "installed": bool(gyroflow_bin or gyroflow_app),
            "path": gyroflow_bin or ("/Applications/Gyroflow.app" if gyroflow_app else None),
            "fallback": "insta360_studio_manual_export",
        },
    }

    return {
        "workspace_root": str(WORKSPACE_ROOT),
        "python": {
            "version": sys.version.split()[0],
            "executable": sys.executable,
            "builtin_libs": builtin_libs,
        },
        "ffmpeg": {
            "bin": FFMPEG_BIN,
            "available": ffmpeg_line is not None,
            "version": ffmpeg_line,
            "hw_encoders": hw_encoders,
        },
        "ffprobe": {
            "bin": FFPROBE_BIN,
            "available": ffprobe_line is not None,
            "version": ffprobe_line,
        },
        "node": {
            "available": node_ver is not None,
            "bin": node_bin if node_ver is not None else None,
            "version": node_ver,
        },
        "venv": {
            "path": str(VENV_DIR),
            "exists": venv_exists,
            "python": str(venv_python) if venv_exists else None,
        },
        "optional_tools": optional_tools,
        "policy": copy.deepcopy(HARD_POLICY_SUMMARY),
    }
