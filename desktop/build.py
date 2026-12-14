"""构建当前平台的 VeloCut 桌面安装包。

macOS：``build/desktop/VeloCut-<版本>-macos-<arch>.dmg``。
Windows：``build/desktop/VeloCut-<版本>-windows-x64-setup.exe``（Inno Setup，按用户安装，无需管理员）。

程序是 Electron 外壳（``desktop/electron``，用 @electron/packager 打包），在自己的窗口里显示 VeloCut 工作台。
外壳的 ``resources/velocut`` 目录自带 Python（uv 提供的 python-build-standalone）、``requirements-desktop.txt`` 中的依赖、已构建的前端、
FFmpeg / FFprobe 静态构建（GPL）与可再分发的配乐（只收 CC0 / CC BY，NCS 等不可再分发的曲目不进安装包）。

用法::

    python3 desktop/build.py [--skip-frontend] [--bgm-dir 目录]

需要 PATH 上有 ``uv`` 与 ``npm``（npm 同时为外壳安装 Electron）；Windows 另需 Inno Setup 的 ``iscc``。
配乐音频不入库：默认从 ``assets/bgm`` 取，CI 中用 ``--bgm-dir`` 指向解压后的曲库。
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "desktop"
PYTHON_VERSION = "3.13"
UV = os.environ.get("UV", "uv").split()
IS_MAC = sys.platform == "darwin"
IS_WIN = os.name == "nt"

# FFmpeg 9.1 静态构建（GPL，含 libx264；Windows 版含 NVENC / QSV / AMF）。校验和与安装包同源下载后比对。
FFMPEG = {
    ("darwin", "arm64"): [
        "https://ffmpeg.martin-riedl.de/download/macos/arm64/1795207104_9.1/ffmpeg.zip",
        "https://ffmpeg.martin-riedl.de/download/macos/arm64/1795207104_9.1/ffprobe.zip",
    ],
    ("darwin", "x64"): [
        "https://ffmpeg.martin-riedl.de/download/macos/amd64/1795212433_9.1/ffmpeg.zip",
        "https://ffmpeg.martin-riedl.de/download/macos/amd64/1795212433_9.1/ffprobe.zip",
    ],
    ("win32", "x64"): ["https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.1-essentials_build.zip"],
}
#: 允许随安装包再分发的配乐许可（catalog.json 的 license 字段）
REDISTRIBUTABLE_LICENSES = {"CC0 1.0", "CC BY 3.0", "CC BY 4.0"}

APP_FILES = ["studio_server.py", "THIRD_PARTY_NOTICES.md"]
#: 许可证尚未选定（见 docs/DESKTOP_RELEASE_PLAN.md D3），存在时才随包分发
OPTIONAL_FILES = ["LICENSE"]
APP_DIRS = ["pipeline", "presets", "web", "desktop"]


def run(*cmd: str | Path, cwd: Path | None = None) -> None:
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], cwd=cwd, check=True)


def download(url: str, attempts: int = 3) -> bytes:
    """下载构建输入；经代理的大文件偶有断流，重试几次。"""
    for attempt in range(1, attempts + 1):
        print(f"+ download {url} (attempt {attempt})", flush=True)
        # 部分镜像拒绝 urllib 默认 UA（403），使用中性的构建脚本 UA
        request = urllib.request.Request(url, headers={"User-Agent": "velocut-desktop-build"})
        try:
            with urllib.request.urlopen(request, timeout=300) as resp:
                return resp.read()
        except urllib.error.HTTPError as err:
            if err.code < 500 or attempt == attempts:
                raise
        except OSError:
            if attempt == attempts:
                raise
    raise AssertionError("unreachable")


def arch() -> str:
    return "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"


def version() -> str:
    text = (ROOT / "pipeline" / "__init__.py").read_text(encoding="utf-8")
    return text.split('__version__ = "', 1)[1].split('"', 1)[0]


def build_frontend() -> None:
    npm = "npm.cmd" if IS_WIN else "npm"
    run(npm, "ci", "--no-audit", "--no-fund", cwd=ROOT / "frontend")
    run(npm, "run", "build", cwd=ROOT / "frontend")


def stage_python(dest: Path) -> Path:
    download_dir = OUT / "python-download"
    run(*UV, "python", "install", PYTHON_VERSION, "--install-dir", download_dir, "--no-bin")
    exe_name = "python.exe" if IS_WIN else "bin/python3"
    candidates = sorted(
        p for p in download_dir.glob("cpython-*") if (p / exe_name).exists() and "freethreaded" not in p.name
    )
    if not candidates:
        raise SystemExit(f"uv 没有安装 CPython {PYTHON_VERSION} 到 {download_dir}")
    shutil.copytree(candidates[-1], dest, symlinks=True)
    for marker in dest.glob("**/EXTERNALLY-MANAGED"):  # 私有副本，依赖直接装进去
        marker.unlink()
    python = dest / exe_name
    run(*UV, "pip", "install", "--python", python, "--no-cache", "-r", ROOT / "requirements-desktop.txt")
    return python


def copy_app(app: Path, bgm_dir: Path) -> None:
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "build", "vendor")
    # Electron 外壳（含 node_modules）与构建脚本/安装配置/源图标不进 Python 应用目录
    ignore_desktop = shutil.ignore_patterns(
        "__pycache__", "*.pyc", "build", "vendor", "electron", "build.py", "velocut.iss", "icon.png"
    )
    app.mkdir(parents=True)
    for name in APP_FILES:
        shutil.copy2(ROOT / name, app / name)
    for name in OPTIONAL_FILES:
        if (ROOT / name).is_file():
            shutil.copy2(ROOT / name, app / name)
    for name in APP_DIRS:
        shutil.copytree(ROOT / name, app / name, ignore=ignore_desktop if name == "desktop" else ignore)
    copy_bgm(bgm_dir, app / "assets" / "bgm")


def copy_bgm(source: Path, target: Path) -> None:
    """只收可再分发的曲目，并写出与之对应的 catalog.json；缺文件直接报错，不静默漏曲。"""
    catalog = json.loads((ROOT / "assets" / "bgm" / "catalog.json").read_text(encoding="utf-8"))
    kept = [t for t in catalog["tracks"] if t.get("license") in REDISTRIBUTABLE_LICENSES]
    target.mkdir(parents=True)
    missing = [t["filename"] for t in kept if not (source / t["filename"]).is_file()]
    if missing:
        raise SystemExit(f"配乐目录 {source} 缺少：{', '.join(missing)}")
    for track in kept:
        shutil.copy2(source / track["filename"], target / track["filename"])
    dropped = len(catalog["tracks"]) - len(kept)
    catalog["tracks"] = kept
    catalog["total_tracks"] = len(kept)
    (target / "catalog.json").write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.copy2(ROOT / "assets" / "bgm" / "LICENSES.md", target / "LICENSES.md")
    print(f"+ bgm: 收入 {len(kept)} 首可再分发曲目，排除 {dropped} 首", flush=True)


def fetch_ffmpeg(bin_dir: Path) -> None:
    bin_dir.mkdir(parents=True)
    license_written = False
    for url in FFMPEG[(sys.platform, arch())]:
        payload = download(url)
        expected = download(url + ".sha256").decode("utf-8").split()[0].strip().lower()
        actual = hashlib.sha256(payload).hexdigest()
        if actual != expected:
            raise SystemExit(f"{url} 校验和不符：{actual} != {expected}")
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            for member in archive.namelist():
                name = Path(member).name
                if name in ("ffmpeg", "ffprobe", "ffmpeg.exe", "ffprobe.exe"):
                    (bin_dir / name).write_bytes(archive.read(member))
                    if not IS_WIN:
                        (bin_dir / name).chmod(0o755)
                if name in ("LICENSE", "LICENSE.txt", "COPYING.GPLv3"):
                    (bin_dir / "FFMPEG-LICENSE.txt").write_bytes(archive.read(member))
                    license_written = True
    if not license_written:
        (bin_dir / "FFMPEG-LICENSE.txt").write_text(
            "FFmpeg / FFprobe bundled with VeloCut are distributed under the GNU General Public License (GPL v3).\n"
            "See THIRD_PARTY_NOTICES.md for build sources, license terms, and corresponding source links.\n"
            "https://www.gnu.org/licenses/gpl-3.0.txt\n",
            encoding="utf-8",
        )
    for tool in ("ffmpeg", "ffprobe"):
        if not (bin_dir / (tool + (".exe" if IS_WIN else ""))).is_file():
            raise SystemExit(f"FFmpeg 安装包里没有 {tool}")


def make_icons(python: Path) -> Path:
    """用安装包自带的 Pillow 把 ``desktop/icon.png`` 渲染成应用图标（macOS .icns，Windows .ico）。"""
    script = (
        "import sys; from PIL import Image\n"
        "img = Image.open(sys.argv[1]).convert('RGBA')\n"
        "side = max(img.size); canvas = Image.new('RGBA', (side, side), (0, 0, 0, 0))\n"
        "canvas.paste(img, ((side - img.width) // 2, (side - img.height) // 2))\n"
        "canvas.resize((1024, 1024)).save(sys.argv[2])\n"
    )
    target = OUT / ("velocut.ico" if IS_WIN else "velocut.icns")
    run(python, "-c", script, ROOT / "desktop" / "icon.png", target)
    return target


def package_electron(resources: Path, icon: Path, app_version: str) -> Path:
    """打包 Electron 外壳，再把 ``resources`` 移进去作为 ``velocut``；返回 packager 输出目录。"""
    shell = ROOT / "desktop" / "electron"
    npm, npx = ("npm.cmd", "npx.cmd") if IS_WIN else ("npm", "npx")
    run(npm, "ci", "--no-audit", "--no-fund", cwd=shell)
    target = "win32" if IS_WIN else "darwin"
    # --protocol 把 velocut:// 写进 Info.plist 的 CFBundleURLTypes（应用间链接）；Windows 由 velocut.iss 写注册表
    mac_only = [] if IS_WIN else [
        "--app-bundle-id=io.github.velocut.desktop",
        "--protocol=velocut",
        "--protocol-name=VeloCut",
    ]
    run(
        npx,
        "--no-install",
        "electron-packager",
        shell,
        "VeloCut",
        f"--platform={target}",
        f"--arch={arch()}",
        f"--app-version={app_version}",
        *mac_only,
        f"--icon={icon}",
        "--asar",
        f"--out={OUT / 'packager'}",
        "--overwrite",
        cwd=shell,
    )
    app_dir = OUT / "packager" / f"VeloCut-{target}-{arch()}"
    # 用移动而不是 --extra-resource：packager 以 fs.cp 复制，会把 Python 目录里的相对符号链接改写成指向本构建目录的绝对路径
    resources_dir = app_dir / "resources" if IS_WIN else app_dir / "VeloCut.app" / "Contents" / "Resources"
    shutil.move(resources, resources_dir / "velocut")
    return app_dir


def package_mac(app_dir: Path, app_version: str) -> Path:
    bundle = app_dir / "VeloCut.app"
    plist = bundle / "Contents" / "Info.plist"
    # 沿用原 .app 的最低系统版本 macOS 14，声明视频应用分类并移除未使用的隐私权限声明
    run("plutil", "-replace", "LSMinimumSystemVersion", "-string", "14.0", plist)
    run("plutil", "-replace", "LSApplicationCategoryType", "-string", "public.app-category.video", plist)
    for unused_key in (
        "NSCameraUsageDescription",
        "NSMicrophoneUsageDescription",
        "NSAudioCaptureUsageDescription",
        "NSBluetoothAlwaysUsageDescription",
        "NSBluetoothPeripheralUsageDescription",
    ):
        subprocess.run(
            ["plutil", "-remove", unused_key, str(plist)],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    run("codesign", "--force", "--deep", "--sign", "-", bundle)  # ad-hoc 签名：arm64 可执行文件必须带签名
    run("codesign", "--verify", "--deep", "--strict", bundle)
    dmg = OUT / f"VeloCut-{app_version}-macos-{arch()}.dmg"
    run("hdiutil", "create", "-volname", "VeloCut", "-srcfolder", bundle, "-ov", "-format", "UDZO", dmg)
    return dmg


def package_windows(app_dir: Path, icon: Path, app_version: str) -> Path:
    run(
        "iscc",
        f"/DAppVersion={app_version}",
        f"/DAppDir={app_dir}",
        f"/DIconFile={icon}",
        f"/DOutputDir={OUT}",
        ROOT / "desktop" / "velocut.iss",
    )
    return OUT / f"VeloCut-{app_version}-windows-x64-setup.exe"


def main() -> int:
    # Windows runner 的控制台为 cp1252，构建日志是中文。
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skip-frontend", action="store_true", help="沿用已构建的 web/")
    parser.add_argument("--bgm-dir", type=Path, default=ROOT / "assets" / "bgm", help="配乐音频所在目录")
    args = parser.parse_args()
    if not (IS_MAC or IS_WIN):
        raise SystemExit("桌面安装包只在 macOS 或 Windows 上构建")

    app_version = version()
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    if not args.skip_frontend:
        build_frontend()
    resources = OUT / "stage" / "velocut"
    python = stage_python(resources / "python")
    copy_app(resources / "app", args.bgm_dir.resolve())
    fetch_ffmpeg(resources / "app" / "bin")
    icon = make_icons(python)
    app_dir = package_electron(resources, icon, app_version)
    artifact = package_mac(app_dir, app_version) if IS_MAC else package_windows(app_dir, icon, app_version)
    print(f"Built {artifact}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
