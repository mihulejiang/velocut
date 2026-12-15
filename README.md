# VeloCut

面向 **Insta360 GO Ultra** 骑行素材的本地自动化剪辑引擎、多智能体编排工作流与 **VeloCut** 可视化 Web 工作台。

在线演示与下载：<https://mihulejiang.github.io/velocut/>（演示为真实工作台界面，回放一期合成示例素材，只读）。

项目以 **SAFA Brian 电影速度感**为核心审美基线：**全原速 `1.0x` 流畅剪辑 + 通透高动态 HDR 调色 + 强拍精准卡点 + 极简/赛事级 `.fit`/`.gpx` HUD 仪表盘 + EBU R128 混音**，永久禁用后期模拟假 ND 运动模糊与阶跃突加速。

---

## 核心能力一览

### 从哪张画布开始

- **混剪**是新旧期次的默认工作流。沿用六种创作模式、两行画布、分镜审批和预览审批。
- **爬坡挑战**在新建期次时选择。关联有时间和海拔的 FIT 或 GPX，体检原片并核验至少两个画面事件。选择候选坡段或拖动剖面手柄，核对范围、素材覆盖率和入选片段，再通过闸门 1。片段按拍摄时间原速硬切，遇空档时进度跳进。默认保留原声，可选低音量合规配乐。预览含赛段 HUD 和 3.5 秒成绩卡，闸门 2 通过后方可出终版。
- **成片派生**是以上两种期次的第二张画布。选定终版或通过预览审批后，切换到「派生」。默认一次生成两条 25 秒竖屏、一条约 15 秒预告、三张封面和一份含许可的文案。逐项预览并通过或退回，退回项可单独重跑。通过项按来源存入 `03_export/derivatives/approved-<来源文件主名>/`，可在访达中显示。重选成片保留旧版本和意见。

在 `frontend/` 运行 `VITE_DEMO=true npm run build` 可构建只读演示。首期混剪示例展示派生审批，切换到 `Synth-Climb` 可查看赛段、校时证据和预览。示例全部使用合成素材，视频为便于加载的压缩副本。

### 1. 混剪的六大视频创作模式（`presets/video_modes.json`）

| 模式 ID | 名称 | 画幅 | 定位与专属能力 |
| :--- | :--- | :--- | :--- |
| `safa_cinema` *(默认)* | **SAFA 电影高光** | `16:9` | 四幕叙事、全 `1.0x` 原速、`≥85%` 强拍硬切 + 高潮撞 Drop、通透 HDR 调色与极简底部 HUD |
| `kom_descent` | **山路放坡 / KOM 竞速沉浸** | `16:9` | 长镜头连贯压弯/爬坡沉浸体验，突出真实破风与棘轮原声（BGM 弱铺底），默认开启 `velon_peloton` 高刷 HUD |
| `voiceover_guide` | **口播骑行日记 / 路线攻略** | `16:9` | 自动人声活跃段检测（VAD）剔除长停顿、人声段强闪避 BGM（`-10.5dB`）、支持可选 `faster-whisper` / `.srt` 字幕与片尾数据总结卡（`pipeline/voiceover.py`） |
| `vertical_sprint` | **竖屏 9:16 高燃短切** | `9:16` | 适配抖音 / 小红书 / 视频号 / Reels；高密度强拍快切、Drop 前切入，支持 `cinema_blur` 与 `crop_fill` 双版式一键派生（`pipeline/vertical_export.py`） |
| `group_multicam` | **团骑多机位混剪** | `16:9` | 胸挂主视角 + 尾座/跟拍 + 无人机空镜；通过 FFT 音频互相关自动同步多机位时间偏移，强拍交替切机位（`pipeline/multicam.py`） |
| `touring_story` | **长途骑游 / 年度混剪** | `16:9` | 自动渲染 4 秒动态 GPS 轨迹生长开场动画、按拍摄时间分幕叙事，片尾附 3 秒骑行数据总结账单卡（`pipeline/route_intro.py`） |

### 2. 五套 2x 超采样 HUD 视觉皮肤（`pipeline/hud_renderer.py`）

内置零外部重型依赖的 2x 超采样 PIL RGBA + `qtrle` 透明层渲染管道（同时兼容 `gopro-dashboard-overlay` XML 布局 `presets/hud_safa_minimal.xml`），默认启用 **3 秒滑动平均平滑滤波**抑制 GPS 瞬时数值抖动，并在 Web 端支持同屏实景对比画廊：

| 皮肤 ID | 名称 | 视觉结构与适用场景 |
| :--- | :--- | :--- |
| `safa_minimal` | **SAFA 极简电影底栏** | 无边框底部柔和暗角、凝体速度 + 橙色强调短线、坡度/海拔/里程/心率/功率与右下发光 GPS 轨迹 |
| `velon_peloton` | **环法 / Velon 职业赛事条** | 底部深色磨砂播报长条 + 动态区间色竖标、3s 功率（`W` / `W/kg`）、心率区间胶囊与彩色坡度分级海拔剖面 |
| `norcal_crit` | **NorCal 绕圈赛数据舱** | 左下战术数据舱（主卡大字功率 + Z1–Z7 能量格，副卡速度/心率/踏频/坡度）+ 右下高反差绕圈轨迹与峰值标签 |
| `alpine_arc` | **F1 / MotoGP 极速放坡弧形表** | 2x 超采样 240° 速度进度弧 + 细刻度、居中大数字速度、实时坡度倾角指示线与右侧滚动海拔落差剖面 |
| `vertical_pill` | **9:16 竖屏悬浮磨砂胶囊** | 避开短视频 UI 遮挡区的安全区半透明磨砂胶囊（速度 · 坡度 · 心率/海拔 + 迷你矢量路线缩影） |

### 3. 混剪的五大专业智能体与双审批闸门

支持通过 **Web 本地编排器**（`pipeline/orchestrator.py`）或 **Antigravity 原生工作流**（`workflows/cycling_vlog_workflow.py`）调度 5 个专业智能体协同作业：

| 智能体 | 核心模块 | 阶段与产出 |
| :--- | :--- | :--- |
| **MediaTelemetryInspector** | `pipeline/inspector.py`, `pipeline/telemetry.py` | Phase 0：原片只读 `ffprobe` 体检（自动跳过 `.lrv`）、FreeFrame 检测、风噪/动态分析、缩略图接触表、`.fit`/`.gpx` 解析；体检后自动粗筛素材（高光 / 备选 / 建议跳过），启用 HUD 时自动预估校时偏移（仅作参考，仍须 ≥2 事件点人工核验） |
| **VisualDirector** | `pipeline/inspector.py`, `pipeline/episode_store.py` | Phase 1：数据 + 接触表双维挑高光，生成 4 幕全原速分镜单（剔除建议跳过的废片、优先高光；BGM 舒缓段与悬念停顿处切到呼吸过渡混音，片长向音乐自然收尾点收束）并触发 **强制闸门 1（分镜审批）** |
| **MusicBeatArchitect** | `pipeline/beat_sync.py` | Phase 2：匹配 `assets/bgm/` 曲库、检测强拍与 Drop 结构、整帧拍点量化（目标误差 `≤ ±20ms`） |
| **RenderHudEngineer** | `pipeline/hud_renderer.py`, `pipeline/renderer.py` | Phase 3–5：≥2 视觉事件点 HUD 校时、先调色后叠透明 HUD、通透 HDR 调色、EBU R128 混音，渲染递增 `-vN` 成片 |
| **QualityAssuranceReviewer** | `pipeline/qa_publish.py` | Phase 4–5：`ffprobe` + 响度复核 + 6 帧抽检，触发 **强制闸门 2（预览验收）**；终版阶段生成封面、CC-BY 发布文案与 `.fcpxml` |

### 4. VeloCut Web 工作台（`studio_server.py` + `frontend/`）

- **前端技术栈**：React 19 + React Flow（`@xyflow/react`）+ Tailwind CSS v4 + WaveSurfer.js + TypeScript（Vite 构建产物位于 `web/`）。
- **后端服务**：Python 原生 HTTP 服务，提供 REST API、SSE 实时运行日志与 HTTP Range 音视频流播放。
- **核心交互**：多智能体 DAG 画布、Inspector 抽屉、接触表大图看片、分镜单可视编辑（卡片内只读预览原片、一键设为入点/出点、试看本镜；浏览器解码不了时自动生成 `02_work/preview_proxy/` H.264 预览代理）、16 首合规 CC-BY / CC0 曲库试听、HUD 皮肤画廊对比与双事件点 `offset_sec` 校准、分镜卡片逐镜选择调色预设（不选时按幕次/备注自动在日光与落日预设间切换）、一键导出发布包、`02_work/` 历史缓存安全清理（含 `segment_cache/` 中的时间线与混音缓存、`hud_overlay/` 中的 HUD 叠层缓存），以及 `03_export/` 版本管理（显式选定终版，之后渲染新版本不会覆盖该记录；早于选定终版的旧终版和预览版经确认后移到 macOS 废纸篓，可恢复；选定终版与闸门 2 审批版本受保护）。

### 改 HUD 快速重出片

渲染时除了逐镜切片，还会缓存拼好转场的调色时间线、混音并完成响度归一的音轨，以及按参数生成的透明 HUD 叠层（缓存键包含全部输入与渲染代码版本，任一变化即失效）。只改 HUD 皮肤、缩放或透明度时，只需重绘 HUD 并重新封装。实测：2K、17 镜、约 130 秒的合成素材，从 64 秒降到约 35 秒，参数不变时重出约 21 秒；与不用缓存的输出逐帧一致（PSNR=inf），响度一致。剩余时间主要是 HUD 重绘和最终编码，叠加 HUD 必须重新编码，这两步省不掉。

### 5. 通透 HDR 调色与 EBU R128 音频混音

- **4 套 HDR 调色预设（`presets/color_grades.json`）**：`safa_hdr_daylight`（日光巡航）、`safa_hdr_golden_hour`（黄金落日）、`safa_hdr_neutral`（阴天/高光保留）、`insta360_flat_to_hdr`（Flat / I-Log 还原），统一基于 `h264_videotoolbox` / `hevc_videotoolbox` 硬件加速。
- **6 组场景混音策略（`presets/audio_profiles.json`）**：针对高速破风、落日巡航、棘轮原声、呼吸过渡、收尾滑行与人声口播分别配置高通抑风噪与 BGM 闪避，并执行两遍 `loudnorm`（目标 `-14.0 LUFS`，真峰值 `-1.2 dBTP`，`48kHz stereo`）。

---

## 与 VeloTrace 互通

VeloTrace 是独立仓库的骑行轨迹平台。两边只通过 HTTP 通信，不共享代码，也不读对方的目录：

- **VeloTrace → VeloCut**：VeloTrace 活动页的"用这次骑行剪 vlog"打开 `http://127.0.0.1:8765/?velotrace_activity=<活动 ID>`，自动弹出新建期次并预填活动。
- **VeloCut → VeloTrace**：服务端读取 `GET /api/v1/activities/{id}/ride-package`，把数据包转成带心率、踏频、速度、功率扩展的 GPX，设为期次遥测文件，并记录活动 ID 和回链。
- **配置**：本地使用无需配置。桌面版先读两边共享的实例登记（见下文「桌面版」），找不到时默认连 `http://localhost:8080`，用 VeloTrace 的本地免登录模式取令牌（缓存到过期前）。如果 VeloTrace 部署到别处或关闭了免登录，再在 `.env` 里设 `VELOTRACE_URL`、`VELOTRACE_API_KEY`（只勾选 `activities:read`），见 `.env.example`。凭据只在服务端使用，不下发浏览器。
- **落盘位置**：导入的数据保存在 `episodes/<期次>/01_analysis/velotrace/`，不写 `00_raw`；内容变化时按 `-v2` 递增另存。该目录含个人 GPS 轨迹，已加入 `.gitignore`。
- **校时**：导入只提供遥测，HUD 叠加前仍须完成 ≥2 个视觉事件点校时。
- **契约**：`velotrace.ride-package` 第 1 版，定义在 VeloTrace 仓库的 `docs/integrate/ride-package.md`。遇到不认识的格式或版本时直接拒绝。
- **VeloTrace 骑行实况 → 开场 / 片尾**：在 VeloTrace「骑行实况」导出 MP4，在渲染面板「开场来源」点「导入 VeloTrace 实况」上传（存到 `01_analysis/velotrace/film-vN.*`，不覆盖），开场来源自动切到「VeloTrace 实况」。实况自带数据仪表，所以不调色、不叠 VeloCut HUD；画面按成片分辨率与帧率缩放补边，照常参与转场。选了实况但文件缺失时渲染直接报错，不退回轨迹开场。
  - **位置**（`film_position`）：「开场」替代内置 2D 轨迹开场；「片尾」接在正片之后（默认 0.5 秒叠化进入，结尾淡出），开场按原逻辑处理；同时有片尾骑行账单卡时顺序为 正片 → 实况 → 账单卡。
  - **原声**（`film_keep_audio`，默认关）：默认去掉原声换静音（避免与配乐冲突）；勾选「保留实况原声」后用实况原声（规格化为 48k 立体声，按片段时长补齐），配乐在实况段按与镜头闪避相同的包络压低约 12 dB；实况本身没有音轨时仍是静音。
  - **竖屏**：竖屏高光派生同样按所选位置放入实况，缩放补边到 1080×1920——竖屏实况铺满，横屏实况上下补黑边；与相邻镜头硬切，经淡入淡出衔接。
- **高光片段 → VeloTrace 路线影片**：渲染面板「导出高光片段」（需闸门 1 已批准）按分镜逐镜头导出调色短片到 `03_export/highlights-vN/`，不叠 HUD、不加淡入淡出，默认 1920×1080 H.264，附 `highlights.json` 清单。每段写入真实拍摄时间：原片 `creation_time` + 镜头入点 + 已核验的 `offset_sec`，入点挪到整秒（MP4 只记整秒）；文件名为骑行当地时间的 `VID_YYYYMMDD_HHMMSS_<镜头号>.mp4`（时区取 VeloTrace 活动，没有时按原片文件名推算）。在 VeloTrace「骑行实况 → 相机片段」选这些文件即可按时间自动落到路线上；未完成 HUD 校时的期次按相机时钟导出，VeloTrace 里可能要手动调偏移。

## 桌面版（macOS / Windows）

不想装 Python、FFmpeg 的用户可从 GitHub Releases 下载安装包，数据只存在本机：

| 系统 | 文件 |
| --- | --- |
| macOS 14+，Apple 芯片 | `VeloCut-<版本>-macos-arm64.dmg` |
| Windows 10/11 x64 | `VeloCut-<版本>-windows-x64-setup.exe`（按用户安装，无需管理员） |

- **首次打开**：安装包未做代码签名。macOS 若拒绝打开，到「系统设置 → 隐私与安全性」点「仍要打开」，或执行一次 `xattr -dr com.apple.quarantine /Applications/VeloCut.app`；Windows SmartScreen 提示时点「更多信息 → 仍要运行」。
- **运行方式**：工作台在自己的窗口中运行，有 Dock / 任务栏图标，没有菜单栏 / 托盘图标；本机服务默认端口 8765，被占用时顺延。「打开数据目录」在 **File** 菜单（Windows 窗口菜单栏默认隐藏，按 Alt 显示）。macOS 关闭窗口后程序继续运行，点 Dock 图标重新打开，Cmd+Q 退出；Windows 关闭窗口即退出。
- **数据目录**：macOS `~/Library/Application Support/VeloCut`，Windows `%LOCALAPPDATA%\VeloCut`；含 `episodes/`、`presets/`、`assets/bgm/`、`logs/`。可用环境变量 `VELOCUT_DATA_DIR` 或该目录下 `launcher.json` 的 `data_dir` 改到别处；卸载不删除数据。窗口自身的数据（Cookie、缓存）在默认位置下的 `window/`：macOS `~/Library/Application Support/VeloCut/window`，Windows `%APPDATA%\VeloCut\window`（漫游 `AppData`，不是 `%LOCALAPPDATA%`）。
- **随包内容**：Electron 窗口外壳、Python 3.13 与依赖（`requirements-desktop.txt`）、FFmpeg / FFprobe 9.1 静态构建（GPL）、16 首 CC0 / CC BY 配乐；第三方许可见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。NCS 曲目不可再分发，不在安装包内。
- **硬件编码**：macOS 用 VideoToolbox；Windows 依次试 NVENC / QSV / AMF，都不可用时回退 libx264。
- **与 VeloTrace 联动**：两个桌面版同时运行时，各自把地址写入共享登记目录（macOS `~/Library/Application Support/Velo/instances`，Windows `%LOCALAPPDATA%\Velo\instances`），对方经健康检查确认后直接连上，端口顺延也不用配置。显式设置的 `VELOTRACE_URL` 优先于登记。格式见 VeloTrace 仓库 `docs/integrate/velocut-bridge.md`。
- **新版提醒**：程序不自动更新。每次启动时查询本仓库 GitHub Releases，有更新的正式版本时提示并可打开下载页；**Help → Check for Updates…** 可随时手动检查。升级时下载新安装包，退出 VeloCut 后覆盖安装，数据目录保留。
- **应用间链接**：VeloCut 与 VeloTrace 之间的链接在对方程序的窗口中打开（URL scheme `velocut://` / `velotrace://`），对方未安装时回退到系统浏览器。
- **构建**：`python3 desktop/build.py --bgm-dir <配乐目录>`（需 `uv`、`npm`，npm 同时为窗口外壳安装 Electron；Windows 另需 Inno Setup）。CI 见 `.github/workflows/desktop-release.yml`：手动运行产出 artifact，推送 `v*` 标签时生成草稿 Release；配乐从本仓库 `bgm-v1` Release 的 `velocut-bgm-redistributable.zip` 下载。

## 环境基线与快速开始

### 基础运行环境

核心全流程（素材体检、风噪分析、接触表、`.gpx`/标准 `.fit` 解析、节拍检测、5 套内置 HUD 渲染、HDR 调色剪辑、EBU R128 混音、QA 与 Web 工作台）**仅依赖以下基础环境即可开箱运行**：

- **操作系统**：macOS（利用 `VideoToolbox` 硬件编解码与系统字体）
- **FFmpeg / FFprobe**：`ffmpeg` 与 `ffprobe`（项目基线版本 `8.1.2`）
- **Python 3**：需含 `numpy`、`scipy`、`Pillow`（PIL）
- **Node.js / npm**：仅在修改 `frontend/` 前端源码并重新构建 `web/` 时需要

### 1. 一键启动 VeloCut Web 工作台

```bash
./start_studio.sh
```

启动后在浏览器访问默认地址 `http://127.0.0.1:8765`。可通过环境变量覆盖监听地址与端口：

```bash
STUDIO_HOST=127.0.0.1 STUDIO_PORT=8765 ./start_studio.sh
```

### 2. 前端开发与构建（可选）

仅当需要二次开发 `frontend/` 界面时执行：

```bash
npm --prefix frontend install
npm --prefix frontend run dev      # 本地开发服务器
npm --prefix frontend run build    # TypeScript 校验并构建静态产物到 web/
```

### 3. 可选高阶 Python 依赖（隔离至 `.venv`）

如需启用完整厂商自定义 `.fit` 字段解析、`gopro-dashboard-overlay` 地图底图、高阶 `librosa` 检拍或本地 `faster-whisper` 口播自动字幕，请先确认用途后再安装到项目独立 `.venv`（禁止污染系统全局 Python，详见 [`requirements-optional.txt`](requirements-optional.txt)）：

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-optional.txt
```

`start_studio.sh` 会自动检测并使用 `.venv/bin/python`。

### 4. Antigravity 多智能体工作流调用

除 Web 端一键运行外，也可通过 Antigravity 原生 `run_workflow` 工具执行 [`workflows/cycling_vlog_workflow.py`](workflows/cycling_vlog_workflow.py)（参数定义见 [`workflows/workflow.json`](workflows/workflow.json)），按阶段严格跨越双闸门：

1. `stage="stage1_analyze_and_draft"`：只读体检 + 数据/视觉挑片 + 生成分镜单（停在 **闸门 1**）
2. `stage="stage2_preview_and_qa"`：节拍对齐 + HUD 双事件点校时校验 + `720p` 预览版与 6 帧 QA（停在 **闸门 2**）
3. `stage="stage3_final_and_publish"`：高码率终版 `final-vN.mp4` + 封面 + `publish_kit.md` + 可选 `.fcpxml`

---

## 混剪的六阶段执行流程（SOP）

```text
Phase 0 (只读体检 & FreeFrame 检测)
   │
   ▼
Phase 1 (数据 + 接触表双维挑片) ──▶ 【强制闸门 1：用户确认分镜单 shotlist】
                                         │
                                         ▼
Phase 2 (BGM 选型 & ±20ms 整帧拍点量化) ──▶ Phase 3 (1.0x 原速 / 通透 HDR / 先调色后叠 HUD / EBU R128 混音)
                                         │
                                         ▼
Phase 4 (720p preview-vN.mp4 + 6 帧 QA) ──▶ 【强制闸门 2：用户确认预览成片】
                                         │
                                         ▼
Phase 5 (高码率 final-vN.mp4 + 技术质检 + CC-BY 发布包 + PRODUCTION_LOG 交接)
```

---

## 项目目录结构

```text
velocut/
├── AGENTS.md                        # 工作区协作指南与硬性红线
├── REQUIREMENTS.md                  # 需求基线、技术选型决策与变更验收记录
├── WORKFLOW_SPEC.md                 # 环境基线、目录规范与六阶段 SOP
├── RESEARCH_GITHUB_TOOLS.md         # 开源工具调研记录
├── start_studio.sh                  # 一键启动 VeloCut Web 工作台（默认 127.0.0.1:8765）
├── studio_server.py                 # REST + SSE + HTTP Range 音视频后端服务
├── requirements-optional.txt        # 可选高阶 .venv 依赖说明
├── docs/
│   └── HUD_DESIGN_RESEARCH.md       # 骑行 HUD 生态调研与 5 套皮肤设计决策
├── .agents/skills/cycling-vlog-workflow/
│   └── SKILL.md                     # 项目级多智能体工作流 Skill
├── workflows/
│   ├── workflow.json                # Antigravity run_workflow 参数契约
│   └── cycling_vlog_workflow.py     # Antigravity 原生多智能体编排脚本
├── presets/                         # 跨期固化参数预设
│   ├── video_modes.json             # 六大视频创作模式预设
│   ├── color_grades.json            # 通透 HDR 调色预设（永久禁用假 ND）
│   ├── audio_profiles.json          # 抑风噪与 -14 LUFS 混音配置
│   ├── hud_safa_minimal.json        # VeloCut HUD 套件布局与配色参数
│   ├── hud_safa_minimal.xml         # gopro-dashboard-overlay 兼容极简布局
│   └── sample_telemetry.gpx         # 遥测与 HUD 联调样本
├── pipeline/                        # 标准化可复用 Python + FFmpeg 剪辑引擎
│   ├── config.py                    # 路径安全、只读保护与预设加载
│   ├── episode_store.py             # 期次状态、分镜与日志持久化
│   ├── inspector.py                 # 原片 ffprobe 体检、风噪分析与接触表
│   ├── telemetry.py                 # .gpx/.fit 解析与双事件点同步核验
│   ├── beat_sync.py                 # BGM 强拍/Drop 分析与整帧拍点量化
│   ├── hud_renderer.py              # 5 套 2x 超采样 HUD 渲染器与对比画廊
│   ├── renderer.py                  # HDR 调色、转场拼接与 EBU R128 混音
│   ├── qa_publish.py                # QA 抽帧、封面、CC-BY 发布包与缓存清理
│   ├── orchestrator.py              # 本地 5 智能体并发编排器与双闸门控制
│   ├── multicam.py                  # 团骑多机位 FFT 音频互相关同步
│   ├── route_intro.py               # 动态 GPS 轨迹开场与骑行总结尾卡
│   ├── vertical_export.py           # 9:16 竖屏高光派生引擎
│   └── voiceover.py                 # 口播 VAD 检测与可选 Whisper 字幕压制
├── frontend/                        # React 19 + React Flow + Tailwind 前端源码
├── web/                             # studio_server.py 托管的前端静态构建产物
├── assets/
│   └── bgm/                         # 16 首可商用 CC-BY / CC0 曲库、catalog.json 与 LICENSES.md
└── episodes/                        # 各期工作目录（00_raw 与大媒体导出由 .gitignore 忽略）
```

---

## 工程硬性红线

1. **原始素材绝对只读**：`00_raw/` 及外部 `raw_dir` 严禁移动、改名、覆盖或删除任何源文件；扫描时自动过滤 `.lrv` 预览代理文件。
2. **严格遵守双审批闸门**：未经用户确认 `shotlist` 分镜单（闸门 1），不得批量剪辑渲染；未经用户确认 `preview-vN.mp4` 预览版（闸门 2），不得渲染高清终版。
3. **视觉与节奏红线**：永久禁用后期模拟假 ND 运动模糊（`tmix`/径向模糊等）与无缓动阶跃突加速；默认全片 `1.0x` 原速实拍质感。
4. **HUD 校时与合成顺序**：叠加 HUD 前必须抽取 ≥2 个视觉物理事件点（起步加速、刹停归零等）核实 `offset_sec` 并落盘；严格遵循“先 HDR 调色、后叠透明 HUD 层”。
5. **版本递增、环境隔离与版权合规**：所有预览/成片一律采用 `-v1`、`-v2` 递增命名，绝不覆盖历史版本；可选依赖统一装入 `.venv`；BGM 须使用用户自有或已登记许可的免版权曲目（见 [`assets/bgm/LICENSES.md`](assets/bgm/LICENSES.md)）。

---

## 文档索引

- 需求基线与技术决策：[`REQUIREMENTS.md`](REQUIREMENTS.md)
- [工作流模板、派生与爬坡方案及合成验证记录](docs/WORKFLOWS_DERIVE_CLIMB.md)
- 六阶段标准执行规范：[`WORKFLOW_SPEC.md`](WORKFLOW_SPEC.md)
- 工作区协作规则：[`AGENTS.md`](AGENTS.md)
- HUD 调研与 5 套皮肤设计：[`docs/HUD_DESIGN_RESEARCH.md`](docs/HUD_DESIGN_RESEARCH.md)
- 开源工具调研记录：[`RESEARCH_GITHUB_TOOLS.md`](RESEARCH_GITHUB_TOOLS.md)
- BGM 曲库与许可清单：[`assets/bgm/LICENSES.md`](assets/bgm/LICENSES.md)
- 多智能体 Skill 说明：[`.agents/skills/cycling-vlog-workflow/SKILL.md`](.agents/skills/cycling-vlog-workflow/SKILL.md)
