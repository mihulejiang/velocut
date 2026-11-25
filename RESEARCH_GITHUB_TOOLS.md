# GitHub 骑行 Vlog 自动剪辑与遥测工具调研记录

- **调研日期**：2026-11-23
- **调研目标**：核实 GitHub 是否存在可一站式完成 **“骑行高光筛选 + `.fit`/`.gpx` 仪表盘同步 + BGM 节奏卡点 + 通透 HDR 调色”**（SAFA Brian 风格横屏 `16:9` 骑行 Vlog）的开源工具。
- **关联规范**：[REQUIREMENTS.md](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/REQUIREMENTS.md)、[WORKFLOW_SPEC.md](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/WORKFLOW_SPEC.md)

---

## 一、核心结论

1. **没有一站式开源单品**：GitHub 上不存在同时覆盖“骑行连续镜头叙事选片 + `.fit`/`.gpx` 遥测 HUD + BGM 节奏编排 + 电影感 HDR 调色”的现成开源工具。
2. **开源生态呈环节拆分形态**：
   - **遥测 HUD 叠加层**（`.fit`/`.gpx` -> 仪表盘/地图透明视频）已高度成熟；
   - **AI 高光检测与音乐自动卡点剪辑**已有独立开源项目，但偏通用动作集锦或短视频碎切，不理解骑行叙事连贯性，也不含调色与码表数据联动。
3. **本工作区定位**：以本地 FFmpeg + Python 流程承担选片、BGM 节奏推进与 HDR 调色成片；若后续期数需要复杂 HUD（小地图轨迹、海拔曲线、心率/功率表），优先接入 `gopro-dashboard-overlay` 或 `GPStitch` 生成透明 HUD 叠加层。

---

## 二、`.fit` / `.gpx` 骑行遥测仪表盘工具

> 注：尽管部分项目名称带有 `GoPro`，但均支持导入码表导出的通用 `.fit` / `.gpx` 文件并叠加到任意相机（包括 Insta360）导出的视频上。

| 项目 | 仓库地址 | 形态与技术栈 | 核心能力 | 局限性 |
| :--- | :--- | :--- | :--- | :--- |
| **gopro-dashboard-overlay** | [time4tea/gopro-dashboard-overlay](https://github.com/time4tea/gopro-dashboard-overlay) | Python CLI（`pip install gopro-overlay`）+ FFmpeg + Pillow/Cairo | 原生支持 `.fit`/`.gpx`（速度、坡度、海拔、功率、心率）及近 30 种动态地图样式；支持时间同步与透明背景 Alpha `.mov` 导出，可硬件加速 | 纯命令行 + XML 布局配置；不负责选片剪辑、配 BGM 或调色 |
| **GPStitch** | [Romancha/GPStitch](https://github.com/Romancha/GPStitch) | 本地 Web 可视化界面 + Python/FFmpeg | 支持 `.gpx`/`.fit`/`.srt`；提供网页端拖拽布局、实时预览、自动时间对齐、自定义字体与批量渲染 | 专注数据叠加，不含自动选片与调色 |
| **OVRLEY** | [spirokai/OVRLEY](https://github.com/spirokai/OVRLEY) | 离线桌面应用 | 支持 `.fit`/`.gpx`/`.srt`/`.csv`；内置 50+ 拖拽式数据组件并实时预览，支持导出透明通道叠加层 | 仅负责仪表盘图形层生成 |
| **KVRouite** | [ridewithoutstomach/KVRouite](https://github.com/ridewithoutstomach/KVRouite) | Python 桌面应用 + GStreamer Editing Services (GES) | 将视频与 GPX/FIT 同步后在时间线上进行裁剪、修复轨迹误差与基础转场渲染 | 偏同步裁剪工具，无 AI 选片、音乐卡点与 HDR 调色 |
| **gpsmap** | [vitalych/gpsmap](https://github.com/vitalych/gpsmap) | 开源命令行工具 | 将 GPX 轨迹转为带速度/海拔/里程的动态地图 MP4；可按速度归零自动分段，辅助剔除静态停靠片段 | 仅生成地图轨迹视频与分段辅助 |

---

## 三、AI 高光筛选与 BGM 自动卡点工具

| 项目 | 仓库地址 | 技术栈 | 核心能力 | 与 SAFA 骑行 Vlog 的差距 |
| :--- | :--- | :--- | :--- | :--- |
| **VideoHighlighter** | [Aseiel/VideoHighlighter](https://github.com/Aseiel/VideoHighlighter) | 本地 Ollama + 目标/运动/场景检测 | 针对运动相机/无人机原片，本地分析画面动作与场景并尝试对齐音乐节拍自动成片 | 不支持 `.fit`/`.gpx` 遥测，缺少长镜头速度感叙事控制与 HDR 调色 |
| **automatic-highlight-reel-generator** | [pitt-cic/automatic-highlight-reel-generator](https://github.com/pitt-cic/automatic-highlight-reel-generator) | 视觉大模型（VLM）+ FFmpeg | 根据自然语言提示词检索长视频中的关键动作时间段并自动切片拼接 | 偏单点动作检索，不负责 BGM 推进编排与电影调色 |
| **MusicVideoCutter** | [6Morpheus6/MusicVideoCutter](https://github.com/6Morpheus6/MusicVideoCutter) | Python + Gradio + MoviePy/FFmpeg | 检测音频节拍后将视频片段按节拍网格自动切分拼接 | 偏随机/顺序节拍碎切，易破坏骑行连续感与速度递进 |
| **StemSyncVideoEditor** | [vrgamegirl19/StemSyncVideoEditor](https://github.com/vrgamegirl19/StemSyncVideoEditor) | Python + FFmpeg + 音频能量/分轨分析 | 根据音乐段落与分轨能量驱动多机位切换与 B-roll 插入 | 面向 MV 剪辑逻辑，无运动遥测、停车剔除与骑行景别判断 |

---

## 四、后续接入建议（对应本工作区 SOP）

1. **轻量无仪表盘期次**（如 `2026-11-21` 首期）：继续沿用当前工作流（人工确认 `shotlist.md` + `assets/bgm` 分场景曲库 + FFmpeg 通透 HDR 调色渲染）。
2. **需要完整 HUD 仪表盘期次**：
   - 保持 `WORKFLOW_SPEC.md` 第 1.2 节约定：先向用户确认后将 `gopro-dashboard-overlay`（CLI 自动化友好）或 `GPStitch`（可视化拖拽友好）安装至独立 `.venv`；
   - 由其先生成透明 Alpha 通道 HUD 视频层（对齐 `offset_sec` 并做双事件点核验），再由工作区统一与调色后成片合成、混音输出 `preview-vN.mp4`。
