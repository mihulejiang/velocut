# 横屏骑行 Vlog 标准执行规范（SOP）

- **制定日期**：2026-11-22
- **适用对象**：Insta360 GO Ultra 横屏（`16:9`）骑行素材 + `.fit`/`.gpx` 骑行数据
- **配套基线**：[REQUIREMENTS.md](REQUIREMENTS.md)

---

## 一、本机环境基线（2026-11-22 实测）

### 1.1 已就绪工具与能力
- **FFmpeg / FFprobe**：`ffmpeg 8.1.2`（`/opt/homebrew/bin/ffmpeg`、`/opt/homebrew/bin/ffprobe`）
  - 硬件加速编码器：`h264_videotoolbox`、`hevc_videotoolbox`、`prores_videotoolbox`
  - 核心可用滤镜：`xfade`、`lut3d`、`minterpolate`、`tblend`、`zoompan`、`loudnorm`、`sidechaincompress`
- **Python**：`Python 3.9.6`（`/usr/bin/python3`）
  - 已内置/可用库：`numpy`、`scipy`、`PIL`（Pillow），标准库 `xml.etree.ElementTree` 可直接解析 `.gpx`
- **Node.js**：`node` / `npm`（`/usr/local/bin/node`），备用于 HTML/Canvas/Remotion 生成高质感机能风片头或 HUD 透明视频层
- **桌面参考**：`Insta360 Studio 6.0.6`（`/Applications/Insta360 Studio.app`），仅在 FreeFrame 模式选择原厂导出时由用户调用

### 1.2 按需补充依赖（当前未安装）
> 规则：用到以下依赖时，**先向用户说明用途并取得同意，统一安装到工作区独立 `.venv` 虚拟环境**，禁止污染系统全局 Python 环境；未用到不预装。
- **HUD 仪表盘首选引擎**：`gopro-dashboard-overlay`（开源 Python CLI，通用支持 `.mp4` + `.fit`/`.gpx` 生成极简透明 HUD 叠层）
- `.fit` 二进制解析：`fitparse` 或 `garmin-fit-sdk`
- 进阶音乐鼓点/节拍分析：`librosa`
- 画面运动强度与自定义视觉特效：`opencv-python`
- FreeFrame 纯 CLI 防抖（仅在需要且用户选 CLI 方案时）：`gyroflow`

---

## 二、标准目录结构与文件管理规范

每期骑行 Vlog 在 `episodes/` 下独立建目录；公共预设统一沉淀在 `assets/`（按需创建，不预建空目录）：

```text
velocut/
├── AGENTS.md
├── REQUIREMENTS.md
├── WORKFLOW_SPEC.md
├── RESEARCH_GITHUB_TOOLS.md
├── start_studio.sh                  # 一键启动本地 VeloCut Web 工作台（默认 127.0.0.1:8765）
├── studio_server.py                 # 本地 REST + SSE + HTTP Range 音视频流后端服务
├── requirements-optional.txt        # 可选高阶 .venv 依赖说明（fitparse / gopro-overlay / librosa / faster-whisper）
├── .agents/skills/cycling-vlog-workflow/
│   └── SKILL.md                     # 项目级多智能体工作流 Skill
├── workflows/
│   ├── workflow.json                # Antigravity run_workflow 参数契约
│   └── cycling_vlog_workflow.py     # Antigravity 原生多智能体编排脚本
├── presets/                         # 跨期固化参数预设
│   ├── color_grades.json            # 通透 HDR 调色预设（永久禁用假 ND）
│   ├── audio_profiles.json          # 风噪抑噪与 EBU R128 混音配置
│   ├── hud_safa_minimal.json        # 内置 SAFA 极简透明 HUD 布局配置
│   ├── hud_safa_minimal.xml         # gopro-dashboard-overlay 兼容极简布局
│   └── sample_telemetry.gpx         # 遥测与 HUD 预览联调样本
├── pipeline/                        # 标准化可复用 Python + FFmpeg 剪辑引擎
│   ├── config.py / episode_store.py / inspector.py / telemetry.py
│   ├── beat_sync.py / hud_renderer.py / renderer.py / qa_publish.py
│   └── orchestrator.py              # 本地 5 智能体并发编排器 + 双闸门控制
├── frontend/                        # React 19 + React Flow + Tailwind + WaveSurfer 前端源码（`npm --prefix frontend run build` 输出至 `web/`）
├── web/                             # 本地 Web 工作台静态构建产物（由 studio_server.py 托管）
├── assets/                          # 跨期复用资产（按需创建）
│   ├── luts/                        # 确认使用的 .cube 调色 LUT
│   ├── bgm/                         # 已确认版权合规的音乐、LICENSES.md 与 catalog.json
│   ├── sfx/                         # 破风 Whoosh、Riser、Bass Hit 等音效
│   └── fonts/                       # 片头标题与 HUD 专用字体
└── episodes/
    └── <YYYY-MM-DD_路线或主题>/
        ├── 00_raw/                  # 【严格只读】可选本地素材隔离区（也支持直接引用外部只读 raw_dir 避免拷贝数 GB 原片）
        │   ├── video/               # 原始 .mp4（自动跳过 .lrv 代理文件）
        │   ├── telemetry/           # .fit / .gpx 码表轨迹文件
        │   └── audio/               # 独立录音（如有）
        ├── 01_analysis/             # 盘点与挑片分析产物（含 episode_state.json / hud_sync_verified.json / workflow_runs.json）
        │   ├── media_inventory.json
        │   ├── activity_metrics.json
        │   ├── telemetry_summary.json
        │   ├── contact_sheets/      # 带文件名与精确时间码的缩略图网格
        │   ├── shotlist_active.md   # 供用户审批的可读分镜单
        │   ├── shotlist_active.json # 供脚本驱动的结构化分镜表
        │   └── beats.json           # BGM 强拍/重拍时间戳
        ├── 02_work/                 # 中间产物（防抖、HUD 透明层、切片、抽帧 QA，终版确认后可按清单安全清理）
        │   ├── stabilized/
        │   ├── hud_overlay/
        │   ├── hud_sync_check/
        │   └── qa_<version>/
        ├── 03_export/               # 成片交付区
        │   ├── preview-v1.mp4       # 快速预览版
        │   ├── final-v1.mp4         # 高清终版
        │   ├── publish_kit.md       # 自动生成的发布文案（CC-BY 署名 + 章节时间戳）与 covers/ 封面图
        │   └── timeline-v1.fcpxml   # 可选：NLE 二次精修工程文件
        └── PRODUCTION_LOG.md        # 当期参数、HUD 同步校验值、版本与验收记录
```

### 文件安全、版本命名与缓存清理规则
1. **`00_raw/` 与外部 `raw_dir` 绝对只读**：支持将原片直接留在外部只读目录 `raw_dir`（免复制占空间）或放于 `00_raw/video/`，严禁移动、改名、覆盖或删除任何源文件；自动扫描一律跳过 `.lrv` 低清预览文件。
2. **版本只增不覆**：所有剪辑试版、预览、终版与另存副本一律采用 `-v1`、`-v2`、`-v3` 递增命名；**绝不覆盖用户已评价或已选定的历史版本**。
3. **中间缓存安全清理**：终版确认验收后，可通过 Web 端或 `qa_publish.plan_work_cleanup()` 盘点 `02_work/` 中历史旧版切片并经二次确认后清理释放磁盘，绝不触碰原片、`01_analysis/`、`03_export/` 与 `PRODUCTION_LOG.md`。

---

## Web 工作流选择与审批对象

`GET /api/workflows` 返回两种期次模板的节点、连线、阶段顺序和审批对象。旧期次缺少 `workflow` 时按 `montage` 读取，无须迁移。下文五个智能体和六阶段 SOP 描述混剪。爬坡挑战使用同一套体检、渲染、QA 与双闸门，按以下步骤替换挑片与配乐编排。成片派生可从两种期次进入。

### 爬坡挑战（`climb`）

1. 原片须有拍摄时间，遥测须含时间、距离或可推导距离的轨迹、海拔。在「体检与校时」关联并分析本期遥测。至少选择两个不同时间的可辨认画面事件，核对前后速度、帧图与 `offset_sec`，保存 `01_analysis/hud_sync_verified.json`。自动估算只作参考。换原片或遥测后须重新体检与校时。
2. 「选赛段」沿用陡坡检测（坡度 ≥4%、速度 ≥6 km/h、持续 ≥8 秒）。相邻候选间隔 ≤10 秒且间隔净下降 ≤3 米时合并。手动范围以遥测起点为 0。按拍摄时间和偏移裁到区间，重叠部分优先先拍片段，剔除后重算。覆盖率是保留片段时间并集长度除以赛段总时长，未拍区间不补帧。
3. 保存生成 `01_analysis/shotlist_active.json` 和 `shotlist_active.md`。**闸门 1** 审核名称、起止、统计、覆盖率、片段顺序与配乐。修改范围或剔除项须从选段抽屉重新保存，清除本次两道放行状态。时间线只用于检查。可选曲库内有许可记录的曲目低音量铺底，基准为 −18 dB，默认无配乐。
4. 按原速硬切、调色并叠加赛段 HUD。里程进度基于赛段内累计距离，剖面断点和切镜时的跳进保留拍摄空档。成绩卡占片尾 3.5 秒，用时、距离、累计爬升、均坡、均速、VAM 按完整区间计算。均坡用净高差除以里程，VAM 用累计爬升米数除以小时数。平均心率和功率只使用区间内有效采样，没有数据就省略对应读数。
5. QA 后的 **闸门 2** 只接受本次选段对应的预览文件。预览通过后确认渲染终版。预览和终版均沿用下文 Phase 4–5 的版本与质检规则。

### 成片派生

1. 来源依次取选定终版、当前获批预览。只截取该成片及其已批分镜对应的窗口，不回到原片选镜，不增加审批闸门。新导出版本保留分镜和配乐节拍快照。无快照的历史版本只能复用当期已批分镜，需核对是否对应原版本。
2. 在「派生」选择全部、某一类或指定退回项。四类任务可并行。竖屏默认 `cinema_blur`、`crop_fill` 各一条，支持 1–6 条、10–60 秒，最长取可用成片范围。预告首尾以检拍数据量化到帧，包含高潮，时长 12–18 秒并淡出。无可用拍点时按高光窗口截取，标明「未对拍」。不足 12 秒或拍点无法满足范围时报告该项失败。封面取三个候选帧。文案沿用成片的曲目身份和许可，缺少许可时须核实后再发布。
3. `03_export/derivatives/` 下各类文件分别按 `-vN` 编号。审批记录含来源、版本与意见。通过项复制进 `approved-<来源文件主名>/`，退回或失败项可按原参数单独重跑，意见单独记录，同参数可能生成相同内容。重选终版时旧项标为「基于旧成片」，不删除历史文件。访达仅显示当前来源的通过项。此流程不向外部平台发布。

## 二之补充、混剪的五大专业智能体分工与协作机制

| 智能体 | 阶段 | 并发/串行策略 | 核心输出与闸门 |
| :--- | :--- | :--- | :--- |
| **MediaTelemetryInspector** | Phase 0 | 与 MusicBeatArchitect 并发 | `media_inventory.json`、`activity_metrics.json`、`contact_sheets/`、`telemetry_summary.json` |
| **VisualDirector** | Phase 1 | 体检汇合后串行 | `shotlist_active.json` / `.md` → **触发闸门 1 暂停** |
| **MusicBeatArchitect** | Phase 2 | 预分析并发 + 闸门前整帧量化 | `beats.json`、拍点误差 `≤ ±20ms` 量化分镜 |
| **RenderHudEngineer** | Phase 3–5 | 闸门批准后执行 | 双事件点同步校验、SAFA HUD 叠层、HDR 调色与混音、`preview-vN.mp4` / `final-vN.mp4` |
| **QualityAssuranceReviewer** | Phase 4–5 | 渲染完成后自动触发 | `ffprobe` + EBU R128 响度 + 6 帧 QA → **触发闸门 2 暂停**；终版阶段追加 `publish_kit.md` + 封面 + `.fcpxml` |

---

## 三、六阶段执行 SOP 与强制审批闸门

### Phase 0：素材入库与技术体检（只读）
1. **视频体检**：运行 `ffprobe` 扫描 `00_raw/video/` 全部 `.mp4`（跳过 `.lrv`），提取编码、分辨率、帧率、`pix_fmt`、色彩空间、音频流参数、时长与 `creation_time`，写入 `01_analysis/media_inventory.json`。
2. **模式判定**：检查画面比例与编码元数据，确认是**机内防抖普通视频**还是 **FreeFrame 未固化视频**。若检测到 FreeFrame，**暂停后续剪辑并提示用户二选一**：Gyroflow CLI 批量防抖裁切，或 Insta360 Studio 批量导出。
3. **曝光与光比核查**：抽帧观察原片快门、高光与暗部光比特征，仅用于指导 Phase 3 通透 HDR 调色（不再做任何后期模拟 ND 模糊）。
4. **骑行数据体检**：解析 `00_raw/telemetry/` 下的 `.fit`/`.gpx`，输出总里程、极速、累计爬升、最大坡度、起止时间范围至 `telemetry_summary.json`。
5. **初步时间对齐**：比对视频 `creation_time` 与轨迹时间戳，标出时区偏差（如相机本地时间 vs FIT UTC 时间）或明显时钟漂移风险。

### Phase 1：数据 + 视觉双维挑高光
1. **数据初筛**：从 `.fit`/`.gpx` 自动标记候选高光区间——极速冲刺、陡坡爬坡、高速连续下坡、功率/心率峰值段。
2. **视觉抽帧看片**：对原片抽帧生成带**文件名 + 精确时间码**的缩略图接触表（`contact_sheets/`），结合多模态看片识别压弯、摇车、超车/跟拍、视野开阔风景、人文互动等亮点，主动剔除手挡镜头、静止等待、严重过曝或虚焦废片。
3. **【强制闸门 1：分镜单审批】**
   - 生成 `01_analysis/shotlist.md` 与 `shotlist.json`，逐条写明：编号、源文件名、入出点（`start`–`end`）、成片时长、画面内容、对应骑行数据、拟用变速/转场/HUD 开关、预计总时长。
   - **必须经用户确认或调整分镜单后，才能进入 BGM 对齐与渲染阶段。**

### Phase 2：BGM 选型与节拍对齐
1. **推荐与合规确认**：结合当期路线节奏（高速飙车/山路爬坡/休闲风景），给出 2–3 套曲风与 BPM 建议；使用用户提供的本地音乐或明确许可的无版权曲目，并在 `PRODUCTION_LOG.md` 登记曲目来源与授权信息（严禁抓取未授权商业音频）。
2. **节拍提取**：分析选定 BGM 的波形包络与强拍/重拍时间点（导出至 `01_analysis/beats.json`），将主镜头切点与 Speed Ramp 变速点对齐鼓点，**目标对齐误差控制在 `±50ms` 以内**。

### Phase 3：视觉、特效、转场、HUD 与混音规范
1. **统一时间基与编码前置处理**：
   - 画幅锁定横屏 `16:9`，分辨率与帧率对齐源片主体规格（不盲目升采样或跨帧率硬拼）。
   - 多片段进入 `concat` / `xfade` 前必须统一为一致的 `fps`、`timebase`、`sar=1:1`、`pix_fmt` 与 `48kHz stereo` 音频格式，杜绝多片段串联后音画逐渐漂移。
2. **节奏与变速（默认全原速 `1.0x`）**：
   - 默认全片采用 **`1.0x` 原速实时骑行**，严禁无缓动曲线的阶跃硬切加速（防止单帧突跳快进感）。
   - 仅在用户明确要求时才可考虑平滑缓动变速；仍禁止对 `30fps` 及以下源片强行光流/插帧拉慢导致果冻伪影。
3. **转场与特效（克制电影感，拒绝复杂特效）**：
   - **节奏分配**：**`≥85%` 干净踩点硬切 + `≤15%` 轻度自然衔接**（极克制的短促叠化或淡入淡出，单次转场时长 `0.15s–0.3s`）。
   - **明确禁用**：RGB 色散、故障风（Glitch）、花哨 3D/综艺转场与频繁刺眼闪白，保持画面高级感与速度沉浸感。
4. **高动态通透 HDR 调色规范（严禁后期假 ND 模糊）**：
   - **彻底禁用后期数字 ND 模拟**：禁止使用 `tmix`、径向缩放模糊或帧混合人为制造运动模糊，保持原片物理快门的真实清晰质感（真实动态模糊只依赖前期物理 ND 镜片）。
   - **HDR 通透调色流程**：正确处理 `yuvj420p` 全范围至 `bt709` 后，通过主曲线提亮暗部细节并锚定深黑、保留高光闪耀通透、`vibrance` 选择性增艳、大半径 `unsharp` 局部微反差（Clarity）与 `cas` 自适应微锐化，呈现高动态对比与立体通透感；若应用 `.cube` 3D LUT（`lut3d`），须抽帧核查肤色与天空不过度偏色或断层。
5. **骑行 HUD 仪表盘与硬性时间同步验收**：
   - **视觉风格**：采用 **SAFA Brian 极简电影风**（极简排版、半透明无杂乱框线、高可读性、固定置于底部安全区，不遮挡路面与前车关键视野）；支持按分镜局部开关（如纯风景空镜隐藏 HUD）；**严格执行“先 HDR 调色，后叠透明 HUD 层”顺序**，避免曲线/锐化污染仪表盘文字边缘。
   - **渲染引擎优先级**：内置零依赖 **`pipeline/hud_renderer.py`**（搭配 `presets/hud_safa_minimal.json`，开箱即用）；若需复杂地图底图样式，可按需在 `.venv` 安装 **`gopro-dashboard-overlay`**（搭配 `presets/hud_safa_minimal.xml`）或备选 **`Remotion`** / **`OVRLEY`**。
   - **硬性时间同步验收（红线）**：在全片渲染前，**必须从素材中抽取 ≥2 个肉眼可辨的物理事件点**（如静止起步瞬间、等红灯刹停归零瞬间、急弯大幅减速点），实测视频画面时刻与 `.fit`/`.gpx` 数据曲线的时间偏移量 `offset_sec`，记录到 `01_analysis/hud_sync_verified.json` 与 `PRODUCTION_LOG.md` 并人工/看图核验吻合后再叠层。
6. **音效、混音与可选口播字幕**：
   - 突出骑行现场质感原声（低切滤除杂乱低频风噪，保留破风声、棘轮声、胎噪、变速清脆声与人声口播）并与 BGM 自然融合（参数固化于 `presets/audio_profiles.json`）。
   - **克制过渡音**：不高频堆砌夸张 `Whoosh`、`Riser`、`Bass Hit`，保持简洁自然的声音氛围。
   - 混音统一执行 EBU R128 响度规范（两遍 `loudnorm`，目标约 `-14 LUFS`，真峰值 `≤ -1.0 dBTP`）；出现人声或重要现场原声时自动压低 BGM（`-5dB` 至 `-10.5dB`）。
   - **口播字幕（按需触发）**：仅当片段包含人声口播（`audio_group="voiceover"`）时启用；经用户同意后在 `.venv` 安装 `faster-whisper` 生成 `.srt` 并以极简无衬线底栏样式压制，无口播片段不强行加花字。
   - **混帧率与多机位兜底**：若同批原片含多种帧率（如 `60fps` 与 `30fps` 混拍），统一以主体帧率或最低整数公约帧率（优先 `30fps`/`24fps`）输出，高帧率片段整数抽帧，严禁低帧率强行插帧升频。

### Phase 4：快速预览与按点迭代
1. 使用 `h264_videotoolbox` 硬件加速快速生成 `720p` 预览成片 `03_export/preview-v1.mp4`（附带时间码或分镜简报），并同步说明本版关键参数（BGM、HDR 调色参数及按需 HUD 偏移值）。
2. **【强制闸门 2：预览验收】**
   - 请用户审看预览版并按**具体时间段（如 `00:24–00:31`）**提出修改意见；每次调整另存为 `preview-v2.mp4`、`preview-v3.mp4`，直至节奏、HDR 调色与整体观感完全认可。

### Phase 5：高清终版交付与可选 NLE 出口
1. **终版渲染**：按用户最终确认的预览版本参数，使用 `hevc_videotoolbox` 或 `h264_videotoolbox` 高码率直出 `03_export/final-vN.mp4` 作为默认主交付；`03_export/timeline-vN.fcpxml` 仅在用户明确需要进 DaVinci Resolve 等软件做二次外部精修时按需导出。
2. **终版技术质检（交付前必跑）**：
   - 运行 `ffprobe` 验证音视频流完整、分辨率/帧率/时长与目标一致、码率正常。
   - 抽取片头、HUD 同步检查帧、关键转场前后帧与片尾截图查验，确认无黑帧、无音画错位、无文字裁切。
3. **落盘交接**：更新当期 `PRODUCTION_LOG.md`，明确分别记录**“技术质检结果”**与**“用户验收结论”**（不把技术导出成功混同于用户最终验收）。

---

## 四、关键红线与防坑清单

1. **原始素材零修改**：`00_raw/` 严格只读；遇到 `.lrv` 自动过滤不混入剪辑列表。
2. **禁止跳过两大闸门**：未批分镜单（闸门 1）不批量渲染；未审预览版（闸门 2）不直接出终版。
3. **HUD 绝不盲对齐**：严禁仅凭文件 `creation_time` 直接硬套 `.fit`/`.gpx`（极易因相机未校时或 UTC/本地时区差出现几秒到数小时偏移），必须通过 ≥2 个物理动作事件帧校准 `offset_sec`。
4. **多片段防漂移**：转场与变速拼接前必须统一 `fps`、`timebase`、`sar` 与音频采样率，防止越往后音画越不同步。
5. **严禁覆盖已选版本与污染环境**：新版本只递增 `-vN`；新增 Python/CLI 依赖先告知用途并装入工作区 `.venv`。
6. **版权合规**：BGM 与商用音效须使用用户自有音频或核验过可用许可的免版权素材，并留存曲目与来源记录。
