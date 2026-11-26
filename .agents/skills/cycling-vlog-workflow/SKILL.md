---
name: cycling-vlog-workflow
description: >-
  Use this skill when producing, editing, inspecting, aligning telemetry/HUD,
  rendering, QA-checking, deriving 9:16 vertical highlights, or publishing an
  Insta360 GO Ultra cycling Vlog episode in this workspace, or when launching
  the local VeloCut v2 web workbench and multi-agent workflow.
---

# VeloCut v2 多智能体骑行 Vlog 剪辑工作流

本 Skill 将工作区的六阶段骑行 Vlog 剪辑规范（[WORKFLOW_SPEC.md](../../../WORKFLOW_SPEC.md)）沉淀为可复用的 **VeloCut v2 标准化引擎 + Web 可视化工作台 + 多智能体编排流程**，覆盖 **6 大骑行视频模式、5 套电影/赛事级 HUD 皮肤 + 外部透明 HUD `.mov` 导入、增量分段缓存与 9:16 竖屏高光一键派生**。

## 核心资产与入口

- **本地 Web 工作台**：运行 `./start_studio.sh`（默认 `http://127.0.0.1:8765`），提供 6 模式切换、多智能体 DAG 进度监控与任务取消、接触表大图看片、分镜单可视编辑、BGM 曲库试听与高潮撞 Drop 锁定、HUD 5 皮肤画廊预览 / 外部透明 `.mov` 配置与双事件点同步校准、增量缓存状态、9:16 竖屏一键派生、QA 6 帧检查与 CC-BY 发布包导出。
- **标准化流水线引擎**：`pipeline/`（`config.py`、`episode_store.py`、`inspector.py`、`telemetry.py`、`beat_sync.py`、`voiceover.py`、`multicam.py`、`route_intro.py`、`hud_renderer.py`、`renderer.py`、`vertical_export.py`、`qa_publish.py`、`orchestrator.py`）。
- **固化参数预设**：`presets/video_modes.json`（6 大视频模式）、`presets/color_grades.json`（通透 HDR、零假 ND）、`presets/audio_profiles.json`（抑风噪 + `-14 LUFS`）、`presets/hud_safa_minimal.json` & `.xml`（HUD 字体与安全区基准）。
- **Antigravity 原生工作流（v2.0.0）**：使用 `run_workflow` 工具调用 `workflows/cycling_vlog_workflow.py`（参数 Schema 见 `workflows/workflow.json`）。

## 6 大骑行视频模式（`video_mode`）

| 模式 ID | 名称 | 画幅 / 默认时长 | 默认 HUD 皮肤 | 核心策略与专属引擎 |
| :--- | :--- | :--- | :--- | :--- |
| `safa_cinema` | SAFA 电影高光 | 16:9 · 90s | `safa_minimal`（默认关） | 四幕电影速度感、全 `1.0x` 原速、≥85% 强拍硬切 + 高潮撞 Drop、通透 HDR |
| `kom_descent` | 山路放坡 / KOM 竞速沉浸 | 16:9 · 180s | `velon_peloton`（默认开） | 长镜头连贯压弯/爬坡（12–45s）、真实破风与棘轮原声主导（BGM `-12.5 dB` 铺底或关闭） |
| `voiceover_guide` | 口播骑行日记 / 路线攻略 | 16:9 · 150s | `safa_minimal`（默认关） | `pipeline/voiceover.py` 零依赖人声 VAD 切段、人声段强闪避 BGM、时间线映射 SRT 电影字幕压制 + 片尾账单卡 |
| `vertical_sprint` | 竖屏 9:16 高燃短切 | 9:16 · 25s | `vertical_pill`（默认关） | 2.4–4.8s 高密度强拍快切、BGM Drop 前 2 拍切入、支持 `cinema_blur` / `crop_fill` 双版式 |
| `group_multicam` | 团骑多机位混剪 | 16:9 · 120s | `norcal_crit`（默认关） | `pipeline/multicam.py` 机位归类（主视/尾座/跟拍/无人机）+ FFT 音频互相关 `offset_sec` 同步与强拍交替切镜 |
| `touring_story` | 长途骑游 / 年度混剪 | 16:9 · 160s | `safa_minimal`（默认开） | `pipeline/route_intro.py` 4s 动态 GPS 轨迹生长开场 + 晨→午→暮分幕叙事 + 3.2s 片尾数据账单卡 |

## 5 套内置 HUD 皮肤 + 外部透明 HUD `.mov`

- **5 套纯 PIL 2x 超采样 + 3 秒滑动平滑内置皮肤**（`pipeline/hud_renderer.py`，零额外依赖）：
  1. `safa_minimal` — **SAFA 极简电影底栏**：无边框底部暗角 + 超大凝体速度 + 橙色发光 GPS 轨迹。
  2. `velon_peloton` — **环法 / Velon 职业赛事条**（兼容旧别名 `kom_race`）：磨砂播报长条、功率 W/kg、心率区间与彩色坡度海拔剖面。
  3. `norcal_crit` — **NorCal 绕圈赛数据舱**：左下战术数据卡 + Z1–Z7 七段功率条 + 右下高反差绕圈轨迹。
  4. `alpine_arc` — **F1 / MotoGP 极速放坡弧形表**：2x 抗锯齿 240° 速度弧 + 实时坡度倾角线 + 下坡落差剖面。
  5. `vertical_pill` — **9:16 竖屏悬浮磨砂胶囊**：避开抖音/小红书/Reels 文案交互区的安全悬浮条与迷你路线缩影。
- **外部透明 HUD `.mov` 导入（`custom_hud_mov`）**：支持导入 Telemetry Overlay / DashWare / GoPro / `gopro-overlay` 导出的带 Alpha 通道透明视频（ProRes 4444 / `qtrle` / PNG `.mov`）。渲染阶段严格遵循「先 HDR 调色，后叠透明 HUD」的合成顺序。

## 增量分段缓存与 9:16 竖屏派生

- **增量分段缓存（`02_work/segment_cache/`）**：`pipeline/renderer.py` 默认开启 `use_cache=True`，对每段镜头按源文件元信息（路径/体积/mtime）、起止帧、输出分辨率、HDR 滤镜链、音轨参数与编码器计算 SHA-256 指纹；仅调整局部镜头、BGM 或 HUD 时直接复用未变更切片，并在日志与接口中回报命中率（`cache_stats`）。
- **9:16 竖屏高光派生（`pipeline/vertical_export.py`）**：可对任意横屏期次一键派生 `1080x1920` 竖屏版本（严格递增命名 `vertical-vN.mp4`），智能精选 4–6 镜高光、从 BGM Drop 前 2 拍切入并执行两遍 EBU R128 响度归一；提供两种构图：
  - `cinema_blur`（默认）：居中完整保留 16:9 公路超广角主画面（绝不对主画面施加模糊），上下配同源柔焦氛围底与避开底部 18% 交互遮挡区的极简标题/数据签。
  - `crop_fill`：先 HDR 调色再中心满屏 9:16 竖裁直出。

## 五大专业智能体与双审批闸门

| 智能体角色 | 对应模块 | 核心职责 |
| :--- | :--- | :--- |
| `MediaTelemetryInspector` | `inspector.py`, `telemetry.py`, `voiceover.py`, `multicam.py` | 原片只读 `ffprobe` 体检、FreeFrame 检测、风噪/动态窗口、接触表、`.fit`/`.gpx` 遥测、口播 VAD 与多机位 FFT 同步 |
| `VisualDirector` | `inspector.py`, `episode_store.py` | 结合多模态接触表看片与专项指标，按所选 `video_mode` 编排全 `1.0x` 原速分镜单（输出至闸门 1） |
| `MusicBeatArchitect` | `beat_sync.py` | 匹配 `assets/bgm` 合规曲库、检测主拍/Drop 能量结构、整帧拍点量化（含高潮撞 Drop 锁定与源片尾边界保护） |
| `RenderHudEngineer` | `hud_renderer.py`, `route_intro.py`, `renderer.py`, `vertical_export.py` | 双事件点 HUD 校时核验、5 皮肤或外部透明 HUD 叠层、轨迹开场/账单片尾/SRT 字幕、增量缓存 HDR 渲染与 9:16 派生 |
| `QualityAssuranceReviewer` | `qa_publish.py` | `ffprobe` + 响度复核（`-14 LUFS`, 严格 `<= -1.0 dBTP`）+ 6 帧多模态抽检 + 封面/CC-BY 发布包 + `.fcpxml` + `PRODUCTION_LOG.md` |

## `run_workflow` v2 参数参考（`workflows/workflow.json`）

| 参数 | 类型 / 可选值 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `episode_name` | `string`（必填） | — | 期次目录名（如 `2026-11-28_山路拉练`） |
| `stage` | `stage1_analyze_and_draft` \| `stage2_preview_and_qa` \| `stage3_final_and_publish` \| `vertical_highlight` | `stage1_analyze_and_draft` | 分阶段执行以严格遵守两大审批闸门或派生竖屏高光 |
| `raw_dir` | `string` | 期次配置 | 原始素材只读目录绝对路径 |
| `telemetry_file` | `string` | `""` | `.fit` 或 `.gpx` 骑行码表文件路径 |
| `video_mode` | `safa_cinema` \| `kom_descent` \| `voiceover_guide` \| `vertical_sprint` \| `group_multicam` \| `touring_story` | `safa_cinema` | 6 大骑行视频模式 |
| `use_hud` | `boolean` | `false` | 是否叠加骑行 HUD |
| `hud_style` | `safa_minimal` \| `velon_peloton` \| `norcal_crit` \| `alpine_arc` \| `vertical_pill` | `safa_minimal` | 5 套内置 HUD 皮肤 |
| `custom_hud_mov` | `string` | `""` | 外部预渲染带 Alpha 透明 HUD `.mov` 路径 |
| `vertical_layout` | `cinema_blur` \| `crop_fill` | `cinema_blur` | `vertical_highlight` 阶段构图版式 |
| `target_duration_sec` | `number` | `90` | 目标成片时长（秒） |
| `bgm_filename` | `string` | 自动推荐 | `assets/bgm/` 中的合规曲目文件名 |
| `color_preset` | `string` | `safa_hdr_daylight` | `presets/color_grades.json` 中的 HDR 预设 |
| `disable_bgm` | `boolean` | `false` | 禁用 BGM，保留纯环境原声 |
| `enable_route_intro` | `boolean` | `false`（按模式默认） | 是否生成 4s 动态 GPS 轨迹生长开场 |
| `enable_summary_outro` | `boolean` | `false`（按模式默认） | 是否生成 3.2s 片尾数据总结账单卡 |
| `burn_subtitles` | `boolean` | `false`（按模式默认） | 是否压制时间线对齐的极简电影 SRT 字幕 |
| `lock_climax_to_drop` | `boolean` | `true` | 是否将高潮镜头入点锁定撞击 BGM 主 Drop |

## 执行步骤

1. **阶段 1（体检与分镜草案 → 闸门 1）**：
   - 对话内多智能体：用 `run_workflow` 执行 `workflows/cycling_vlog_workflow.py`，传参 `stage="stage1_analyze_and_draft"`、`episode_name`、`video_mode`、`raw_dir`（及可选 `telemetry_file`、`use_hud`、`hud_style`、`custom_hud_mov`）。
   - Web 端：在 `http://127.0.0.1:8765` 新建或切换期次、选定 6 大模式，点击「自动跑至下一闸门」。
   - **强制闸门 1**：未经用户批准 `shotlist`，严禁进入预览或竖屏渲染。
2. **阶段 2（HUD 校时、720p 增量缓存预览与 QA → 闸门 2）**：
   - 若启用内置 HUD，先通过 ≥2 个视觉物理事件点（起步加速/刹停归零）执行 `verify_hud_sync_events` 核实 `offset_sec`。
   - 传入 `stage="stage2_preview_and_qa"` 输出递增版本 `preview-vN.mp4` 及 6 张 QA 截图。
   - **强制闸门 2**：未经用户确认预览版，严禁渲染高清终版。
3. **阶段 3（高清终版渲染、QA 与发布包）**：
   - 传入 `stage="stage3_final_and_publish"` 输出 `final-vN.mp4`、封面图、含 CC-BY 署名的 `publish_kit.md` 及可选 `timeline-vN.fcpxml`。
   - 终版交由用户最终确认后，可通过 Web 端或 `plan_work_cleanup` 安全清理 `02_work/` 旧版中间切片。
4. **可选衍生（9:16 竖屏高光切片）**：
   - 传入 `stage="vertical_highlight"`（配 `vertical_layout="cinema_blur"` 或 `"crop_fill"`），或在 Web 端点击「一键派生 9:16 竖屏」，输出递增版本 `vertical-vN.mp4` 并完成 6 帧安全区 + 响度 QA。

## 不可违背的红线

- `raw_dir` / `00_raw/` 绝对只读，自动过滤 `.lrv`。
- 永久禁用后期模拟假 ND 运动模糊（`tmix`/`tblend`/`minterpolate`/`zoompan`/`boxblur`/`gblur`/`avgblur` 严禁用于主画面）与阶跃突加速；全片锁定 `1.0x` 原速。
- 严格递增 `-vN` 版本号（`preview-vN` / `final-vN` / `vertical-vN`），绝不覆盖用户已审看或选定的历史版本。
- `use_hud=true` 时先调色、再叠透明 HUD 层（内置 5 皮肤必须完成 ≥2 事件点 `offset_sec` 核验）。
- QA 响度硬指标：综合响度 `-14.0 ± 2.0 LUFS`，真峰值严格 `<= -1.0 dBTP`。
