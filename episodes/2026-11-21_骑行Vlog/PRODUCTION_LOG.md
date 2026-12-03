# 2026-11-21 骑行 Vlog 制作记录（PRODUCTION_LOG）

- **期数**：`2026-11-21_骑行Vlog`
- **原始素材路径（绝对只读）**：`/Users/liyongxing/Documents/Biking/Bike Video/20261121/原片`
- **本期特别指令（用户决定）**：`use_hud = false`（本次不使用仪表盘 HUD；沿用 SAFA Brian 电影速度感、BGM 与少量 ND 质感，不做复杂特效）。

---

## 1. Phase 0：技术体检结果（2026-11-23）
- **文件盘点**：共 12 个 `.mp4`（`230`–`241`），总时长 `506.54s`（约 `8.44 分钟`），拍摄时间为 `2026-11-15 08:20` 至 `16:38`（早晨、正午、傍晚三段），未发现 `.lrv` 代理文件。详情见 [media_inventory.json](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/01_analysis/media_inventory.json)。
- **拍摄模式**：机内防抖普通录像（胸挂公路车第一人称视角，地平线稳定），**无需 FreeFrame 预处理**。
- **视频与音频规格**：全员 `2688x1520` / `24fps` / `hevc yuvj420p` / `bt709` / `aac 48000Hz 2ch`。
  - 帧率限制：**原生 `24fps` 输出，禁止 `0.5x` 慢动作强拉插帧**。
  - 精确 `16:9` 处理：后期上下各裁 `4px` 为 `2688x1512`，预览出 `1280x720`，终版默认出 `2560x1440`（`yuvj420p` 转 `bt709` 须做好全范围色彩映射）。
- **物理 ND 核查**：经查 `nd_check/` 下 3 张 `1920px` 高清帧（`nd_230_t25s.jpg`、`nd_237_t20s.jpg`、`nd_241_t40s.jpg`），均为日光高快门直出、柏油颗粒与树叶完全锐利、**无物理 ND 运动模糊**。因此 Phase 3 仅在 `6` 处关键高速压弯/巡航/落日长堤镜头施加轻量克制的后期数字 ND 运动模糊与温和压高光。
- **音频与动态特征**：全员无静止等待帧（`low_motion < 12` 为空）；`230/231/232/234/237/238/240/241` 高速段低频风噪偏重（`<250Hz` 占 `68%–79%`），混音须低切抑风噪；**`239`（`7/7` 干净窗，低频占 `23.5%`）与 `233`（`0/18` 重风噪）原声最干净**。详情见 [activity_metrics.json](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/01_analysis/activity_metrics.json)。

---

## 2. Phase 1：挑片与分镜审批（强制闸门 1 — 已通过）
- 原始 `2分21秒` 方案保留于：[shotlist.md](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/01_analysis/shotlist.md) / [shotlist.json](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/01_analysis/shotlist.json)。
- **用户决定**（2026-11-23）：采用 **紧凑版（`~1 分 30 秒`）**，由 AI 推荐并下载合规免版权 BGM，终版分辨率按默认 **2K（`2560x1440`, 24fps）**。
- 鼓点对齐后的 4 幕 15 镜紧凑版分镜单（实际总长 `92.00s`）：
  - [shotlist_compact.md](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/01_analysis/shotlist_compact.md)
  - [shotlist_compact.json](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/01_analysis/shotlist_compact.json)

---

## 3. Phase 2：BGM 与节拍对齐（已完成）
- **曲目**：*Electric Dreams* — Scott Buckley
- **本地路径**：[Scott_Buckley_-_Electric_Dreams_CC-BY-4.0.mp3](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/assets/bgm/Scott_Buckley_-_Electric_Dreams_CC-BY-4.0.mp3)
- **来源与许可**：`https://archive.org/download/soundcloud-895310722/895310722.mp3`（**CC BY 4.0**，已登记于 [LICENSES.md](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/assets/bgm/LICENSES.md)）。公开发布须在简介署名：`'Electric Dreams' by Scott Buckley - released under CC-BY 4.0. www.scottbuckley.com.au`。
- **节拍与选段分析**（详见 [beats.json](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/01_analysis/beats.json)）：
  - 全长 `291.60s`，主拍 `150.0 BPM`（强拍间隔 `0.800s`），第一拍相位 `0.055s`。
  - 截取片段：`0.055s–92.055s`（`0:00–0:13.6s` 合成器前奏贴合 Act1 起步，`13.60s` 鼓点落下正好切入 `C03` 湿地 Speed Ramp，后半段稳定推进覆盖 `C13` 落日长堤高潮，结尾 `3.5s` 平滑淡出）。
  - 所有 15 个镜头的切点均以 `24fps` 整帧量化至 `0.800s` 强拍网格，误差控制在 **`±16.7ms` 以内**。

---

## 4. Phase 3 & 4：剪辑、调色参数与预览迭代（强制闸门 2 — 已通过）
- **核心渲染参数**：
  - 画幅与色彩：`crop=2688:1512:0:4` 裁成精确 `16:9`，`in_range=full:out_range=tv` 转换 `yuvj420p → yuv420p (bt709)`；Act1–3 使用温和曲线与对比饱和度微调，Act4 叠加轻量暖金平衡。
  - 少量数字 ND：对 `2.0x–3.0x` 加速段在变速前执行 `tmix=frames=3:weights='1 2 1'`；对 6 个 `digital_nd=true` 镜头（C02/C05/C06/C07/C11/C13）施加克制的 `tmix=frames=2:weights='4 1'` 软化高快门锐感。
  - 混音与响度：重风噪段高通低切抑噪（保留轻破风），`C09`（`239` 原声）BGM 平滑下压 `~5dB` 凸显真实骑行声；两遍 `loudnorm` 线性归一。
- **预览版 v1**：[preview-v1.mp4](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/03_export/preview-v1.mp4)（`68.08 MB`）
  - **技术质检结果**：`1280x720`，`24fps`，`2208` 帧（视频 `92.000s` / 音频 `91.998s`，偏差 `0.0020s`），`aac 48000Hz 2ch`；EBU R128 实测综合响度 `-14.0 LUFS`、真峰值 `-1.4 dBFS`；已实看 [qa_preview_v1](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/02_work/qa_preview_v1) 下 6 张抽帧截图。
  - **用户反馈原话**（2026-11-23）：“为什么会有突然加速的情况，而且nd滤镜偏弱，调色不够hdr”
  - **根因定位**：
    1. `v1` 在 `C03`（`2.5x`）、`C07`（`3.0x`）、`C08`（`2.0x`）、`C14`（`2.5x`）采用了无缓动曲线的阶跃硬切变速，导致单帧内突然快进；
    2. `v1` 对 `1.0x` 镜头的 `tmix='4 1'` 仅保留 20% 尾帧拖尾，运动模糊过弱；
    3. `v1` 调色曲线将高光压在 `0.96` 且未加选择性增艳与局部微反差，动态范围观感偏平。

- **预览版 v2（历史版本）**：[preview-v2.mp4](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/03_export/preview-v2.mp4)（`68.11 MB`）
  - **方案**：全片 `1.0x` 原速（详见 [shotlist_compact_v2.md](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/01_analysis/shotlist_compact_v2.md)）+ 多阶径向缩放与 `tmix` 光学蒙版数字 ND + 高动态 HDR 调色；`I: -13.9 LUFS`，真峰值 `-1.3 dBFS`。
  - **用户反馈原话**（2026-11-23）：“你的nd滤镜太假了，我彻底不要了”
  - **根因与决策**：后期用径向缩放+静态蒙版模拟运动模糊在动态画面边缘与非中心物体处产生生硬假糊感；据此**彻底废弃所有后期数字 ND 运动模糊模拟**，同步修订工作区规范永久禁用。

- **预览版 v3（当前最新版）**：[preview-v3.mp4](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/03_export/preview-v3.mp4)（`68.09 MB`）
  - **改进方案**（详见 [shotlist_compact_v3.md](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/01_analysis/shotlist_compact_v3.md) / [shotlist_compact_v3.json](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/01_analysis/shotlist_compact_v3.json)）：
    1. **全片 `1.0x` 原速实时骑行**：保留 v2 验证通过的 15 镜 `92.00s`（`2208` 帧）鼓点时间线（切点误差 `±16.7ms` 内），零阶跃突加速。
    2. **彻底零假 ND 模糊**：移除所有 `tmix`、径向缩放 `mix`、`nd_mask` 与 `maskedmerge`，还原原生清晰动态质感。
    3. **通透 HDR 调色**：保留暗部提亮与深黑锚定、高光通透保护、`vibrance` 选择性增艳、大半径 `unsharp`（Clarity）与 `cas=0.22` 自适应微锐化。
  - **技术质检结果**：`1280x720`，`24fps`，`2208` 帧（视频 `92.000s` / 音频 `91.998s`，偏差 `0.0020s`），`aac 48000Hz 2ch`；两遍 EBU R128 实测综合响度 **`-13.9 LUFS`**、真峰值 **`-1.3 dBFS`**；已实看 [qa_preview_v3](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/02_work/qa_preview_v3) 下 6 张抽帧截图，全画幅锐利干净、无白边噪点与过曝死白、HDR 层次通透。
  - **用户验收结论**：**已通过**（2026-11-23 用户审看确认“可以”，批准按该版规格渲染 2K 终版）。

---

## 5. Phase 5：终版交付与验收记录
- **2K 终版成片**：[final-v1.mp4](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/03_export/final-v1.mp4)（`332.40 MB`）
- **渲染规格**：完全继承 `preview-v3.mp4` 已确认的分镜时间线（[shotlist_compact_v3.json](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/01_analysis/shotlist_compact_v3.json)，15 镜全 `1.0x` 原速、`2208` 帧、`92.00s`、零假 ND、HDR 通透调色）；`2560x1440`、`24fps`、`h264_videotoolbox`（High Profile、`30 Mbps`、`yuv420p`、`bt709`）、`aac 320k 48kHz 2ch`、`+faststart`。
- **技术质检结果**：**通过**
  - `ffprobe` 实测：`2560x1440`，`24/1`，`h264 (High)`，`yuv420p`，`bt709/bt709/bt709`，视频码率 `29985.8 kbps`，视频时长 `92.000s` / 音频时长 `91.998s`（偏差 `0.0020s`），`aac 48000Hz 2ch`。
  - EBU R128 实测：综合响度 **`-13.9 LUFS`**，`LRA 2.7 LU`，真峰值 **`-1.9 dBFS`**（符合 `≤ -1.0 dBTP`）。
  - 视觉抽帧核查：已实看 [qa_final_v1](file:///Users/liyongxing/AI/AI%20Materials/Personal%20vlog/episodes/2026-11-21_%E9%AA%91%E8%A1%8CVlog/02_work/qa_final_v1) 下 6 张 `2K` 截图（含 `C09→C10` 叠化中点 `55.083s`），画质锐利清晰、过渡自然、无黑帧/断层/过曝白边。
- **用户验收结论**：**待用户审看 `final-v1.mp4` 最终确认**。


---

## Phase 4：渲染输出 `preview-v4.mp4`（2026-11-24T21:35:36-08:00）
- **产物路径**：`episodes/2026-11-21_骑行Vlog/03_export/preview-v4.mp4`（`91.52 MB`）
- **画幅规格**：`1280x720` @ `24fps`，`h264_videotoolbox` `8M`，`bt709`，`+faststart`
- **镜头与时长**：`15` 镜全 `1.0x` 原速（零假 ND），总时长 `92.00s`
- **调色与 HUD**：日光预设 `safa_hdr_daylight` / 落日预设 `safa_hdr_golden_hour`；HUD `关闭`
- **响度测量（Pass 1 输入）**：`I=-18.30 LUFS`, `TP=-4.10 dBTP`，已线性归一至 `-14.0 LUFS`
- **当前验收状态**：`待技术 QA 与用户闸门 2 审片`


---

## 切换视频模式：`safa_cinema` -> `touring_story`（2026-11-25T00:01:08-08:00）
- **新模式**：`长途骑游 / 年度混剪`（`16:9 · 轨迹开场`）
- **模式说明**：百公里骑游 / 4+2 / 年度回顾：自动渲染 4 秒动态 GPS 轨迹生长开场动画、按拍摄时间（晨→午→暮）自动分幕叙事，片尾附 3 秒骑行数据总结账单卡。


---

## 切换视频模式：`touring_story` -> `safa_cinema`（2026-11-25T00:16:05-08:00）
- **新模式**：`SAFA 电影高光`（`16:9 · 经典`）
- **模式说明**：偏 SAFA Brian 电影速度感：四幕叙事、全 1.0x 原速、≥85% 强拍硬切 + 高潮撞 Drop、通透 HDR 调色与极简底部 HUD。

---

## 清理空间：中间缓存与旧预览移到废纸篓（2026-12-02）
- **用户要求（原话）**："跟片子没关系啊，片子我早就剪完了，我让你做的就是项目，你清理下空间"
- **移到废纸篓（可恢复，名称带 `2026-11-21_骑行Vlog__` 前缀）**：`02_work/` 下 `segments`、`segments_v2`、`segments_v3`、`segments_final_v1`、`segments_preview_v4`（约 1.6 GB，原片目录 `Bike Video/20261121/原片` 已不在原位置，无法再复用）；`03_export/` 下 `preview-v1`–`v3.mp4`（约 204 MB，已被闸门 2 审批的 `preview-v4` 取代）
- **保留**：`final-v1.mp4`、`preview-v4.mp4`、全部 QA 截图、`01_analysis/`
- **说明**：清空废纸篓后才实际释放空间
