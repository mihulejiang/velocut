---
name: cycling-vlog-workflow
description: >-
  Use this skill when producing, editing, inspecting, aligning telemetry/HUD,
  rendering, QA-checking, or publishing an Insta360 GO Ultra 16:9 SAFA-style
  cycling Vlog episode in this workspace, or when launching the local SAFA
  Studio web workbench and multi-agent workflow.
---

# SAFA Cycling Vlog 多智能体工作流

本 Skill 将工作区的六阶段骑行 Vlog 剪辑规范（[WORKFLOW_SPEC.md](../../../WORKFLOW_SPEC.md)）沉淀为可复用的**标准化引擎 + Web 可视化工作台 + 多智能体编排流程**。

## 核心资产与入口

- **本地 Web 工作台**：运行 `./start_studio.sh`（默认 `http://127.0.0.1:8765`），支持多智能体 DAG 进度监控、接触表大图看片、分镜单可视编辑、BGM 曲库试听、HUD 双事件点同步校准、预览/终版播放、QA 抽帧检查与一键生成 CC-BY 发布文案。
- **标准化流水线引擎**：`pipeline/`（`inspector.py`、`telemetry.py`、`beat_sync.py`、`hud_renderer.py`、`renderer.py`、`qa_publish.py`、`orchestrator.py`）。
- **固化参数预设**：`presets/color_grades.json`（通透 HDR、零假 ND）、`presets/audio_profiles.json`（抑风噪 + `-14 LUFS`）、`presets/hud_safa_minimal.json` & `.xml`（SAFA 极简底部 HUD）。
- **Antigravity 多智能体工作流**：使用 `run_workflow` 工具调用 `workflows/cycling_vlog_workflow.py`（配套参数定义在 `workflows/workflow.json`）。

## 五大专业智能体与双审批闸门

| 智能体角色 | 对应模块 | 核心职责 |
| :--- | :--- | :--- |
| `MediaTelemetryInspector` | `pipeline/inspector.py`, `telemetry.py` | 原片只读 `ffprobe` 体检、FreeFrame 检测、风噪/动态窗口分析、接触表与 `.fit`/`.gpx` 体检 |
| `VisualDirector` | `pipeline/inspector.py`, `episode_store.py` | 结合多模态接触表看片与高光数据，编排 4 幕全原速 `1.0x` 分镜单 |
| `MusicBeatArchitect` | `pipeline/beat_sync.py` | 匹配 `assets/bgm` 合规曲库、检测主拍/Drop 能量结构、整帧拍点量化（`±20ms`） |
| `RenderHudEngineer` | `pipeline/hud_renderer.py`, `renderer.py` | ≥2 事件点 HUD 同步核验、SAFA 透明 HUD 叠层、HDR 调色（禁用假 ND）与 EBU R128 混音渲染 |
| `QualityAssuranceReviewer` | `pipeline/qa_publish.py` | `ffprobe` + 响度复核 + 6 帧多模态抽检 + 封面/CC-BY 发布包 + `.fcpxml` + 更新 `PRODUCTION_LOG.md` |

## 执行步骤

1. **阶段 1（体检与分镜草案 -> 闸门 1）**：
   - 方式 A（对话内多智能体）：用 `run_workflow` 执行 `workflows/cycling_vlog_workflow.py`，传参 `stage="stage1_analyze_and_draft"`、`episode_name`、`raw_dir`（及可选 `telemetry_file`、`use_hud`）。
   - 方式 B（Web 端一键触发）：在 `http://127.0.0.1:8765` 新建或切换期次，点击「自动跑至下一闸门」。
   - **强制闸门 1**：未经用户批准 `shotlist`，严禁进入预览渲染。
2. **阶段 2（节拍对齐、HUD 校时、720p 预览与 QA -> 闸门 2）**：
   - 如 `use_hud=true`，先通过 ≥2 个视觉物理事件点（起步加速/刹停归零）执行 `verify_hud_sync_events` 核实 `offset_sec`。
   - 传入 `stage="stage2_preview_and_qa"`（或在 Web 端批准闸门 1 后继续）输出递增版本 `preview-vN.mp4` 及 6 张 QA 截图。
   - **强制闸门 2**：未经用户确认预览版，严禁渲染高清终版。
3. **阶段 3（高清终版渲染、QA 与发布包）**：
   - 传入 `stage="stage3_final_and_publish"`（或在 Web 端批准闸门 2 后继续）输出 `final-vN.mp4`、封面图、含 CC-BY 署名的 `publish_kit.md` 及可选 `timeline-vN.fcpxml`。
   - 终版交由用户最终确认后，可通过 Web 端或 `plan_work_cleanup` 安全清理 `02_work/` 旧版中间切片。

## 不可违背的红线

- `raw_dir` / `00_raw/` 绝对只读，自动过滤 `.lrv`。
- 永久禁用后期模拟假 ND 运动模糊与阶跃突加速；全片默认 `1.0x` 原速。
- 严格递增 `-vN` 版本号，绝不覆盖用户已审看或选定的历史版本。
- `use_hud=true` 时先调色、再叠透明 HUD 层，且必须完成 ≥2 事件点 `offset_sec` 核验。
