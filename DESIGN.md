---
version: alpha
name: VeloCut Studio
description: VeloCut Web / Electron 工作台的视觉与交互规范。基线继承 VeloTrace，品牌色保留 VeloCut 橙。
colors:
  background: "#111311"
  surface: "#1c1c1a"
  surface-raised: "#232320"
  surface-muted: "#292926"
  preview-surround: "#161616"
  foreground: "#f1efe8"
  muted-foreground: "#a3a199"
  border: "rgba(255, 255, 255, 0.07)"
  border-default: "rgba(255, 255, 255, 0.10)"
  border-strong: "rgba(255, 255, 255, 0.14)"
  primary: "#ff5a1f"
  primary-text: "#ff8552"
  on-primary: "#111311"
  state:
    success: "#6ee7b7"
    warning: "#fcd34d"
    danger: "#fda4af"
  data:
    speed: "#378add"
    heart-rate: "#e24b4a"
    effort: "#ef9f27"
    cadence: "#a855f7"
typography:
  page-title:
    fontFamily: Inter Variable
    fontSize: 22px
    fontWeight: 500
  card-heading:
    fontFamily: Inter Variable
    fontSize: 18px
    fontWeight: 500
  panel-heading:
    fontFamily: Inter Variable
    fontSize: 16px
    fontWeight: 500
  section-heading:
    fontFamily: Inter Variable
    fontSize: 14px
    fontWeight: 500
  item-title:
    fontFamily: Inter Variable
    fontSize: 15px
    fontWeight: 500
  body:
    fontFamily: Inter Variable
    fontSize: 13px
    fontWeight: 400
  meta:
    fontFamily: Inter Variable
    fontSize: 13px
    fontWeight: 400
  hint:
    fontFamily: Inter Variable
    fontSize: 12px
    fontWeight: 400
  micro:
    fontFamily: Inter Variable
    fontSize: 11px
    fontWeight: 500
  kpi:
    fontFamily: Inter Variable
    fontSize: 34px
    fontWeight: 600
    fontFeature: '"tnum" 1'
  metric:
    fontFamily: Inter Variable
    fontSize: 20px
    fontWeight: 500
    fontFeature: '"tnum" 1'
rounded:
  input: 8px
  card: 16px
  badge: 20px
spacing:
  xs: 4px
  sm: 8px
  md: 12px
  lg: 16px
  xl: 24px
motion:
  default:
    duration: 150ms
    timingFunction: cubic-bezier(0.23, 1, 0.32, 1)
  popover:
    duration: 200ms
    timingFunction: cubic-bezier(0.23, 1, 0.32, 1)
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.input}"
    typography: "{typography.meta}"
  button-secondary:
    backgroundColor: "{colors.surface-muted}"
    textColor: "{colors.foreground}"
    rounded: "{rounded.input}"
    typography: "{typography.meta}"
  card:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.foreground}"
    rounded: "{rounded.card}"
    padding: 12px
  node-card:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.foreground}"
    rounded: "{rounded.card}"
    padding: 12px
    width: 300px
  inspector-drawer:
    backgroundColor: "{colors.surface-raised}"
    textColor: "{colors.foreground}"
    rounded: "{rounded.card}"
  select:
    backgroundColor: "{colors.surface-muted}"
    textColor: "{colors.foreground}"
    rounded: "{rounded.input}"
    height: 30px
  badge-success:
    textColor: "{colors.state.success}"
    rounded: "{rounded.badge}"
  badge-warning:
    textColor: "{colors.state.warning}"
    rounded: "{rounded.badge}"
  badge-danger:
    textColor: "{colors.state.danger}"
    rounded: "{rounded.badge}"
  preview-stage:
    backgroundColor: "{colors.preview-surround}"
---

# VeloCut 设计规范

本文件是 VeloCut 工作台（`frontend/`）视觉与交互的唯一依据，格式遵循 [DESIGN.md 规格](https://github.com/google-labs-code/design.md)：YAML 中的 token 是规范值，正文说明为什么这样定、怎么用。

- **状态**：2026-12-14 建立，基于 `main@fe5b6b0`。第一轮（颜色 token 与页面背景）、第二轮（节点画布布局与节点卡片）、第三轮（检查抽屉组件）、第四轮（空状态与预览区）已在分支 `design/round1-colors` 完成；之后的界面改动按文末「Change Process」执行。
- **基线**：VeloTrace 的 `docs/developer-guide/brand-and-ux-guidelines.md`。本文件只写 VeloCut 与它的差异和剪辑工具特有的规则；没写到的，按 VeloTrace 执行。
- **适用范围**：Web 工作台、Electron 外壳与 `pages/` 官网。不管成片里的 HUD 皮肤（见 `docs/HUD_DESIGN_RESEARCH.md`）。

## Overview

VeloCut 要做的事只有一件：把一堆骑行原片变成一部成片，其中有两道必须由用户拍板的闸门（分镜单、预览片）。界面规则从这一点推出：

1. **画面是主角。** 用户要判断镜头和调色，界面不和画面抢颜色，也不给画面带偏色。
2. **只有闸门需要用户决定。** 其余时间用户只需要知道“到哪一步了、是否正常”，不需要看到每个节点的全部细节。
3. **每屏只有一个下一步。** 主操作一眼可见，其余操作按需出现。

风格关键词：沉静、克制、像专业剪辑软件，与 VeloTrace 同属一个家族。VeloCut 只有深色主题（剪辑场景需要暗环境），这是有意的取舍，不是遗漏。

## Colors

颜色分三层，每层只做一件事：

| 层 | Token | 只用于 | 禁止用于 |
| --- | --- | --- | --- |
| 中性色 | `background` `surface*` `foreground` `muted-foreground` `border*` | 结构、文字、分隔 | 表达状态或强调 |
| 品牌色 | `primary` `primary-text` `on-primary` | Logo、每屏唯一的主操作、当前选中、焦点环、进度条、配乐 Drop | 装饰、普通标签、数据曲线 |
| 状态色 | `state.success` `state.warning` `state.danger` | 完成或通过、等待或警告、失败或错误 | 装饰、分类、品牌表达 |
| 数据色 | `data.*` | 遥测曲线和数值：速度与距离、心率、强度、踏频 | 界面 chrome |

规则：

- **中性色**取自 VeloTrace 深色主题（暖炭灰）。不用纯黑，也不用偏蓝的近黑（原来的 `#07080b`）；VeloTrace 的“禁止做法”里明确排除了冷灰。表面层级逐级提亮（`background` → `surface` → `surface-raised` → `surface-muted`），不靠阴影区分。
- **预览区周边**用 `preview-surround`（无色相的中性灰），不用暖炭灰，避免影响对画面颜色的判断。监看环境中性原则参考 ITU-R BT.2035 与 SMPTE ST 2080-3，具体明度是工作台的界面取舍。
- **品牌橙**保留 VeloCut 自己的 `#ff5a1f`，深色底上的文字用 `primary-text`。橙色按钮上的文字用 `on-primary`（深色），不用白字，因为白字对比度不足。
- **状态色只有三种。** 原来作为通用强调色的青色（`--accent-cyan`，现有引用最多）和紫色（`--accent-violet`）不再作为界面强调色。“已选中 / 激活”改用品牌橙，“信息”改用中性色。状态色数值沿用现有 `--accent-*-text`，迁移时不新增色值。
- **数据色**与 VeloTrace 的数据含义保持一致（速度和距离为蓝、心率为红、强度为琥珀、踏频为紫），只出现在遥测图表、HUD 同步控件和时间线的数据轨上。它们在 `surface` 上的对比度为：速度 4.75、强度 7.85、心率 4.34、踏频 4.31。用于曲线和色块没有问题（图形只需 3:1）；作为文字时，心率和踏频只能用于 18px 以上的数字，小字改用 `foreground` 并在旁边加一个色块标识。
- **单个面板或单张图最多 2 组色阶**；颜色带有含义时必须配图例。
- **组件里不写色值**，一律引用 CSS 变量或 Tailwind token；只有数据可视化代码可以例外。
- **代码映射**：`index.css` 中 `--canvas-bg` / `--surface-0` = `background`，`--surface-1` = `surface`，`--surface-2` = `surface-raised`，`--surface-3` = `surface-muted`，`--preview-surround`、`--on-accent-orange`、`--data-*` 与同名 token 对应；`--accent-emerald/amber/rose` 是三种状态色（文字用 `-text` 变体）。`--text-secondary` 与 `--text-muted` 目前都等于 `muted-foreground`。
- **交互元素的颜色**：开关打开、复选框、滑块、焦点环、文字链接、运行中状态都用品牌橙；面板里的次要实心按钮用 `surface-muted` 底加边框，不再用彩色底。
- **页面背景**沿用 VeloTrace 的做法：只保留一道低透明度的品牌色环境光（不超过 6.5%）和细颗粒；删除第二道青色光晕。

验收：正文对比度至少 4.5:1（用 `npx @google/design.md lint DESIGN.md` 检查 token）；截图转灰度后层级仍然清楚。

## Typography

工作台按阅读顺序区分层级，继承 VeloTrace 的字体与数字样式。

| 用途 | 字号与字重 | 实现 |
| --- | --- | --- |
| 抽屉、面板标题 | 16px / 500 | `text-base font-medium` |
| 分区、时间线面板标题 | 14px / 500 | `text-sm font-medium` |
| 正文、表单标签、按钮、选择器 | 13px / 400，按钮 500 | `text-meta` |
| 说明、提示、次要信息与紧凑辅助操作 | 12px / 400，按钮 500 | `text-xs` |
| 徽章、轨内标签、刻度数字 | 11px / 500 | `text-micro font-medium` |
| 时长、镜头数、LUFS、BPM、拍点误差等关键读数 | 20px / 500 | `text-metric font-medium tabular-nums` |

抽屉可见文字中 11px 占比不超过 25%。轨内读数按轨内标签排版，数值详情使用关键读数。

- 字体用 Inter Variable，中文回落到系统 UI 字体（PingFang SC / Microsoft YaHei / Noto Sans SC）。开启 `ss01`。
- **字重只用 400 和 500**；600 只给 `kpi` 这类主数字。按钮、标签、标题都不用 600 / 700。
- **最小字号 11px**，只用于表中最小一档。
- 数字一律用等宽数字（`tabular-nums`），包括时间码、帧率、LUFS、镜头时长，避免跳动时左右晃。
- 单位比数字小一级，颜色用 `muted-foreground`。
- 标题用句首大写，不用 Title Case 或全大写；句子中间不加粗。

## Layout

**工作台外壳**

- 视图切换水平居中，模式标签不遮挡。环境版本移入“关于 / 环境”，删除期次放在选择器旁的更多菜单末尾，用危险色标明后果，保留原确认流程。
- 1024×700 下顶栏与底栏不重叠、不换行，紧凑时图标按钮保留提示与可访问名称。更窄窗口为预览区保留最小高度。

**节点画布**

- **节点卡片**保留阶段名、一个关键数字和状态。素材与成片保留缩略图，运行时显示进度。混剪和爬坡沿用两行排布与现有卡片尺寸、坐标。
- **完成状态退到背景**。已完成或已批准用带可访问名称的中性对勾，卡片与连线去掉绿色，不再显示完成徽章。只有待审批的闸门用 `warning`，执行中用品牌橙，运行失败用 `danger`。未开始、已中止、退回与辅助读数保持中性，选中与焦点仍按交互规则显示。
- **顶栏跟随当前待审内容**。闸门 1 有待审分镜或赛段时显示「审批分镜」或「审批赛段」，打开闸门 1 抽屉。闸门 1 已通过且闸门 2 有对应的待审预览时显示「审片」，打开 QA 抽屉。进入抽屉不直接批准。运行进度、派生生成和其余状态的原操作保留。
- **顶栏与当前工作区只突出一个主操作**。卡内快捷批准使用次要按钮并保留二次确认。审批抽屉打开后，顶栏让出主操作。没有意见时突出可用的批准按钮，有意见时保留退回为主操作。生成封面图使用次要按钮，避免分散审片时的注意力。
- 节点标题和关键数字用 14px，其余文字不小于 12px。单独运行按钮只在悬停、键盘聚焦或选中时出现，隐藏时不占位置。运行失败时直接在读数位置显示原因摘要和次要按钮「重试」，悬停可读完整原因。重试只触发对应节点或失败的派生项。
- **派生画布**。四项任务等距竖排，左侧成片和右侧审批与整列垂直居中，平滑曲线从成片右侧的同一出口经各任务依次接入审批左侧的四个端口，审批向下直连发布包目录。
- **首屏布局**（1440×900 与 1280×800，`fitView` 之后）：整张图在画布中占用的高度不少于 60%，缩放比例不低于 0.9。做不到时调整节点排布（例如按阶段分两行、闸门单独一行），**不靠缩小来塞下**。
  - 改前实测：缩放 0.65～0.69，纵向只占 31%，节点正文 11–12px（屏幕上只有 7–8px）。
  - 第二轮之后：分成“准备”（素材 → 体检／音乐 → 分镜 → 闸门 1）和“制作交付”（渲染 → QA／闸门 2）两行，缩放约 1.0，纵向占 70%，屏幕上最小字号约 12px。1280×800 下缩放 0.89，略低于目标。
  - 第五轮之后：列间距从 40px 收到 32px，整图宽度从 1328 降到 1304。1280×800 下缩放 0.91、纵向占 71%；1440×900 下缩放 1.02、纵向占 71%。
- **1280×800 也按同一指标验收**（缩放不低于 0.9、纵向不少于 60%）；这一尺寸下限制缩放的是宽度，所以要控制整图宽度，而不是压缩节点。
- 已有的 `fitView`、MiniMap、缩放控件保留。MiniMap 只在节点超出一屏时显示；首次加载和“自适应”按钮使用同一个 padding（0.08）。
- 闸门节点要在视觉上与普通阶段节点区分开（形状或位置不同），不能只靠颜色区分。现在的做法是：两个闸门都在各自那一行的末端，并加一圈外框（`data-kind="gate"`），转成灰度后依然能分辨。

**检查抽屉**

- 抽屉顶部放标题、关键指标（每行不超过 4 个）与主操作。04 按调色、HUD、音频、导出分为四个页签，标题下方的页签条支持左右键，暂不可用项置灰。主要参数在 1440×900 首屏可见。
- 各组用标题和留白分隔，组头提供折叠箭头与适用的组重置，高级项默认收起。数字输入保留直接编辑，支持横拖标签、Shift 细调、双击回到默认值与单项重置。重置只改变编辑值，沿用现有保存逻辑。
- 02 镜头行显示序号、缩略图、幕、时长、误差、评级、预览原片和更多菜单。点击或聚焦后按回车展开，同一时间只展开一个，批量多选保留。1440×900 首屏容纳至少 8 行。
- **每个镜头卡片只露出一个主操作**，其余操作收进“更多”菜单。用留白分组，少画边框盒子，不出现卡片套卡片。
- 徽章和标签内容不换行；放不下就截断并给出提示，不能把字挤成竖排。

**影院时间线**

- 保留“左预览、右建议、下轨道”的结构。矮窗口将空建议缩成一行，合成演示标识与轨道错开。
- 标尺每秒一格，每五秒加长、提亮并标时，长片按缩放抽稀。配乐上沿按真实起播时间与强拍间隔画中性刻度，Drop 加长并用品牌橙，数据缺失时不推测。
- 切点误差不超过 20ms 用中性对勾，超过时用警告色与另一种形状，悬停显示带符号的毫秒数。拆分、调序或变更时长、转场后，仅保留未受影响的前序切点误差，重新对齐后才显示新的误差。手动覆盖配乐起播点时，注明误差基于上次对齐。标尺评论点和建议卡片可双向定位。
- 镜头与配乐间保留 28px 速度轨，将各段原片映射到成片时间，使用 `data.speed` 曲线与同色低透明度填充，右端显示当前读数。没有数据时显示“本期未关联遥测”。
- 预览区没有画面时，显示当前草稿的封面帧或关键帧拼贴，加一句说明和一个主按钮，不显示大黑块。具体做法：
  - 加载中：草稿播放器在视频下面垫一层当前镜头的接触表帧，按预览框高度放大并轻微模糊；视频画出第一帧后自然盖住它。原先的黑块就出现在视频第一帧到达之前，网络越慢黑得越久。
  - 成片：`<video>` 的 `poster` 用 QA 抽帧的第一帧。
  - 还没有草稿：用第一段原片的首帧做模糊背景，叠加“还没有剪辑草稿”的空状态，主按钮“去生成分镜单”会切到节点画布并打开 02 抽屉。

## Elevation & Depth

- 卡片用细边框（`border`）加轻微内高光，不用厚阴影。
- 浮层（菜单、弹出框、对话框、悬浮工具栏）用 `surface-raised` 加一层浮层阴影；磨砂模糊只用在浮于运动内容之上的浮层。
- 不用发光、霓虹或渐变描边。

## Shapes

- 圆角：卡片 16px，输入框和按钮 8px，徽章 20px（与 VeloTrace 一致）。
- 嵌套圆角要同心：外层圆角 = 内层圆角 + 内边距。
- 图标统一用 Lucide 线性图标，一个按钮只放一个图标；只有图标的按钮必须有 `aria-label`。

## Motion

- 默认 150ms，菜单和弹出框 150–200ms，界面动效不超过 300ms，缓动统一用 `cubic-bezier(0.23, 1, 0.32, 1)`。
- 按钮按下时缩放到 0.97；可点击卡片悬停时只提亮边框，不上浮。
- 进出场使用可中断的 CSS 过渡，限 transform、opacity 和折叠高度，禁止 `transition: all`。悬停只改颜色或边框，150ms。行悬停、列表增删、键盘触发的动作和读数更新均不加动画。开启 `prefers-reduced-motion` 后取消位移和动画，保留状态信息。
- 抽屉从右侧 24px 处淡入，`@starting-style` 进场 220ms、退出 150ms，反向操作从当前位置继续。方向键换节点、Esc 关闭立即生效。
- 页签内容即时替换，仅指示条滑动 180ms。组和镜头行用 `interpolate-size: allow-keywords` 过渡高度与透明度 180ms，不支持时立即切换。
- 画布成片缩略图与时间线播放器以 React `ViewTransition` 共享画面，250ms。工作区交叉淡化 150ms，无对应缩略图时仅保留淡化。顶栏切换进入草稿，成片与审片入口打开对应预览。切回画布或进入审批时，若有未保存的时间线分镜改动，先允许返回继续编辑，避免切换视图丢掉草稿。
- 切点标识出现、闸门进入等待时用 `anim-pop` 弹出一次（300ms），随后静止。运行中保留旋转描边和连线流动，加载提示用 `anim-delayed-fade`。
- 长任务（渲染、导出）的进度自动更新，不需要用户刷新；极快的请求不显示加载动画，避免闪烁。

## Voice & Content Strategy

- 界面文案用中文，说明结果，不说过程。例如写“已通过 · 10 镜”，不写“Agent 已执行完成并返回结果”。
- 不用 emoji。
- 合成数据、演示数据必须明确标注，不能冒充实拍数据或真实遥测。

## Components

- **按钮**：每屏只有一个 `button-primary`；其余用 `button-secondary`、ghost 或图标按钮。破坏性操作用 `state.danger` 文字或描边，不用实心红。状态色（绿、琥珀、红）不做实心按钮底色。
  - 主按钮：闸门批准、解决当前警告的首选操作（如“按标准平面继续编排”“重新加载”）、HUD 双点校时核验、对话框里的确认。
  - 次要按钮：面板里的保存预设、检测类操作、警告里的备选操作，以及越过警告继续的操作（“仍然批准”，刻意加一点摩擦）。
  - 字重统一 500（`font-medium`）。
  - 次要按钮一律用 `ui.tsx` 的 `SecondaryButton`，不在 className 里手写 `surface-muted` 底加边框的组合。尺寸三档：`md`（13px，默认高 30px）、`sm`（12px）、`xs`（12px，更紧凑）；调用处只传布局类（`w-full`、`shrink-0`、块状按钮的纵向内边距）。
- **选择器**：一律使用 `ui.tsx` 的 `Select` 组件，不直接写裸 `<select>`。组件内部仍是原生 select，以保留键盘操作和读屏行为；外观由 `.studio-select` 统一定义（30px 高、13px 字、`surface-muted` 底、8px 圆角、橙色焦点环）。调用处只传布局类（宽度、`flex-1`、`min-w-0`、截断、等宽字体）。放在网格里时，列宽用 `minmax(0,1fr)`，否则长选项会把下拉框撑出容器。选项来自会增长的数据（期次、VeloTrace 活动、BGM、成片、原片、HUD 皮肤）时，用 `SelectOptions` 渲染：超过 7 项且能分出至少两组时自动改成原生 `optgroup` 分组，组名带数量；不满足条件时保持平铺。分组依据：期次和 VeloTrace 活动按年月，BGM 按场景，成片按类型（终版、预览、竖版、其他），原片按素材评级（高光、备选、建议跳过、未评级），HUD 皮肤按画幅。用分组而不加搜索框，是为了保留原生下拉的键盘操作和读屏行为。
- **更多菜单**：卡片只露出一个常驻主操作（镜头卡片是“预览原片”），其余收进 `MoreMenu`。菜单支持方向键移动、Escape 关闭并把焦点还给触发按钮；Escape 只关菜单，不会连带关闭外层抽屉。删除放在菜单最后。可撤销的镜头删除以红色标明“可撤销”，不弹确认框；期次删除仍须确认。
- **状态徽章**：只有 `badge-success`、`badge-warning`、`badge-danger` 和中性徽章四种；背景用对应颜色 12% 左右的透明度。徽章文字一律不换行（`whitespace-nowrap shrink-0`）。素材评级：高光用成功色，备选用中性，建议跳过用警告色（不用危险色）。
- **类名合并**：`cn()` 已经登记项目自定义的字号类 `text-micro`、`text-meta`、`text-item`、`text-metric`。新增自定义字号时也要登记，否则 tailwind-merge 会把它当成文字颜色删掉；“备选 58”被挤成竖排就是这个原因。
- **闸门审批**：批准前先汇总本次要放行的内容（镜头数、时长、BGM、HUD 开关）；能撤销的步骤优先提供撤销，不用确认弹窗打断；渲染终版这类不可逆、耗时的操作必须二次确认：终版渲染按钮会先弹出确认框，汇总输出规格、两道闸门的状态和 HUD 设置，默认焦点在“取消”上。
- **空状态**：首次使用时显示一个大图标、一句话和一个主按钮；筛选后没有结果时只显示一行次要文字。空状态的按钮要把用户直接带到能解决问题的地方（例如没有草稿时打开 02 分镜），而不是只说明原因。首次使用引导里的步骤编号用中性色的数字，不用“STEP”这类全大写的装饰标签。

## Do's and Don'ts

| 不要 | 应该 |
| --- | --- |
| 纯黑或偏蓝的近黑底色 | 暖炭灰 `background` / `surface` 逐级提亮 |
| 青、紫等颜色当作通用强调色 | 选中和激活用品牌橙，信息用中性色 |
| 引入本文件 token 以外的新颜色 | 先在本文件中增加 token 并写明用途，再使用 |
| 渐变、发光、霓虹、厚阴影 | 细边框加明度层级；页面只保留一道品牌色环境光 |
| 卡片套卡片、处处画边框 | 用留白和标题分组 |
| 一行 6 个图标按钮 | 一个主操作，其余收进“更多”菜单 |
| 裸 `<select>` | `ui.tsx` 的 `Select` 组件 |
| 600 / 700 字重用在文字和按钮上 | 400 / 500；600 只给主数字 |
| 小于 11px 的字号；节点正文小于 12px | 按 Typography 的字号层级 |
| 预览区空着显示大黑块 | 封面帧或关键帧加一句说明 |
| emoji、Title Case、句中加粗 | 句首大写的纯文字 |
| 改版时顺手删除现有功能 | 只改点名的范围，功能保持不变 |

## Audit Baseline

基数于 2026-12-14 在 `main@fe5b6b0` 的 `frontend/src` 上统计（只统计 `.ts` / `.tsx`，不含 `index.css`）。迁移期间这些数字**只降不升**。

| 指标 | 基数 | 第一轮后 | 第三轮后 | 第 11 轮后 | 目标 | 统计命令（在 `frontend/src` 下执行） |
| --- | --- | --- | --- | --- | --- | --- |
| 组件内硬编码 hex | 24 | 12 | 12 | 12 | 只剩例外 | `grep -rEo '#[0-9a-fA-F]{6}\b\|#[0-9a-fA-F]{3}\b' --include='*.ts' --include='*.tsx' . \| wc -l` |
| 组件内 `rgb()` / `rgba()` | 11 | 0 | 0 | 0 | 0 | `grep -rEo 'rgba?\(' --include='*.tsx' . \| wc -l` |
| `accent-cyan` 引用 | 206 | 0 | 0 | 0 | 0（数据色改用 `--data-*`） | `grep -rEo 'accent-cyan' --include='*.ts' --include='*.tsx' . \| wc -l` |
| `accent-violet` 引用 | 24 | 0 | 0 | 0 | 0（踏频改用 `--data-cadence`） | 同上，换成 `accent-violet` |
| `accent-orange` 引用 | 101 | 174 | 178 | 154 | — | 只作对照，不设目标 |
| `ui.tsx` 以外的裸 `<select>` | 23 | 23 | 0 | 0 | 0 | `grep -rE '<select' --include='*.tsx' . \| grep -v components/ui.tsx \| wc -l` |
| 状态色实心按钮 | 15 | 15 | 0 | 0 | 0 | 人工核对：`bg-(--accent-emerald\|amber\|rose)` 作为按钮底色 |
| SVG 小于 11 的 `fontSize` | 3 | 3 | 0 | 0 | 0 | `grep -rEo 'fontSize="([0-9]\|10)"' --include='*.tsx' . \| wc -l` |
| `font-semibold` / `font-bold` | 21 | 21 | 0 | 0 | 只留主数字 | `grep -rEo 'font-(semibold\|bold\|extrabold)' --include='*.tsx' . \| wc -l` |
| 自定义阴影或发光 | 14 | 10 | 10 | 0 | 只留浮层阴影 | `grep -rEo 'shadow-\[\|drop-shadow\|glow' --include='*.tsx' . \| wc -l` |
| 小于 11px 的字号 | 1 | 1 | 0 | 0 | 0 | `grep -rEo 'text-\[(9\|10\|10\.5)px\]' --include='*.tsx' . \| wc -l` |
| `ui.tsx` 以外手写的次要按钮样式 | — | — | 25 | 0 | 0（第五轮后 0） | `grep -rE 'className="[^"]*border-\[var\(--border-default\)\][^"]*bg-\[var\(--surface-3\)\]' --include='*.tsx' . \| grep -v components/ui.tsx \| wc -l` |
| `text-micro` 引用 | 201（第五轮后） | — | — | 19 | ≤100 | `grep -rEo 'text-micro' --include='*.tsx' . \| wc -l` |

第二轮只改布局和节点卡片，表中各项计数不变（`accent-orange` 引用从 174 降到 167）。

**允许的硬编码色值**：Logo 的品牌色（`App.tsx` 里的 `VeloCutLogo`）和成片 HUD 主题色（`InspectorDrawer.tsx` 的 `accent_hex` 与 `RenderExportPanel.tsx` 的 HUD 颜色回退值）属于产品数据，不是界面配色，不计入目标。

**已知遗留，按轮处理**：
- 第三轮已处理：实心状态色按钮、HUD 同步图事件点（改为圆形、方形、菱形区分，下方候选标签带同样的形状，充当图例）、8px 刻度文字（改为 11）、9px 时间标签。
- 第五轮已处理：长下拉框分组（`SelectOptions`）、次要按钮组件（`SecondaryButton`）、1280×800 首屏缩放。
- 仍有少量次要按钮用了其他写法（例如 `bg-(--text-primary)/[0.03]` 半透明底），不在上表统计范围内，后续改到这些面板时顺手换成 `SecondaryButton`。

## Change Process

改动界面时，人和 AI 都按这个流程执行：

1. **先读本文件。** 只有在本文件或 VeloTrace 规范中找得到依据的改动才做；找不到依据时，先改本文件并说明理由，再改代码。
2. **分轮改，每轮只改点名的范围**，建议顺序：① 颜色 token 与页面背景；② 节点画布布局与节点卡片；③ 检查抽屉组件（选择器、镜头卡片、徽章）；④ 空状态与预览区。每轮都不删除现有功能。
3. **每轮重跑 Audit Baseline 的命令**，相关数字必须下降、其余不得上升；同时运行 `npx @google/design.md lint DESIGN.md`，不得出现 error。
4. **截图验收**：固定在 1440×900 下截画布、时间线、检查抽屉、空状态四屏，与改前截图和 VeloTrace 对应页面并排对比；每轮最多返工 3 次，仍不达标就回到第 1 步修改规范。
5. 规范本身有改动时，在下方「变更记录」中写明日期、改了什么、原因。

## Sources

| 来源 | 用到的结论 | 证据性质 |
| --- | --- | --- |
| VeloTrace `docs/developer-guide/brand-and-ux-guidelines.md` | 中性色、字号、圆角、动效、禁止冷灰、MetricPill 每行最多 4 个、空状态 | 姊妹项目正式规范 |
| [google-labs-code/design.md](https://github.com/google-labs-code/design.md) | 文件格式、lint / diff 命令 | 官方仓库，已核对 README |
| X @reallychurjan 2026-12-07（拆解 Cursor / Linear / Raycast 的 DESIGN.md） | 品牌色只用于主操作和焦点；中性色、强调色、语义色三层分工 | 第三方整理，色值未核对官方 |
| X @xulijian1994 2026-12-10（转述 @isaacdsign） | 单一品牌色；深色用深灰不用纯黑；对比度至少 4.5:1；灰度测试 | 二手转述 |
| X @EXM7777 2026-12-09、@strongeron 2026-12-08 | 先定基线再改；禁用清单；确定性计数只降不升；截图验收 | 个人经验，效果数据未核实 |
| X @ComfyUI 2026-12-08 | 默认隐藏节点细节，按需展开 | 官方产品发布 |
| 社区流传的 Claude 组件设计规范（X @ohayou792） | 最小 11px；每图最多 2 组色阶；同一行最多 4 个方框 | 社区流传，未经官方证实 |
| 2026-12-14 线上演示实测（1440×900） | 画布缩放 0.65～0.69，纵向占 31%，节点正文 11–12px；“备选 58”徽章换行成竖排 | 实测。建立本文件时误记为缩放 1.0、纵向约 40%（当时自适应还没执行），已更正 |

## 变更记录

- 2026-12-14：建立本文件。起因是用户要求参照 VeloTrace 规范化地优化 VeloCut 的设计与交互，而不是无约束地改。
- 2026-12-14：完成第一轮（颜色 token 与页面背景），分支 `design/round1-colors`。新增 `border-default` token，以对应代码里已有的三级边框；写明 CSS 变量与 token 的对应关系、交互元素统一用品牌橙、允许的硬编码色值和遗留项。
- 2026-12-14：完成第二轮（节点画布布局与节点卡片）。更正改前的实测数据；节点卡片规则补充“素材和成片节点保留缩略图”这一例外，以及节点字号、运行按钮的显示规则；写明两行布局和闸门双圈外框的做法。
- 2026-12-14：完成第三轮（检查抽屉组件）。选择器规则由“不用原生 select”改为“统一用 `Select` 组件（内部仍是原生 select）”，理由是原来的问题在于外观不统一，原生控件本身的键盘和读屏行为值得保留；`select` 高度 token 由 32px 改为 28px，与工作台里已有的下拉框保持一致；新增 `MoreMenu`、按钮角色划分、徽章不换行、`cn()` 登记自定义字号、终版渲染确认框等规则。
- 2026-12-14：完成第四轮（空状态与预览区）。补充预览区加载中、成片和无草稿三种情况的具体做法，以及空状态按钮要直达解决位置的要求。
- 2026-12-14：完成第五轮（第四轮后的三项遗留），分支 `design/round5-leftovers`。选择器“超过 7 项提供分组或搜索”落实为原生 `optgroup` 分组，不做搜索框；新增 `SecondaryButton` 规则和统计项；首屏指标扩展到 1280×800，并写明这一尺寸受宽度限制。
- 2026-12-14：第6轮，拉开标题、表单和读数层级，减少小字。选择器与默认次要按钮改为 13px 字、30px 高，新增小字计数。
- 2026-12-14：第7轮，用刻度、误差形状和速度轨对齐声画，评论可定位到帧。明确预览周边中性与亮度选择的依据。
- 2026-12-14：第8轮，把调色、HUD、音频、导出拆为页签，用折叠组和单行镜头减少滚动，补充数字微调交互。
- 2026-12-14：第9轮，定义可打断的抽屉、折叠和视图过渡，减少高频操作干扰并适配减少动态效果偏好。
- 2026-12-14：第11轮，收起环境信息和期次删除操作，给居中的视图切换与窄窗口播放器留足空间。
- 2026-12-15：保留混剪的两行布局与节点尺寸。为区分主流程、成片派生和爬坡挑战，补充工作流切换、逐项审批和赛段范围选择规则。检查抽屉使用不透明底色，避免缩略图影响画面判断。
- 2026-12-15：按「加回来」的决定，在两行画布上恢复中性完成对勾、顶栏待审入口和卡内失败重试，便于直接找到当前需要处理的步骤。派生审批改为左侧分口汇入，避免上下绕线和交叉。
- 2026-12-15：按「改成竖排」的决定，将四个派生任务排成一列，消除成片到预告和文案的上下绕线。

## 工作流与审批

- 新建期次在混剪、爬坡挑战间选择。爬坡固定启用赛段 HUD，隐藏混剪模式与自动配乐。已有期次在画布上方切换主流程与派生，缺少可用成片时禁用派生并显示原因。两张画布复用卡片、缩放、闸门外框、抽屉和进度反馈。
- 派生审批按文件排列预览、状态与意见，主操作为本次生成。逐项通过、退回和重跑用次要按钮。旧成片的历史版本须有文字标记，发布包单列当前来源的通过项。
- 赛段抽屉用海拔剖面、两个可聚焦的范围手柄与候选列表选段。用品牌橙标识选区，方向键每次调整 1 秒，Shift 加方向键调整 0.1 秒，Esc 优先撤销当前范围编辑。起止、覆盖率和按时序排列的片段与统计一同复核，再放行闸门 1。缺遥测或未校时时可直接回到体检与校时。
- 爬坡的时间线保留定位、看片与预览审批，裁切与剔除统一从「调整赛段」返回选段抽屉。终版确认框显示赛段名、已批预览和音轨，默认聚焦取消。演示标识下方的轨道区域计入避让高度，避免遮挡配乐轨标签。
