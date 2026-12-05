# 第三方组件声明

VeloCut 桌面安装包（GitHub Release 中的 `.dmg` / `-setup.exe`）随附以下第三方组件。源码仓库本身不包含这些二进制文件，由 `desktop/build.py` 在构建时下载或安装。

## 随安装包分发的程序

| 组件 | 版本 | 许可证 | 来源 / 对应源码 |
| --- | --- | --- | --- |
| FFmpeg / FFprobe（macOS） | 9.1 静态构建 | GPL-3.0-or-later（启用 libx264 等 GPL 组件） | 构建：<https://ffmpeg.martin-riedl.de/>；源码：<https://ffmpeg.org/download.html> |
| FFmpeg / FFprobe（Windows） | 9.1 essentials | GPL-3.0-or-later | 构建：<https://www.gyan.dev/ffmpeg/builds/>；源码：<https://ffmpeg.org/download.html> |
| CPython（python-build-standalone） | 3.13 | PSF-2.0（及其内置组件各自的许可） | <https://github.com/astral-sh/python-build-standalone> |
| NumPy | 见 `requirements-desktop.txt` | BSD-3-Clause | <https://numpy.org/> |
| SciPy | 同上 | BSD-3-Clause | <https://scipy.org/> |
| Pillow | 同上 | MIT-CMU | <https://python-pillow.org/> |
| pystray | 同上 | LGPL-3.0 | <https://github.com/moses-palmer/pystray> |
| PyObjC（仅 macOS） | 同上 | MIT | <https://github.com/ronaldoussoren/pyobjc> |
| Send2Trash（仅 Windows） | 同上 | BSD-3-Clause | <https://github.com/arsenetar/send2trash> |
| six | 同上 | MIT | <https://github.com/benjaminp/six> |

FFmpeg 以独立可执行文件形式随附，VeloCut 通过子进程调用，不链接其库。按 GPL 要求，上表给出了对应版本的源码获取方式。

## 网页前端打包的依赖

`web/` 由 `frontend/` 构建，内含 React、React DOM、@xyflow/react、lucide-react、wavesurfer.js、clsx、tailwind-merge（均为 MIT 或 ISC）与 Inter 字体（@fontsource-variable/inter，SIL OFL 1.1）。完整依赖与版本见 `frontend/package-lock.json`。

## 配乐

安装包只收录 `assets/bgm/catalog.json` 中许可为 CC0 1.0、CC BY 3.0 或 CC BY 4.0 的曲目，逐曲作者、来源与署名要求见 [`assets/bgm/LICENSES.md`](assets/bgm/LICENSES.md)。使用 CC BY 曲目发布视频时须按该表署名。许可为 “NCS Free for Creators” 的曲目不允许再分发，不进入安装包。
