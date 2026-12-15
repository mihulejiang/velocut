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
| POST E/gates/gate_1_shotlist、E/gates/gate_2_preview | 复用现有 status、comment、version（审预览传文件名，爬坡闸门 1 通过或退回传 segment.shotlist_sha256） | `{ok,gates}` |

- 派生来源优先选定终版、其次当前已批预览。无来源时 source_final 为空字符串。每项有独立 id、kind、file（工作区相对路径）、status、comment、created_at、source_final、stale，按需附 layout、duration_sec、error。旧项保留，切换来源后实时计算 stale。仅以已批准的分镜和成片为输入。没有真实拍点时须说明限制。
- 赛段时间均为遥测起点起算秒，覆盖率为未排除拍摄区间并集时长除以赛段用时。SegmentSelection 包含 source、name、start_t、end_t、stats、clips、coverage_ratio、可选 bgm_filename。clips 含 filename、start_sec、end_sec、tel_start_t、excluded。stats 含 duration_sec、distance_km、ascent_m、avg_grade_pct、avg_speed_kmh、vam、start_elevation_m、end_elevation_m，avg_hr、avg_power 缺失可省略或为 null。
- 主智能体负责所有共享文件与 HTTP/SSE 接线、期次状态默认值、编排器和演示。B 独占 derive.py、需要适配的 vertical_export.py 和 qa_publish.py、test_derive.py。C 独占 segment.py、hud_renderer.py、爬坡渲染接入所需的 renderer.py 和遥测校验所需的 telemetry.py、test_segment.py。D、E 各自只写新增组件。主智能体串行整合后统一提交。

## 附录 B　开发与合成验证记录（2026-12-15）

### 范围和实现选择

- 按用户要求在 `feat/workflows-derive-climb` 完成，实际基线 `178eb9c`。主智能体先写附录 A、模板与共享契约。并发上限包含主智能体，B、C、D 先并行，D 交接后 E 使用释放的名额继续并行。共享文件、接口路由、编排、最终集成和提交由主智能体负责。原 stash 保留，未对外发布。
- 复用当前混剪节点坐标。爬坡用四个智能体和两道原有闸门，第二闸门继续在 QA 节点。选段按秒计算，支持 0.1 秒微调。手动剔除后按时间并集重算。候选合并阈值、重叠优先顺序、成绩卡时长及低音量基准为实现选择，详见 [SOP](../WORKFLOW_SPEC.md)。
- 派生从已批视频取连续片段，复用高光窗口选择、竖屏滤镜、响度归一和缓存，避免重新从原片渲染造成画面、HUD 或音轨改变。竖屏参数取 1–6 条、10–60 秒。无音乐或节拍时标注未对拍。新版本绑定导出时的分镜快照，旧版本无快照时只能核对当期已批分镜，无法恢复缺失的历史编辑记录。封面取较长镜头的中点。源变更时各来源的通过项分目录保留。
- 运行时未增加依赖。沙箱不能写本工作树默认索引和常规提交锁，沿用独立索引与当前分支原子更新。交接后由 Claude 在沙箱外先核对默认索引仍指向基线且无其他暂存，再同步到新 HEAD，避免误提交反向变更。

### 实跑与证据

输入及任务回执保存在本机临时根 `/private/tmp/velocut-wf.Aw4zOY`，下文相对路径从该目录起算。使用隔离的 `VELOCUT_DATA_DIR=data`，Python 3.9.6、FFmpeg 8.1.2、Node 24.15.0。测试前记录见 `inputs.txt`、`synth.py` 和 `source.sum`。三段 960×540、24 fps 合成视频的拍摄区间是 [0,12)、[16,26)、[30,42) 秒。同源 GPX 含海拔、心率，不含功率。结束时三段视频和 GPX 的 SHA-256 均与输入一致。审批操作全部是隔离测试用的模拟决定，没有代替用户验收或产出业务终版。

| 运行 | 结果 |
| --- | --- |
| `synthetic-mix` | 六镜原速合成混剪，120 BPM 自制节拍，Drop 在 15 秒。模拟闸门 1 后实际渲染 `data/episodes/Synth-Mix/03_export/preview-v1.mp4`，30 秒，QA 通过，−14.4 LUFS。VideoToolbox 在沙箱内无法编码，测试进程将硬件探测结果置空后使用 libx264 |
| `run-b9cd247d` | 未批预览时拒绝派生。模拟闸门 2 后四类并行，产物位于该期 `03_export/derivatives/`。两条 1080×1920 竖屏各 600 帧、25 秒，`teaser-v1.mp4` 1280×720、360 帧、15.000 秒，取 [7,22) 秒，首尾各偏差 0 帧，约 −14 LUFS。另有 `cover-v1.jpg` 至 `cover-v3.jpg` 和 `copy-v1.md`。事件总线有进度与期次刷新通知 |
| `run-700ca1c4`、`run-c16a03ce` | 6 项通过，1 张封面退回。重新读取详情确认状态和意见，单项重跑只增加 `cover-v4.jpg`，旧文件内容不变。重跑沿用原参数，意见作审批记录，这两张封面的 SHA-256 相同。发现原文案的通用署名提示不适合自制音频，修正后另出 `copy-v2.md`，保留旧版 |
| `run-d8ddb379`、`run-508b7459` | 另用 Synth-Stage1 验证体检阶段，缺校时停下，核验后才给候选，不生成已批分镜 |
| `Synth-Climb` | 画面起步为第一段第 2 秒，停车为第三段第 8 秒，对应遥测 2 和 38 秒。核验图中事件前后速度各为 0→21.6、14.4→0 km/h，偏移 0 秒。自动候选 5–37 秒，手动改为 1–40 秒，剔除中间片段试算 21/39，保存三镜 11+10+10 秒，覆盖 **31/39 = 79.49%**。旧分镜摘要、提前批预览与走竖屏旁路均被拒绝 |
| `run-1bba36b4` | 模拟批准赛段后用 libx264 生成 `data/episodes/Synth-Climb/03_export/preview-v1.mp4`。1280×720、24 fps、828 帧、34.5 秒。QA 通过，−14.0 LUFS，停在闸门 2。对照遥测采样和预览抽帧，11 秒切镜进度 31.44%→46.71%，21 秒切镜 73.05%→83.23%，两处剖面均有断点。HUD 与成绩卡均未显示功率 |
| `run-401ee141` | Synth-Stage1 选自动候选 5–37 秒，素材覆盖 24/32 = 75%，低音量铺入合成曲目 Pulse 120。首版音轨 27.5 秒而画面为 657 帧、27.375 秒，时长差 0.125 秒，QA 未通过，保留 `preview-v1.mp4` |
| `run-c7999757` | 对照发现切片与拼接均有 660 帧，AAC 分段填充及首帧偏移叠加按较短流结束的封装导致丢帧。爬坡改为按画面帧长拼接逐段解码后的原声，画面与 HUD 共用零起点，按计划总时长封装。原 QA 阈值 0.08 秒未改。`data/episodes/Synth-Stage1/03_export/preview-v2.mp4` 660 帧，音画均为 27.5 秒，−13.8 LUFS，QA 通过 |
| `run-26323c8e` | 纯原声赛段另存 `data/episodes/Synth-Climb/03_export/preview-v2.mp4`，音画均从 0 开始，均为 34.5 秒，828 帧，−14.0 LUFS，QA 通过。重新抽查第 263/264、503/504 帧与成绩卡，跳进和统计一致。两期均停在闸门 2 |

成绩卡显示 3.5 秒。完整赛段的遥测统计与显示值如下。原始精度和画面抽检可在 `frontend/demo/fixtures/climb.json` 与 [合成预览](../frontend/demo/media/workspace/episodes/Synth-Climb/03_export/preview-v2.mp4) 的 32.5 秒处交叉核对。

| 指标 | 统计 | 画面 |
| --- | ---: | ---: |
| 用时 | 39 s | 00:39 |
| 距离 | 0.167 km | 0.167 km |
| 爬升 | 13.36 m | 13.4 m |
| 均坡 | +8% | +8.0% |
| 均速 | 15.42 km/h | 15.4 km/h |
| 平均心率 | 150.5 bpm | 150.5 bpm |
| VAM | 1233.2 m/h | 1233 m/h |

演示包保留压缩副本和脱敏后的静态接口数据。原有混剪演示的七项派生另用其自身合成预览制作，预告为 14.933 秒、30 fps，首尾误差 +13.2 / −15.47 ms。演示中两项通过、一项退回、四项待审。合成爬坡保留三段样片、两张校时证据图、接触表、QA 帧和预览。演示仅回放读请求。

### 终审与回归

- 独立只读审查第一轮提出的修改已落实。爬坡闸门 1 通过和退回必须携带保存时的分镜摘要，校时重试分别保存 `check-vN` 证据图，失败时不改变上次通过的 JSON 和图片。缺海拔的点保留实测里程，心率和功率仅取当前区间已到达的采样。章节按对应版本登记片尾成绩卡，避免把它当成片头。
- 换音重封装的新版本继承原画面的分镜和片头，按实际起播点对拍，换曲不套用原拍点。抽屉不再用活动分镜数描述历史成片。审查子智能体复核了这些修改及五条红线。配乐版的时长修正另经合成预览与帧数回归检查。
- 关键文件 SHA-256 为 `8f1b3b92f28c60866415f8c978c789c3a0e79dce6d30c5dd03ef6cbb8a994f6b`（Synth-Mix 预告 v1）、`83026e7ef9c126817f152bc48725f4faa29b1cd6e394114bfb7ef45d4a4a601b`（Synth-Climb 预览 v2）、`fb4b43e82a79ff4886169675a80ee4f7a5abf723869af4037c2cc7ffc79cb9a9`（Synth-Stage1 预览 v2）。演示压缩副本的哈希不同。

### 检查范围与交接

- `python3 -m unittest -v` 初轮 172 项，补入选段接口与审批版本用例后 173 项。当时 116 项通过，含新增 18 项。再补换音来源继承、传感器缺采样与音画同步回归用例后，最终共 176 项，119 项通过，含新增 21 项（模板 4、派生 8、爬坡 9）。下表 43 项在本地端口绑定时报 PermissionError，14 项因 VideoToolbox 无法建立编码会话报错。用隔离测试进程模拟未发现硬件编码器，单独复跑这 14 项均通过。原有测试和硬件探测逻辑未改。沙箱外需复跑原始全套测试。
- `npm run build` 在同源临时前端副本运行，复用已安装模块，保护仓库中的 `web/`。`VITE_DEMO=true npm run build` 在当前工作树运行。两种构建均通过。React 静态渲染核对两套主画布和 13 个节点抽屉、派生网格与发布目录。另以合成数据检查手柄拖动、键盘步进、Esc 还原和审批请求。通过演示网络层执行 42 次本地数据与资源读取，派生和选段写请求均被演示层拒绝。
- 设计审计中 hex 12 处、text-micro 19 处，裸 select、额外阴影、禁用字号、硬编码 rgb 和 cyan/violet 均为 0。离线 npm 缓存缺少 `@google/design.md`，未完成官方 lint。沙箱不支持绑定服务端口，Chromium 启动被系统权限拦截，浏览器工具不可用。未做 1440×900 与 1024×700 的浏览器截图验收或真实素材验收，由 Claude 与用户继续。

以下按测试类列出原始全量运行的受限用例。完整输出在临时目录的 `full.log` 和 `software.log`。

| 受限原因 | 测试类 | 用例 |
| --- | --- | --- |
| 端口 | `test_completeness_features.CompletenessSandboxTest` | `test_custom_bgm_delete_protects_builtin_and_bgm_start_sec_flows`、`test_episode_crud_settings_rename_and_safe_trash_delete`、`test_subtitles_get_put_and_cross_platform_venv_helpers` |
| 端口 | `test_contracts_and_safety.ContractsAndSafetyTests` | `test_bgm_filename_traversal_rejected_in_api_and_beat_sync`、`test_create_episode_duplicate_returns_409_and_negative_length_400`、`test_episode_settings_updates_use_hud_and_custom_hud_mov`、`test_extended_episode_settings_and_hud_preview_scale_opacity`、`test_local_bgm_upload_and_validation`、`test_render_settings_persist_route_intro_subtitles_and_title_card`、`test_sse_shutdown_does_not_block`、`test_studio_server_origin_guard_and_media_allowlist` |
| 端口 | `test_desktop.RegistryTest` | `test_non_local_url_is_rejected`、`test_remove_only_own_record`、`test_round_trip_and_health`、`test_stale_record_is_rejected`、`test_velotrace_link_uses_registry_when_env_unset`、`test_wrong_app_in_health_is_rejected` |
| 端口 | `test_episode_state_writes.TelemetryAnalyzeFallbackTest` | `test_analyze_without_telemetry_is_rejected_not_sample`、`test_explicit_sample_path_still_works` |
| 端口 | `test_p1_p2_features.P1P2FeaturesTests` | `test_auto_estimate_hud_offset_and_http_endpoint`、`test_beat_sync_structure_and_duration_bounds_api`、`test_clip_curation_scores_and_http_endpoint`、`test_music_only_versions_can_change_music_again_via_api`、`test_remux_episode_audio_lossless_copy_and_http_endpoint`、`test_unknown_mixed_audio_cannot_be_reused_as_a_dry_stem`、`test_vertical_preview_remux_returns_to_review` |
| 端口 | `test_phase2_features.CustomCoverAndSpeedSeriesTests` | `test_custom_cover_generation_and_speed_series_endpoint` |
| 端口 | `test_phase2_features.RecursiveScanExcludedAndMulticamTests` | `test_recursive_scan_excluded_clips_and_multicam_overrides` |
| 端口 | `test_phase2_features.ReviewP0P1P2RegressionTests` | `test_p1_4_and_p1_9_validation_portrait_cover_and_short_split_shot`、`test_p2_1_velotrace_blocks_302_redirect_and_protects_api_key` |
| 端口 | `test_phase2_features.VelotraceRecentActivitiesTests` | `test_list_recent_activities_and_http_route` |
| 端口 | `test_stage1_and_raw_preview.RawPreviewTests` | `test_server_streams_a_registered_clip_with_range` |
| 端口 | `test_velotrace_bridge.BridgeHttpTests` | `test_download_range_and_traversal`、`test_preflight_allowed_and_denied`、`test_status_and_cors_on_get`、`test_upload_film`、`test_upload_rejects_bad_origin_and_content_type` |
| 端口 | `test_velotrace_link.FetchAndImportTests` | `test_athlete_profile_persisted_and_consumed_by_hud`、`test_fetch_without_config_or_with_a_rejected_key_explains_why`、`test_import_writes_outside_raw_sets_telemetry_and_never_overwrites`、`test_local_token_scoped_by_base_url_and_live_web_url`、`test_without_a_key_and_local_mode_off_says_to_configure_a_key`、`test_without_a_key_signs_in_locally_once_and_renews_a_rejected_token` |
| 编码 | `test_completeness_features.CompletenessSandboxTest` | `test_bgm_start_sec_flows_to_renderer_and_remux`、`test_vertical_export_hud_scale_disable_bgm_generic_subline_and_gate2` |
| 编码 | `test_p1_p2_features.P1P2FeaturesTests` | `test_xfade_multi_segment_no_truncation` |
| 编码 | `test_phase2_features.PerShotAudioAndRenderSpecTests` | `test_resolve_render_spec_and_synthetic_render_passthrough` |
| 编码 | `test_render_cache.RenderCacheTests` | `test_editing_a_cut_rebuilds_the_timeline_and_the_mix`、`test_hud_only_change_reuses_timeline_and_audio`、`test_shared_timeline_dry_stem_is_bound_to_its_export_for_remux`、`test_use_cache_false_renders_everything_fresh` |
| 编码 | `test_stage1_and_raw_preview.RawPreviewTests` | `test_proxy_is_written_to_work_dir_and_reused` |
| 编码 | `test_velotrace_film.VelotraceFilmTests` | `test_keep_audio_falls_back_to_silence_when_film_has_no_audio`、`test_keep_audio_uses_the_film_sound_instead_of_silence`、`test_outro_film_goes_after_the_shots_and_keeps_route_intro_logic`、`test_render_uses_film_as_intro_and_route_choice_restores_it`、`test_vertical_export_letterboxes_a_landscape_film_at_the_end` |
