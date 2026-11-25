# 骑行视频仪表盘（HUD）调研与设计决策沉淀

> **调研日期**：2026-11-25  
> **适用范围**：`SAFA Studio`（Insta360 GO Ultra 16:9 / 9:16 骑行 Vlog 剪辑工作流）  
> **决策状态**：已选定 **方案 A**（在 `SAFA Studio` 内置 5 套电影/赛事级高颜值 HUD 皮肤 + 3s 数据平滑滤波 + 一键同屏对比画廊），同时保留外部透明 Alpha `.mov` 导入兼容思路。

---

## 一、开源与商业骑行仪表盘生态调研

| 工具 / 项目 | 协议 / 性质 | 支持格式 | 核心特性与视觉亮点 | 定位与取舍 |
| :--- | :--- | :--- | :--- | :--- |
| **[Cyclemetry](https://github.com/walkersutton/Cyclemetry)** | 开源 (**MIT**) · 桌面端（Rust/Tauri + Svelte + FFmpeg） | `.gpx` / `.fit` / `.tcx` | 专为骑行打造；内置头部骑行博主风格模板（`Safa`、`NorCal`、`Crit` 等），带拖拽实时画布、滚动海拔剖面与实时 GPS 地图 | 布局范式最契合骑行审美，可作为内置模板设计的头号参考，也可作为独立桌面补充工具 |
| **[OVRLEY](https://github.com/spirokai/OVRLEY)** | 开源 (**GPL-3.0**) · 离线桌面端 | `.fit` / `.gpx` / `.srt` / `.igc` / `.csv` / `.vbo` / 内嵌 `.mp4` | 50+ 现代仪表组件（线性条、弧形表、GT 风格、分段功率/心率区间条、倾角/G 值、动态曲线），支持导出带透明 Alpha 通道的叠层视频给达芬奇/PR | 手动微调复杂布局能力最强；GPL-3.0 协议适合独立运行，不适合直接拷贝源码合入 |
| **[GPStitch](https://github.com/Romancha/GPStitch)** | 开源 Web 界面 | GoPro / DJI `.srt` / `.gpx` / `.fit` | 浏览器可视化编辑器 + 批量渲染 + **Overlay-only 仅输出透明 HUD 层** | Web 交互与仅导透明层模式参考 |
| **[gopro-dashboard-overlay](https://github.com/time4tea/gopro-dashboard-overlay)** | 开源 (**GPL**) · Python CLI | GoPro GPMF / `.gpx` / `.fit` | 支持近 30 种在线地图瓦片源与 XML 布局，自动化强但默认皮肤偏工程化 | 适合作为可选增强依赖，不作为默认强依赖 |
| **Telemetry Overlay** | 商业买断 | `.fit` / `.gpx` / 多品牌运动相机 | **SAFA Brian 主力软件**；高可读性极简数字模板 + 地形轨迹/海拔剖面 + 精细同步 | 电影极简风审美标杆 |
| **Telemetry Studio** | 商业买断（$79） | `.fit` / `.gpx` / Strava | 特色是 **Strava Segment 实时 KOM / PR 进度条** | 竞速段可视化参考 |
| **GaugeReel / TrainCraft** | 现代 Web 服务 | `.fit` / `.gpx` / Strava | 现代磨砂玻璃卡片、**功率 Z1–Z7 动态变色**、9:16 竖屏短视频极简悬浮条 | 竖屏 Reels/小红书与现代卡片风参考 |
| **环法 / Velon 赛事转播** | 职业赛事转播规范 | 职业车手实时遥测 | 底部/侧边高对比窄条 + 车队色竖标 + 实时功率/`W/kg`/心率区间 + 彩色坡度分级爬坡剖面 | 职业竞速数据叙事标杆 |

---

## 二、高颜值骑行 HUD 的 5 条核心设计准则

1. **绝不遮挡路心与弯心**：数据严格收敛在底部/四角安全区（竖屏 9:16 避开抖音/小红书底部文案区与右侧点赞按钮区）。
2. **摒弃汽配城拟物圆表盘**：以清晰的粗凝体无衬线数字（`Avenir Next Condensed` / `DIN` / 等宽数字位）+ 细线条几何元素 + 语义色阶为主。
3. **高反差抗眩光可读性**：强光柏油路与天空背景下，采用柔和底部暗角（Scrim）或深色半透明磨砂卡片（带 1px 极细高光描边）+ 轻文字阴影，绝不让白字直接裸浮在亮背景上。
4. **3 秒滑动平均平滑滤波（Anti-Jitter）**：原始 GPS 速度、坡度、功率瞬时噪声大，叠加前对速度/坡度/功率/心率执行 3s 平滑（EMA/滚动窗口），让数字与进度条顺滑流动而非高频乱跳。
5. **先调色、后叠 HUD + 双物理事件点校时红线**：保持 `SAFA Studio` 既定红线——HUD 必须在 HDR 调色后独立透明层合成，避免调色曲线染偏 UI 颜色；叠加前须完成 ≥2 个视觉物理事件点（起步加速/刹停归零等）校时核验。

---

## 三、SAFA Studio 内置 5 套 HUD 视觉皮肤方案（方案 A）

| 皮肤 ID | 名称 | 灵感来源 | 视觉结构与核心元素 | 推荐搭配模式 |
| :--- | :--- | :--- | :--- | :--- |
| `safa_minimal` | **SAFA 极简电影底栏** | SAFA Brian | 无边框底部柔和暗角、超大凝体速度 + 橙色强调短线、细竖线分隔坡度/海拔/里程/心率/功率、右下 2x 超采样发光 GPS 轨迹 | `safa_cinema` / `touring_story` |
| `velon_peloton` *(兼容 `kom_race`)* | **环法 / Velon 职业赛事条** | 环法 / Velon 转播 | 底部深色磨砂播报长条 + 动态区间色左侧竖标、速度 + 3s 功率(`W` & `W/kg`) + 心率区间胶囊 + **彩色坡度分级海拔剖面图** + 实时路线小地图 | `kom_descent` / 爬坡拉练 |
| `norcal_crit` | **NorCal 绕圈赛数据舱** | NorCal Cycling / Crit | 左下高对比模块化战术数据舱（主卡大字功率 + Z1–Z7 分段能量格、副卡速度/心率/踏频/坡度）+ 右下高反差绕圈轨迹与峰值标签 | `group_multicam` / 团骑拉扯 |
| `alpine_arc` | **F1 / MotoGP 极速放坡弧形表** | F1 Halo / MotoGP / OVRLEY | 2x 超采样细几何 240° 速度进度弧 + 细刻度、居中大数字速度、相邻实时坡度倾角指示线 + 右侧滚动海拔落差剖面 | 山路放坡 / 压弯高速段 |
| `vertical_pill` | **9:16 竖屏悬浮磨砂胶囊** | GaugeReel / TrainCraft | 避开短视频 UI 遮挡区的顶部/下安全区半透明磨砂胶囊（速度 · 坡度 · 心率/海拔 + 迷你矢量路线缩影），横竖屏均自动适配安全区 | `vertical_sprint` / 抖音 / 小红书 |

---

## 四、渲染引擎选型说明

- **当前落地方案（零依赖 2x 超采样 PIL RGBA + `qtrle` 透明管道）**：
  - **优点**：完全零外部依赖（不引入 Chromium/Remotion/Playwright，不违反依赖红线）；所有弧线/轨迹/圆角卡片采用 2x 超采样抗锯齿绘制，清晰度接近矢量；4Hz 遥测刷新 + FFmpeg 升帧至 24fps，`qtrle` 透明视频渲染仅需数秒。
  - **后续可选演进**：若未来需要动态物理惯性指针或 3D Mapbox 地形飞越，可在 `.venv` 或 Node 侧扩展可选的 HTML/SVG 无头渲染后端，复用同一份 `timeline_samples` 数据契约；也可增加“导入外部透明 `.mov`（如 Cyclemetry/OVRLEY 导出）”通道。
