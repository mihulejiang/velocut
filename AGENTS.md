# VeloCut 工作区协作指南

本工作区用于制作 **Insta360 GO Ultra 横屏（16:9）骑行 Vlog**（偏 **SAFA Brian 电影速度感**：极简 `.fit`/`.gpx` HUD 仪表盘 + BGM + 通透 HDR 调色，禁用后期模拟假 ND 模糊与突兀加速）。

## 开始剪辑前必读
1. [REQUIREMENTS.md](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/REQUIREMENTS.md) — 已确认需求、技术选型结论与默认执行假设
2. [WORKFLOW_SPEC.md](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/WORKFLOW_SPEC.md) — 环境基线、目录结构与六阶段执行规范（SOP）
3. [SKILL.md](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/.agents/skills/cycling-vlog-workflow/SKILL.md) — 标准化多智能体剪辑工作流入口

## 标准化工程与 Web 工作台
- **启动前端工作台**：执行 `./start_studio.sh`（默认 `http://127.0.0.1:8765`）启动 VeloCut Web 工作台，用于可视化多智能体监控、分镜编排审批、BGM 曲库试听、HUD 双事件点同步校准、预览/终版播放与 CC-BY 发布包导出。
- **核心引擎与固化预设**：统一复用 `pipeline/` 模块与 `presets/` 参数（`color_grades.json`、`audio_profiles.json`、`hud_safa_minimal.json/.xml`），避免手工临时重写参数。
- **多智能体工作流**：支持 Web 端本地编排器（`pipeline/orchestrator.py`）与 Antigravity 原生 `run_workflow`（[cycling_vlog_workflow.py](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/workflows/cycling_vlog_workflow.py)）。

## 不可违背的硬性红线
1. **原始素材绝对只读**：无论是期次内 `episodes/*/00_raw/` 还是外部只读源目录 `raw_dir`，均禁止移动、改名、覆盖或删除任何源文件；扫描素材时自动跳过 `.lrv` 预览代理文件。
2. **严格遵守两大审批闸门**：未经用户确认 `shotlist.md`（分镜单），不得直接进入批量剪辑渲染；未经用户确认 `preview-vN.mp4`，不得直接交付高码率终版。
3. **HUD 时间同步硬校验**：叠加速度/坡度/轨迹 HUD 前，必须抽取 ≥2 个明确视觉事件点（起步加速、刹停归零等）核实视频与 `.fit`/`.gpx` 的 `offset_sec` 偏差并落盘。
4. **版本递增不覆盖**：所有预览与成片统一使用 `-v1`、`-v2` 后缀另存，绝不覆盖用户已评价或已选定的历史版本。
5. **依赖与版权合规**：`fitparse`/`librosa`/`opencv-python` 等未预装依赖须先说明用途并安装到项目独立 `.venv`；BGM 仅使用用户提供或经确认合规的免版权素材，并记录曲目与许可。
