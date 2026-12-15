# VeloCut 新增两条画布工作流：成片派生、爬坡挑战

- 日期：2026-12-15
- 前置：`design/rounds-6-11@2df9aad`（设计第 6–9、11 轮已经 Claude 验收；第 10 轮已回退）。本方案在其之上新开分支 `feat/workflows-derive-climb`。
- 起因（用户原话）：「想想画布上其他的视频剪辑流程，适用于骑行混剪的，现在只有一个工作流」「先做第1个和第2个」。
- 执行方：Codex（多智能体）。验收方：Claude 与用户。

## 0. 硬性约束

1. 先读 `AGENTS.md`、`REQUIREMENTS.md`、`WORKFLOW_SPEC.md`、`DESIGN.md`。五条红线全部适用：原片只读、两道闸门、HUD 校时须 ≥2 个事件点核验、版本递增不覆盖、依赖与版权合规。
2. 现有工作流（下称「混剪」）行为不变：现有期次、现有接口、现有测试全部保持可用。新字段都要有默认值，旧期次状态文件无须迁移即可读取。
3. 不新增运行时依赖（Python 与前端都不加）。
4. 不触碰 `episodes/` 下任何真实期次与真实素材；开发与测试只用临时目录里的合成素材（参考现有 `tests/` 的做法）。不运行会消耗真实素材的渲染。
5. 遥测只用真实字段。没有功率数据就不显示功率，不得用估算或示例值冒充实测。
6. Git：只在 `feat/workflows-derive-climb` 分支提交；不 push、不开 PR、不合并、不动 main 与其他工作树。不提交 `web/`、`frontend/dist-demo/`、`node_modules/`。提交信息 `type(scope): 中文摘要`，按「模板基座 / 成片派生 / 爬坡挑战 / 演示与文档」分提交。
7. 界面改动遵守 `DESIGN.md`（含第 6–11 轮新增的字号、动效与画布规则）；规范里没有依据的先改规范。
8. 演示数据继续标注为合成示例。

## 1. 基座：工作流模板

现状：画布节点与连线写死在 `WorkflowCanvas.tsx`（7 个节点），编排器的智能体清单写死在 `pipeline/orchestrator.py` 的 `AGENT_DEFINITIONS`，6 种创作模式只改参数、共用同一张图。

要做：

1. 期次状态新增 `workflow` 字段，取值 `montage`（默认，即现有流程）或 `climb`。旧期次缺省视为 `montage`。
2. 后端提供工作流模板定义（放 `pipeline/config.py` 或新模块 `pipeline/workflows.py`）：每个模板列出节点（id、标题、类型：输入 / 智能体 / 闸门 / 输出）、连线、闸门及其审批对象。新增只读接口 `GET /api/workflows` 返回模板清单。
3. 编排器按期次的 `workflow` 取对应的智能体清单与阶段顺序；`montage` 的执行路径保持原样。
4. 前端画布改为由模板数据驱动渲染节点与连线，沿用现有两行排布与现有节点卡片样式（第 10 轮单行导轨已于 2026-12-15 按用户决定回退，见提交 `2df9aad`）；`montage` 模板渲染结果须与改造前一致。新模板的节点位置按同样的两行思路排布：准备阶段一行，制作交付一行，闸门在各行末端。
5. 新建期次对话框增加「工作流」选择（混剪 / 爬坡挑战），选爬坡挑战时隐藏不适用的模式与配乐选项。

「成片派生」不是新的期次类型，而是任何已有成片的期次上的第二张画布（见第 2 节）。

## 2. 工作流一：成片派生

**一句话**：成片通过以后，一次生成竖屏短切、15 秒预告、封面和发布文案，集中审一遍。

**入口**：期次已有被选定的终版（`select_final`）或已通过闸门 2 的预览时，画布顶部出现「主流程 / 派生」切换；未满足时入口置灰并说明原因。派生不重新挑片，不需要闸门 1。

**画布**

```mermaid
flowchart LR
    F["已选成片<br/>与已批分镜单"] --> V["竖屏短切<br/>9:16"]
    F --> T["15 秒预告<br/>16:9"]
    F --> C["封面"]
    F --> K["发布文案与署名"]
    V --> G{"派生审批<br/>逐项通过或退回"}
    T --> G
    C --> G
    K --> G
    G --> O["发布包目录"]
```

**各节点**

| 节点 | 做什么 | 复用 | 新增 |
| --- | --- | --- | --- |
| 竖屏短切 | 默认出 2 条：`cinema_blur` 与 `crop_fill` 两种版式各一条，时长默认 25 秒，可在抽屉里改条数、时长、版式 | `vertical_export.render_vertical_highlight`、`pick_vertical_highlight_shots` | 批量与多版式调度 |
| 15 秒预告 | 从已批分镜里取包含高潮（Drop 所在）的连续镜头窗口，按拍点对齐首尾，总长 12–18 秒，结尾淡出，响度按现有音频规范 | 分镜时间线、`beat_sync`、`renderer` 的分段缓存 | `teaser` 规划与输出 `teaser-vN.mp4` |
| 封面 | 取 QA 抽帧或高光帧生成 3 张候选 | `qa_publish.generate_custom_cover` | 候选批量生成 |
| 发布文案与署名 | 标题候选、简介、配乐署名与许可 | `qa_publish.generate_publish_kit` | 无 |
| 派生审批 | 网格展示全部派生物，可逐项预览、通过、退回并写意见；退回的单项可单独重跑 | `SuggestionBox` 的意见写法 | 审批状态与界面 |
| 发布包目录 | 汇总已通过的文件，提供「在访达中显示」 | 现有 reveal 能力 | 汇总视图 |

**状态与接口**

- 期次状态新增 `derivatives`：`{ source_final, items: [{ id, kind, file, status: pending|running|ready|approved|rejected|failed, comment, created_at }] }`。
- 新增 `POST /api/episodes/<name>/derive/run`（可指定只跑某一类或某一项）、`POST /api/episodes/<name>/derive/review`（逐项通过或退回）。读取走现有期次详情接口。
- 所有输出带 `-vN` 后缀递增，重跑不覆盖已通过或已退回的版本。
- 四个派生节点可并行执行；进度走现有 SSE。
- 现有抽屉里零散的竖屏导出、封面、发布包入口保留不动（不删功能）。

**验收**

- 用合成期次跑通：一次运行得到 2 条竖屏、1 条预告、3 张封面、1 份文案；预告时长在 12–18 秒且首尾落在拍点（误差 ≤ 一帧）；逐项通过与退回的状态能持久化并在刷新后恢复；退回单项可单独重跑并生成新版本号。
- 源成片变更（重新选定终版）后，旧派生物标记为「基于旧成片」，不自动删除。

## 3. 工作流二：爬坡挑战

**一句话**：选一段坡，把这段坡上拍到的画面按时间排好，叠上进度与数据，最后给一张成绩卡。不挑镜头，不卡音乐。

**素材现实**：用户已有的两期素材都是短片段（平均每段 26–42 秒），不是一镜到底。所以本流程按「赛段时间范围内有哪些片段」来组片，并明确显示素材覆盖了赛段的百分之多少；片段之间的空档用硬切，进度条相应跳进。

**前提**：期次必须有遥测文件且 HUD 校时已通过 ≥2 个事件点核验（红线 3）。不满足时流程停在对应节点并给出去处，不允许跳过。

**画布**

```mermaid
flowchart LR
    R["原始素材<br/>与遥测"] --> I["体检与校时"]
    I --> S["选赛段<br/>自动候选 + 手动拖范围"]
    S --> G1{"闸门 1<br/>审赛段起止与入选片段"}
    G1 --> X["渲染<br/>进度 HUD + 成绩卡"]
    X --> G2{"闸门 2<br/>审预览"}
```

**各节点**

| 节点 | 做什么 | 复用 | 新增 |
| --- | --- | --- | --- |
| 体检与校时 | 与混剪相同 | `inspector`、`telemetry`、HUD 校时核验 | 无 |
| 选赛段 | 列出自动识别的爬坡候选（合并相邻陡坡段，给出长度、爬升、均坡、用时）；用户也可在海拔剖面上拖动起止手柄自定范围 | `telemetry.analyze_episode_telemetry` 已有 `steep_climb` 识别（坡度 ≥4%、持续 ≥8 秒） | 候选合并规则、按范围重算统计、选段状态 |
| 闸门 1 | 展示赛段起止、统计、素材覆盖率，以及落在范围内的片段清单（按时间排序，可剔除个别片段） | 闸门机制 | 审批内容 |
| 渲染 | 入选片段按时间顺序、全程 `1.0x`、原声为主；默认不加配乐（可在抽屉里开，低音量铺底） | `renderer`、`hud_renderer` 的海拔剖面与进度部件、调色预设、分段缓存 | 赛段进度 HUD、成绩卡 |
| 闸门 2 | 与混剪相同 | `qa_publish.run_video_qa` | 无 |

**赛段进度 HUD**

- 海拔剖面只画所选赛段（不是整条路线），当前位置按赛段内距离推进。
- 读数：已用时间、剩余距离、剩余爬升、当前坡度、速度、心率。数字用等宽数字。
- 片段之间有空档时，进度位置直接跳到下一片段对应处，并在剖面上用断点标出未拍到的区间。
- 成绩卡（片尾 3–4 秒）：赛段名（用户可填，默认「起点海拔 → 终点海拔」）、用时、距离、爬升、均坡、均速、平均心率、爬升速度（VAM，米每小时）。有真实功率数据才显示功率。
- 进度条不得带任何平台赛段名称或排名，数据全部来自本机遥测。

**状态与接口**

- 期次状态新增 `segment`：`{ source: auto|manual, start_t, end_t, stats, clips: [{ filename, start_sec, end_sec, tel_start_t, excluded }] , coverage_ratio }`。
- 新增 `GET /api/episodes/<name>/segment/candidates`、`POST /api/episodes/<name>/segment/select`。
- 选段确认后由后端生成一份与现有结构兼容的分镜单（每个入选片段是一个镜头，`transition_in` 为硬切），这样渲染与 QA 链路可以直接复用。
- 前端新增选段抽屉：海拔剖面、可拖动起止手柄（支持键盘微调与 Esc 取消回原位）、候选列表、覆盖率、片段清单。

**验收**

- 合成遥测（含一段明确的坡）加合成短片段：能自动给出候选；手动改范围后统计随之更新；覆盖率计算正确；生成的分镜单只含范围内片段且按时间排序。
- 渲染出的预览里进度位置与赛段内距离一致；片段空档处进度跳进且剖面有断点；成绩卡数值与遥测统计一致。
- 没有遥测或校时未核验时，流程被拦在对应节点并给出明确指引。
- 没有功率数据时，HUD 与成绩卡都不出现功率。

**本轮不做**：两次骑行同屏对比、对接任何外部平台的赛段数据、长片陪骑。

## 4. 多智能体分工

| 阶段 | 负责 | 范围 |
| --- | --- | --- |
| A 基座（串行） | 主智能体 | 工作流模板定义、`workflow` 字段、编排器按模板取清单、`GET /api/workflows`、前端画布数据驱动改造、`types.ts` 与 `api.ts` 的公共类型 |
| B 成片派生后端 | 子智能体 | 新模块 `pipeline/derive.py`、对应接口、单元测试 |
| C 爬坡挑战后端 | 子智能体 | 新模块 `pipeline/segment.py`、`hud_renderer.py` 中的赛段进度与成绩卡、对应接口、单元测试 |
| D 成片派生前端 | 子智能体 | 派生画布模板、派生抽屉与审批网格（新文件） |
| E 爬坡挑战前端 | 子智能体 | 新建期次的工作流选择、选段抽屉（新文件） |
| F 整合（串行） | 主智能体 | 合并、演示数据补一份爬坡合成期次与一组派生物、文档更新、全量测试、最终报告 |
| 审查 | 独立子智能体 | 只读复核最终 diff 与红线 |

`studio_server.py`、`WorkflowCanvas.tsx`、`InspectorDrawer.tsx`、`App.tsx` 属共享文件，只由主智能体改；子智能体需要接线时回报主智能体。前后端并行前，主智能体先把接口契约（路径、请求与响应字段）写进本文件附录再分发。

## 5. 自检与报告

1. `python -m unittest` 全部通过（含新增用例）；`cd frontend && npm run build` 与 `VITE_DEMO=true npm run build` 通过。
2. 用合成素材实际跑一遍两条流程到预览产出，报告里给出产物路径与关键数值（预告时长、拍点误差、覆盖率、成绩卡数值与遥测统计的比对）。
3. 更新 `README.md`、`WORKFLOW_SPEC.md`、`DESIGN.md` 中受影响的段落。
4. 最终报告（中文）：做了什么、提交号、测试结果、与方案不一致之处及原因、未完成项、需要用户决定的事项。不要声称已完成界面验收或真实素材验收；这两项由 Claude 与用户进行。

## 6. 依据

- 代码现状（`main@e2d0993`）：`vertical_export.py`、`highlight_clips.py`、`qa_publish.py`（封面、发布包）已实现各项派生能力；`telemetry.py` 已识别 `steep_climb`；`hud_renderer.py` 已有分级海拔剖面与路线进度部件。
- 需求调研（2026-12-15）：长视频平台以 10–30 分钟回顾为主、短视频平台以 15–90 秒高光为主（PaceOverlay 指南）；B 站爬坡类视频常把用时、均功率、均心率写进标题（依据搜索结果标题，未逐条观看）；同类工具 Telemetry Studio 提供赛段进度与成绩卡。
- 用户素材：首期 12 段共 506.5 秒，二期 30 段共 794.3 秒，均为短片段。

## 7. 随本轮顺带修正（设计第 6–11 轮验收遗留）

2026-12-15 Claude 在 1440×900、1024×700 下实测设计分支的演示构建后发现，随基座阶段一并修正，单独一个提交：

1. 检查抽屉是半透明毛玻璃，背后成片节点的绿色缩略图会透进抽屉内容区（04 调色页签与 02 镜头列表处可见一团绿色）。`DESIGN.md` 规定 `inspector-drawer` 底色为 `surface-raised`，且界面不得给画面判断带偏色：把抽屉改为不透明的 `surface-raised`，去掉其 `backdrop-filter`。
2. 演示模式左下角的演示标识仍略压住配乐轨标签，给时间线轨道区底部留出避让。

## 8. 环境说明

- 基线：工作树外用系统 `python3 -m unittest discover -s tests` 实测 155 项全部通过（约 3.5 分钟）。部分用例会在 127.0.0.1 起本地服务；若沙箱内无法绑定端口，如实报告哪些用例因此未跑，不要改测试去绕过，由 Claude 在沙箱外补跑。
- 上一轮沙箱内无法写本工作树的默认 Git 索引，Codex 改用独立索引完成提交。本轮若仍如此，沿用同样做法并在报告中说明，由 Claude 在沙箱外同步索引。
- 用户已决定画布保持两行布局（原话：「退回两行」），不要再引入单行导轨、紧凑节点卡或其他画布布局改动；画布只做数据驱动改造和新模板所需的节点。
- 工作树里有一条 `git stash` 记录，是上一次启动后被中止的半成品，不要应用也不要删除。

## 附录 A　并行开发接口契约（阶段 A，2026-12-15）

实际起点为本工作树 `178eb9c`（已回退单行导轨）。当前分支 `feat/workflows-derive-climb`，保留原 stash。仅用临时合成数据。下表以 `E=/api/episodes/<URL 编码的期名>` 简记，JSON 错误沿用 `{error: string}`，写操作均走现有本地来源校验。可选字段以问号表示。类型见 `frontend/src/types.ts`。

| 请求 | 请求体 | 成功响应 |
| --- | --- | --- |
| GET /api/workflows | 无 | `{workflows: [{id,title,nodes:[{id,type,title,position:{x,y}}],edges:[[from,to]],gates:[{id,node,subject}],agents,stages}]}`。每阶段按批次顺序执行，批次内并行 |
| POST /api/episodes | 原字段加 `workflow?: montage（默认）或 climb` | 201 `{ok,episode}`。爬坡固定启用 HUD，默认纯原声 |
| GET E | 无 | 原详情加 `workflow, segment: SegmentSelection 或 null, derivatives: {source_final,items,package_dir?}`，列表也带 workflow |
| POST E/derive/run | `{kind?: vertical/teaser/cover/copy, item_id?, count?: 2, duration_sec?: 25, layouts?: [cinema_blur,crop_fill]}`。不指定范围时全部生成，重跑按旧项参数另存 | 202 `{ok,run_id}`，沿用 progress、episode_updated SSE 与 active_run_id |
| POST E/derive/review | `{item_id,status: approved/rejected,comment}` | `{ok,derivatives}`，通过项归入当前来源发布包 |
| POST E/derive/reveal | `{}` | `{ok,abs_dir}`，只允许后端确定的当前发布目录 |
| GET E/segment/candidates | 无 | `{candidates:[{start_t,end_t,stats}],profile:[{t,elevation_m,distance_km}]}` |
| POST E/segment/select | `{source:auto/manual,start_t,end_t,name?,excluded?:[filename],bgm_filename?,preview_only?:false}` | `{ok,segment}`，preview_only 只计算统计和片段，保存选择重置两闸门，不自动批准 |
| POST E/gates/gate_1_shotlist、E/gates/gate_2_preview | 复用现有 status、comment、version（审预览必填） | `{ok,gates}` |

- 派生来源优先选定终版、其次当前已批预览。无来源时 source_final 为空字符串。每项有独立 id、kind、file（工作区相对路径）、status、comment、created_at、source_final、stale，按需附 layout、duration_sec、error。旧项保留，切换来源后实时计算 stale。仅以已批准的分镜和成片为输入。没有真实拍点时须说明限制。
- 赛段时间均为遥测起点起算秒，覆盖率为未排除拍摄区间并集时长除以赛段用时。SegmentSelection 包含 source、name、start_t、end_t、stats、clips、coverage_ratio、可选 bgm_filename。clips 含 filename、start_sec、end_sec、tel_start_t、excluded。stats 含 duration_sec、distance_km、ascent_m、avg_grade_pct、avg_speed_kmh、vam、start_elevation_m、end_elevation_m，avg_hr、avg_power 缺失可省略或为 null。
- 主智能体负责所有共享文件与 HTTP/SSE 接线、期次状态默认值、编排器和演示。B 独占 derive.py、需要适配的 vertical_export.py 和 qa_publish.py、test_derive.py。C 独占 segment.py、hud_renderer.py、爬坡渲染接入所需的 renderer.py 和遥测校验所需的 telemetry.py、test_segment.py。D、E 各自只写新增组件。主智能体串行整合后统一提交。
