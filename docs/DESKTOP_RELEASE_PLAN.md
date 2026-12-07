# VeloCut × VeloTrace 桌面版发布改造方案

- **状态**：2026-12-03 用户确认 D1、D2、D4、D6 并要求开始执行；2026-12-06 用户把界面形态改为 Electron 独立窗口（D1a，取代 D1）；实施进度见第 9 节。
- **适用范围**：VeloCut（本仓库）与 VeloTrace（`~/Documents/Biking/Bike route/velotrace`，Endurain v0.21.0 的 AGPL-3.0 分支）。
- **用户目标（原话要点）**：两个项目上线 GitHub，用户直接下载 Release 安装到本机；数据全存用户本地；支持 macOS 和 Windows；两个都装时可以互相联动。
- **标记说明**：「已查证」= 本次读代码确认；「AI 建议」= 待用户决定的推荐；「待验证」= 需要原型实测。

## 1. 目标与验收标准

| # | 验收项 | 说明 |
| --- | --- | --- |
| A1 | 下载即用 | 从 GitHub Release 下载 mac `.dmg` / Windows 安装程序，双击安装，无需 Docker、Python、Node、FFmpeg、PostgreSQL |
| A2 | 数据在本地 | 用户数据只写到用户数据目录（或用户自选的素材库），卸载/升级不丢数据；服务只监听 `127.0.0.1` |
| A3 | 双平台 | macOS（arm64 必选，x64 待定）与 Windows x64 均完成安装、启动、核心流程冒烟 |
| A4 | 独立可用 | 只装其中一个时功能完整，联动入口隐藏或提示安装/启动另一个 |
| A5 | 自动联动 | 两个都装时无需手填地址/端口：VeloTrace →「用这次骑行剪 vlog」、VeloCut 导入 ride-package、浏览器桥接（高光片段、成片回传）全部可用 |
| A6 | 可升级 | 新版本覆盖安装后自动迁移数据，迁移前自动备份 |
| A7 | 合规 | 仓库与安装包不含个人数据、密钥、无分发许可的音乐；许可证与第三方声明齐全 |

## 2. 现状差距（已查证）

### 2.1 VeloTrace

| 问题 | 证据 | 影响 |
| --- | --- | --- |
| 依赖 Docker 启动 | README 只有 Docker Compose 方式；`docker/start.sh` 负责建目录、迁移、启动 `uvicorn ... --host 0.0.0.0 --port 8080` | 普通用户无法安装 |
| 只支持 PostgreSQL | `backend/pyproject.toml` 仅 `psycopg`；README 标 PostgreSQL 18；33 个迁移脚本中约 50 处 `op.execute` 原生 SQL | 必须随包提供数据库 |
| 路径默认值为容器路径 | `core/config.py`：`FRONTEND_DIR=/app/frontend/dist`、`BACKEND_DIR=/app/backend`，`DATA_DIR/LOGS_DIR/FILES_DIR` 由其派生 | 需改为用户数据目录 |
| 示例密钥固定 | `.env.example` 含固定 `SECRET_KEY`、`FERNET_KEY` | 桌面版必须每台机器首启生成 |
| 联动地址写死 | `VELOCUT_URL` 只在启动时读一次，并写入 CSP `connect-src`（`core/middleware.py:149`） | 端口变化即失效 |
| Windows 依赖 | `python-magic` 需要系统 libmagic | Windows 上需替换或随包附带 |
| 可选组件 | Redis、S3 为可选，默认 `memory://` / `local://` | 无需处理 ✅ |
| 联网资源 | 底图（CyclOSM / Esri）、Terrarium DEM 在线加载 | 不影响“数据在本地”，需在文档说明 |
| 远端 | `origin` 指向上游 `endurain-project/endurain` | 需新建自己的仓库 |

### 2.2 VeloCut

| 问题 | 证据 | 影响 |
| --- | --- | --- |
| 硬件编码只认 VideoToolbox | `config.py::_detect_hw_encoders` 只匹配 `videotoolbox`；6 个模块共 13 处引用 | Windows 无硬件加速，部分路径可能直接失败 |
| HUD 字体写死 macOS 系统字体 | `hud_renderer.py` 使用 `/System/Library/Fonts/*.ttc` | Windows 字体缺失、排版变化 |
| 废纸篓写死 macOS | `qa_publish.py:1258` `TRASH_DIR = ~/.Trash`，用 `shutil.move` | Windows 上行为错误 |
| 数据在程序目录 | `config.py`：`EPISODES_DIR`、`ASSETS_DIR` 均位于 `WORKSPACE_ROOT` | 安装目录只读/升级覆盖会丢数据 |
| 启动器为 bash | `start_studio.sh` | Windows 不可用 |
| 依赖系统 FFmpeg / Python | README 环境基线 | 需随包附带 |
| 联动地址写死 | `velotrace_link.py` 默认 `http://localhost:8080` | 端口变化即失效 |
| 无许可证、无远端 | 仓库无 `LICENSE`，`git remote` 为空 | 发布前必须补 |
| 曲库合规 | `assets/bgm/` 20 个 mp3，`LICENSES.md` 登记 16 首；未登记的 4 首为 NCS 曲目 | NCS 曲目不能随包分发 |
| 个人数据入库 | `episodes/2026-11-21_骑行Vlog/01_analysis/*.json` 已提交；`REQUIREMENTS.md`、`AGENTS.md` 等含 `/Users/liyongxing/...` | 公开前必须清理 |

## 3. 目标架构

### 3.1 形态选择

| 方案 | 做法 | 优点 | 缺点 |
| --- | --- | --- | --- |
| **A. 托盘启动器 + 系统浏览器**（AI 建议） | PyInstaller 打包后端；小型托盘程序负责启停服务、打开浏览器、显示状态 | 现有 Web 界面与浏览器桥接设计基本不动；工作量最小 | 界面在浏览器标签里，不像“原生 App” |
| B. Tauri 窗口 + Python sidecar | WebView 加载本地服务 | 原生窗口、内置更新与深链 | 页面源变化，桥接 CORS / CSP 要重做；Rust 工具链 |
| C. Electron | 同 B | 生态成熟 | 包体积大（每个 +150MB 左右） |

建议第一版用 A，界面形态以后可以无损升级到 B（后端与数据层不受影响）。

### 3.2 安装后的结构

| 项 | VeloCut | VeloTrace |
| --- | --- | --- |
| 程序 | 启动器 + Python 后端（PyInstaller onedir）+ `web/` 静态产物 + FFmpeg/FFprobe | 启动器 + Python 3.13 后端 + `frontend/dist` + 便携 PostgreSQL |
| 用户数据目录 | mac `~/Library/Application Support/VeloCut/`；Win `%APPDATA%\VeloCut\` | mac `~/Library/Application Support/VeloTrace/`；Win `%APPDATA%\VeloTrace\` |
| 数据内容 | `settings.json`、默认素材库 `library/episodes/`（可改到外置盘）、缓存、日志 | `pgdata/`、`data/`（活动文件、媒体、缩略图）、`logs/`、`secrets.json`（首启生成） |
| 默认端口 | 8765（占用时顺延） | 8080（占用时顺延） |
| 监听地址 | 仅 `127.0.0.1` | 仅 `127.0.0.1` |

### 3.3 启动流程（以 VeloTrace 为例）

```mermaid
flowchart TD
    S[用户打开 VeloTrace] --> L{已有实例在运行?}
    L -- 是 --> O[打开浏览器到已有地址]
    L -- 否 --> D[确定用户数据目录]
    D --> K{首次启动?}
    K -- 是 --> G[生成 SECRET_KEY / FERNET_KEY<br/>initdb 创建 pgdata]
    K -- 否 --> P
    G --> P[启动便携 PostgreSQL<br/>127.0.0.1 随机端口]
    P --> B{有待执行迁移?}
    B -- 是 --> BK[pg_dump 备份到 backups/] --> M[alembic upgrade head]
    B -- 否 --> U
    M -- 失败 --> E[停止并提示，保留备份与日志]
    M -- 成功 --> U[启动 uvicorn 127.0.0.1:端口]
    U --> R[写入实例登记文件] --> O
```

退出时：删除登记文件 → 停 uvicorn → `pg_ctl stop -m fast`。

## 4. 联动设计

### 4.1 实例发现

- 两个程序共用一个登记目录：mac `~/Library/Application Support/Velo/instances/`，Win `%APPDATA%\Velo\instances\`。
- 启动后写 `velocut.json` / `velotrace.json`：

```json
{ "app": "velotrace", "version": "0.22.0", "url": "http://127.0.0.1:8080", "pid": 12345, "contract": { "ride-package": 1 }, "started_at": "..." }
```

- 读取方先校验 pid 存活，再请求对方健康检查接口（返回 `app` 与契约版本），两者都通过才算可用。
- 环境变量 `VELOTRACE_URL` / `VELOCUT_URL` 保留为显式覆盖，优先级最高（兼容现有部署方式）。

### 4.2 调用时序

```mermaid
sequenceDiagram
    participant U as 用户浏览器
    participant T as VeloTrace 后端
    participant C as VeloCut 后端
    participant R as 登记目录
    U->>T: 打开活动页
    T->>R: 读取 velocut.json 并健康检查
    T-->>U: 可用则显示「用这次骑行剪 vlog」（带 VeloCut 地址）
    U->>C: 打开 VELOCUT/?velotrace_activity=ID
    C->>R: 读取 velotrace.json
    C->>T: 本地免登录取令牌 → GET /api/v1/activities/{id}/ride-package
    T-->>C: ride-package v1
    Note over U,C: 浏览器桥接：VeloTrace 页面直连 VeloCut /api/bridge/*
```

### 4.3 需要改的点

| 项 | 改法 |
| --- | --- |
| VeloTrace 入口按钮 | 由“启动时读 `VELOCUT_URL`”改为“请求时动态发现”；前端通过新接口获取 VeloCut 地址，不可用时隐藏或提示 |
| VeloTrace CSP | `connect-src` 放行 `http://127.0.0.1:*` 与 `http://localhost:*`（仅本机），不再依赖固定 `VELOCUT_URL` |
| VeloCut 读取 VeloTrace | `velotrace_link.py` 默认地址改为“环境变量 → 登记文件 → 默认 8080” |
| VeloCut 桥接白名单 | 已放行本机任意端口（`velotrace_bridge.py`），保持不变 |
| 对方未启动 | 第一版：提示“请先打开 VeloCut / VeloTrace”；后续可注册 `velocut://`、`velotrace://` 自定义协议直接唤起 |
| 契约版本 | 登记文件与健康检查均带契约版本；版本不兼容时提示升级，不尝试调用 |

## 5. 分阶段实施

```mermaid
flowchart LR
    P0[P0 发布准备<br/>许可/隐私/仓库] --> P1[P1 数据目录与配置]
    P1 --> P2[P2 VeloTrace 去 Docker]
    P1 --> P3[P3 VeloCut 跨平台]
    P2 --> P4[P4 联动自动发现]
    P3 --> P4
    P4 --> P5[P5 打包与 CI]
    P5 --> P6[P6 测试与首发]
```

P2 与 P3 可并行。

### P0 发布准备（先做，不依赖代码改造）

- [ ] VeloCut 选定许可证（见第 6 节 D3），新增 `LICENSE`、`THIRD_PARTY_NOTICES.md`。
- [ ] 曲库随包（D4 已决定）：16 首 CC0 / CC-BY 曲目随包并写入署名；NCS 4 首不进仓库、不进安装包（见 6.3）。
- [ ] VeloCut 公开仓库去除个人数据：已提交的 `episodes/` 分析文件、文档中的本机绝对路径。推荐新建干净仓库导入当前代码（不带历史）；如需保留历史则改写历史（需单独授权）。
- [ ] VeloTrace 新建自己的 GitHub 仓库并推送（不推上游）；按上游 `TRADEMARK.md` 核对名称、图标、关于页中对 Endurain 的表述；保留 AGPL 全文与上游版权声明。
- [ ] 两边 README 增加“隐私：数据只在本机；地图/地形在线加载”说明。

**完成标准**：两个仓库可以公开且不泄露个人数据；许可证文件齐全。

### P1 数据目录与配置（两边各自）

- [ ] 新增统一的“应用目录”模块：区分程序资源目录（只读）与用户数据目录（可写），开发模式仍可使用仓库目录。
- [ ] VeloCut：`EPISODES_DIR`、缓存、日志、`.env` 迁到用户数据目录；新增“素材库位置”设置（可指向外置盘）；`ASSETS_DIR` 中曲库/预设为只读资源，用户自添曲目放数据目录。
- [ ] VeloCut：现有开发者首次运行桌面版时，提供“导入现有 episodes 目录”或“直接把素材库指向现有目录”，不复制大文件。
- [ ] VeloTrace：`BACKEND_DIR/FRONTEND_DIR/DATA_DIR/LOGS_DIR` 由启动器注入；`docker/start.sh` 的建目录逻辑移到 Python 启动代码，Docker 路径保持兼容。
- [ ] VeloTrace：首启生成 `SECRET_KEY`、`FERNET_KEY` 写入 `secrets.json`（仅当前用户可读）；默认开启 `LOCAL_AUTO_SIGN_IN_USERNAME` 单用户模式。

**完成标准**：两边在源码模式下用“桌面配置”启动，所有写入都落在用户数据目录。

### P2 VeloTrace 去 Docker（风险最高）

- [ ] **原型（待验证）**：便携 PostgreSQL 的来源选型——候选为 EDB 官方 Windows zip、社区维护的跨平台嵌入式二进制、`pgserver` 类 Python 包。验证项：mac arm64/x64 与 Windows x64 是否都有、版本是否满足项目要求（README 写 18，需确认实际是否用到 18 专有特性）、许可证（PostgreSQL License，可分发）。
- [ ] 启动器实现 3.3 节流程：initdb、随机端口、只监听本机、迁移前 `pg_dump` 备份（保留最近 N 份）、优雅退出。
- [ ] Windows 依赖：替换或随包附带 libmagic；检查 `timezonefinder`、`staticmap`、`psycopg[binary]` 等的 Windows 轮子。
- [ ] 后台任务（APScheduler）在单进程下正常运行；`DEPLOYMENT_PROFILE` 使用 local。
- [ ] Strava / Garmin 集成在本机地址下可用（Strava 回调域名填 `localhost`，README 已有说明，需实测）。

**完成标准**：在一台没有 Docker 的 mac 与 Windows 上，以源码 + 便携 PG 启动，完成导入 FIT/GPX、热力图、活动详情、骑行实况导出。

### P3 VeloCut 跨平台

- [ ] 编码器检测扩展为平台优先级：mac `videotoolbox` → Win `nvenc` / `qsv` / `amf` → `libx264` / `libx265`；每个编码器启动前试编码 1 帧验证，失败自动降级；13 处引用统一走一个编码参数函数。
- [ ] 随包附带开源字体（如 Inter、Barlow Condensed、JetBrains Mono 等，需确认 OFL 许可与现有 HUD 排版效果），`ttc_index` 逻辑改为按字体文件配置；对比 5 套 HUD 皮肤渲染截图。
- [ ] 废纸篓改用 `send2trash`（mac 废纸篓 / Windows 回收站），保留“需要确认、受保护版本不可删”的规则。
- [ ] 路径处理检查：中文路径、空格、Windows 盘符、`as_posix` 相对路径逻辑、ffmpeg filter 中的路径转义（Windows 的 `C:` 冒号）。
- [ ] `start_studio.sh` 保留给开发；新增跨平台 Python 启动入口供打包使用。
- [ ] 可选依赖（faster-whisper、librosa、gopro-overlay）不进安装包；第一版界面中显示“未安装”，后续再做按需下载。

**完成标准**：Windows 上完成“体检 → 分镜 → 预览 → 终版 → 导出高光片段”全流程，HUD 与 mac 版视觉一致；mac 回归通过。

### P4 联动自动发现

- [ ] 按第 4 节实现登记文件、健康检查接口、动态 CSP、入口按钮动态显示。
- [ ] 补充 `docs/integrate/velocut-bridge.md`、`ride-package.md` 中“发现机制与版本协商”章节。
- [ ] 测试矩阵：只开 VeloCut / 只开 VeloTrace / 两个都开 / 端口被占用后顺延 / 一方重启后端口变化 / 契约版本不兼容。

**完成标准**：A4、A5 在 mac 与 Windows 上均通过。

### P5 打包与 CI

- [ ] 每个仓库新增 `release.yml`：打 `v*` 标签触发，矩阵 `macos-14`（arm64）、`macos-13`（x64，视 D5）、`windows-latest`。
- [ ] 产物：mac `.dmg`（含 `.app`）、Windows 安装程序（Inno Setup 或 NSIS，安装到用户目录可免管理员权限）；附 `SHA256SUMS`。
- [ ] 前端在 CI 中构建（VeloCut `web/`、VeloTrace `frontend/dist`），不依赖本地产物。
- [ ] 不做代码签名与公证（D2 已决定）；mac 构建做 ad-hoc 签名（`codesign -s -`，arm64 可执行文件必需），不涉及证书。
- [ ] VeloTrace 现有工作流中与本分支无关的（`docker-publish.yml`、`mirror.yml`、`docs.yml` 等）按需停用或改造。
- [ ] 版本号：两边独立语义化版本；关于页显示版本与契约版本。
- [ ] 自动更新：第一版只在启动时检查 GitHub Releases 最新版本并提示下载；不做静默更新。

**完成标准**：推一个预发布标签，Actions 产出 4–6 个安装包；在干净的 mac 与 Windows 虚拟机上安装成功。

### P6 测试与首发

- [ ] 干净机器冒烟：安装 → 首启 → 核心流程 → 联动 → 退出 → 重启数据仍在 → 覆盖安装新版本（迁移与备份）→ 卸载后数据目录保留。
- [ ] 安全检查：两个服务只监听 `127.0.0.1`；桥接写接口仍只认本机来源；日志不含令牌。
- [ ] 用户文档：安装、首次使用、数据位置、备份与迁移、未签名包的放行步骤（mac 右键打开 / 系统设置放行；Windows SmartScreen“更多信息 → 仍要运行”）。
- [ ] 先发 `v0.x` 预发布，自用一段时间后再转正式版。

## 6. 决定记录

### 6.1 已决定（用户，2026-12-03）

| # | 决定 | 用户选择 | 对方案的影响 |
| --- | --- | --- | --- |
| D1 | 界面形态 | 按 AI 推荐：托盘启动器 + 系统浏览器（方案 A） | 3.1 节按 A 实施。**已被 D1a 取代（2026-12-06）** |
| D1a | 界面形态（2026-12-06 改） | 用户决定：改为 Electron 外壳独立窗口（方案 C，参照 VeloTrace 同日改动），取代 D1 的托盘 + 系统浏览器 | 理由：用户期望有自己窗口和 Dock / 任务栏图标的桌面程序。去掉托盘；Python 后端与数据层不变；包体积增加约一个 Electron；实施见 9.5 节 |
| D2 | 代码签名 | 不购买签名，原话：“这是纯本地使用项目” | P5 不做签名与公证；P6 用户文档必须写明 mac 首次打开放行（右键打开或系统设置 → 隐私与安全性）与 Windows SmartScreen“仍要运行”步骤；需注意未签名包更易被杀毒软件误报 |
| D4 | 曲库是否随包 | 配乐随程序附带 | 安装包附带曲库并在关于页与 `THIRD_PARTY_NOTICES.md` 写明署名；**例外见 6.3** |
| D6 | 首发范围 | 两个平台、两个程序同时首发 | P2、P3 都是首发前必做；P6 冒烟需覆盖 mac 与 Windows 两端联动 |

### 6.2 仍待决定

| # | 决定 | AI 建议 | 影响 |
| --- | --- | --- | --- |
| D3 | VeloCut 许可证 | 随包附带 GPL 版 FFmpeg（含 x264，Windows 软件编码画质更好），VeloCut 选 GPL-3.0 或 AGPL-3.0（与 VeloTrace 一致） | 若想用 MIT 等宽松许可，需改用 LGPL 版 FFmpeg（无 x264/x265） |
| D5 | Intel Mac | 首发 mac arm64 + Windows x64；Intel Mac 暂不做 | 加上需多一套构建与测试 |
| D7 | VeloCut 仓库历史 | 新建干净仓库导入当前代码 | 改写历史可保留提交记录，但操作风险更高 |

### 6.3 曲库随包的合规边界（AI 判断，待用户确认处理方式）

- 16 首已登记曲目为 CC0 / CC-BY（`assets/bgm/LICENSES.md`），允许再分发，随包时必须保留署名与许可链接。
- 未登记的 4 首 NCS 曲目（Cartoon、DEAF KEV、Elektronomia、Janji）：NCS 的使用条款面向视频中使用并署名，不包含把音频文件打包再分发，**不能随安装包与公开仓库分发**。建议这 4 首留在本机私用，由用户自行放入素材库的“自定义曲目”目录。
- 公开仓库是否直接提交 mp3（约 150MB）：建议仓库不提交音频，CI 打包时从固定的 GitHub Release 资产（或 Git LFS）拉取曲库，避免仓库膨胀。

## 7. 风险与待验证

| 风险 | 级别 | 应对 |
| --- | --- | --- |
| 便携 PostgreSQL 在双平台/目标版本上的可得性与稳定性 | 高 | P2 先做原型；不行再评估 PG 版本下调或其它来源 |
| Windows 上 VeloCut 渲染速度与画质（无 VideoToolbox） | 中 | 编码器降级链 + 实测对比；文档标注性能预期 |
| PyInstaller 打包 numpy/scipy/psycopg 等的体积与杀毒误报 | 中 | 使用 onedir；签名可明显降低误报 |
| 合并上游 Endurain 更新时与桌面化改动冲突 | 中 | 桌面化代码尽量放独立模块，改动集中在启动与配置层 |
| 用户素材库在外置盘、盘符变化 | 低 | 启动时校验素材库路径，缺失时提示重新指定，不自动新建 |
| 中文/空格路径在 Windows ffmpeg filter 中转义 | 中 | P3 专项测试 |

## 8. 粗略工作量（AI 估计，未实测）

| 阶段 | 估计 |
| --- | --- |
| P0 | 0.5–1 天 |
| P1 | 1–2 天 |
| P2 | 3–5 天（含 PG 原型） |
| P3 | 3–4 天 |
| P4 | 1–2 天 |
| P5 | 2–3 天（不含证书申请等待） |
| P6 | 1–2 天 |

## 9. 实施进度（2026-12-03）

代码均在两仓库的 `feat/desktop-release` 工作树，**未提交、未推送、未建 GitHub 仓库**：VeloCut `~/AI/AI Materials/velocut-desktop`，VeloTrace `~/Documents/Biking/Bike route/velotrace-desktop`。

### 9.1 与方案的差异（执行中的选择）

| 方案原写法 | 实际做法 | 原因 |
| --- | --- | --- |
| PyInstaller onedir（第 7 节风险表） | 随包带 uv 安装的 python-build-standalone 3.13，依赖装入这份私有 Python，源码原样随附 | 免去 numpy / scipy / psycopg 的冻结兼容问题，也少一类杀毒误报；体积相近 |
| 便携 PostgreSQL 待原型 | zonky embedded-postgres-binaries 18.7（Maven Central），只含 `initdb` / `pg_ctl` / `postgres` | 双平台都有；没有 `pg_dump`，升级前备份改为停库后复制 `pgdata/`，保留 3 份 |
| VeloTrace 发现 VeloCut 只靠 `VELOCUT_URL` | 两边共享实例登记 `velo.instance` v1 + 健康检查；显式设置优先 | 端口被占时会顺延，固定地址不可靠 |
| FFmpeg 基线 8.1.2 | 随包 9.1 静态构建（macOS martin-riedl，Windows gyan essentials，均 sha256 校验） | 两个来源当前都只提供 9.1 的固定下载 |

### 9.2 已完成

- **P0/P1 VeloCut**：程序目录与数据目录分离（`VELOCUT_DATA_DIR`，首启复制预设与配乐，不覆盖已有文件）；FFmpeg 查找顺序 环境变量 → 随包 `bin/` → Homebrew；Windows 硬件编码 NVENC / QSV / AMF 试编码后启用，回退 libx264；Windows 字体回退；回收站在 Windows 用 send2trash；访达文案改为中性。
- **P2 VeloTrace**：`DESKTOP_MODE`（唯一账号免登录、Cookie 不带 Secure、运行时 `/env.js`、`/api/v1/desktop/status`、CSP 放行回环端口）；启动器管理私有 PG、密钥、升级前备份、首启带令牌打开注册页、托盘。
- **P4 联动**：实例登记双向发现，健康检查校验 `app` 字段与回环地址。
- **P5 打包**：两边 `desktop/build.py`（macOS `.app` + DMG，ad-hoc 签名；Windows Inno Setup 按用户安装）；`.github/workflows/desktop-release.yml`（macOS-14 + Windows，手动运行出 artifact，推 `v*` 标签只建**草稿** Release）。
- **P6 文档**：VeloTrace `docs/getting-started/desktop-app.md`、`docs/integrate/velocut-bridge.md#desktop-apps`；VeloCut README「桌面版」、`THIRD_PARTY_NOTICES.md`。
- **配乐**：构建只收 CC0 / CC BY 的 16 首（排除 4 首 NCS），生成对应的 `catalog.json`。CI 用的配乐包已在本机生成：`build/bgm-pack/velocut-bgm-redistributable.zip`（138MB，16 首），尚未上传。

### 9.2a 收尾 review 的修正

- **安全（已修）**：VeloTrace 桌面模式默认对唯一账号免密登录，但原后端不校验 `Host`。恶意网页可借 DNS 重绑定把自家域名指到 `127.0.0.1:8080`，同源调用免登录接口读取轨迹。现在桌面模式只接受 `Host` 为 `127.0.0.1` / `localhost` 的请求，其它返回 400（`core/desktop.py` `install_host_check`）。VeloCut 原本已校验 Host。
- **一致性（已修）**：VeloTrace `/env.js` 原先让登记优先于 `VELOCUT_URL`，与 VeloCut 相反；现统一为显式设置优先。
- **清理**：去掉两边桌面脚本里的 `noqa` 注释（VeloTrace 的 AGENTS.md 禁用）；修正启动器文档里不存在的 `fetch_vendor.py`；FFmpeg 镜像拒绝 urllib 默认 UA（403），下载改用中性 UA，4xx 不再重试。

### 9.3 验证记录

| 项 | 结果 |
| --- | --- |
| VeloCut 测试 | 系统 Python 3.9：104 通过；Python 3.13 + `requirements-desktop.txt` + 随包 FFmpeg 9.1：104 通过 |
| VeloTrace 后端 | 容器内 architecture / auth / core 5835 通过（含 Host 校验新增 6 项）；ruff check、format、import-linter（12 条契约）通过；全量曾 12400 通过，仅 `migration_13` 因容器以 root 运行失败，main 上同样失败 |
| VeloTrace 前端 | onboarding / runtime 相关 vitest 22 通过 |
| macOS 打包 | VeloTrace DMG 294MB；VeloCut DMG 284MB（`.app` 440MB） |
| 打包版联动（macOS arm64） | 临时数据与登记目录下同时启动两个 `.app`：互相发现（VeloTrace 因 8080 被占用顺延到 8081）、注册页带令牌、唯一账号免登录、GPX 上传、骑行数据包导入 VeloCut、浏览器桥、退出后登记删除且 PG 停止 |
| 随包 FFmpeg 9.1 | VideoToolbox 1080p H.264 试编码成功（yuv420p） |
| Host 校验（重建后的打包版） | `127.0.0.1` / `localhost` 正常；伪造 `Host` 访问状态接口与免登录接口均 400；注册后唯一账号免登录 200，Cookie 无 Secure；VeloCut 服务端连 VeloTrace 正常 |

### 9.4 未完成 / 未验证

- Windows 端全部未实测（安装、PG、libmagic、硬件编码、中文路径、Inno Setup）；CI 未在 GitHub 上跑过。
- 托盘菜单（pystray）未手动点测（2026-12-06 起托盘已移除，见 9.5）；Safari 未测；VeloCut 用 FFmpeg 9.1 完整出片（HUD、调色、混音）未跑真实期次。
- 已知限制：macOS 上应用已在运行时再次双击 `.app` 只会激活已有进程，不会重新打开浏览器，需从菜单栏图标打开（2026-12-06 状态：改为 Electron 单实例窗口后已解决，再次启动会显示已有窗口，见 9.5）；升级后新版附带的配乐会补进数据目录，但已有的 `catalog.json` 不会被覆盖，新曲目不会自动出现在曲库列表里。
- 待用户决定：D3 许可证（VeloCut 仓库尚无 `LICENSE`，构建脚本在有该文件时才随包）、D5 Intel Mac、D7 仓库历史、NCS 4 首不随包的处理、配乐包上传为 `bgm-v1` Release 资产、建仓 / 提交 / 推送。

### 9.5 改为 Electron 独立窗口（2026-12-06，D1a）

- **外壳**：`desktop/electron`（Electron 45.6.1，单实例），启动 `<resources>/velocut/python/bin/python3`（Windows `python\python.exe`）`-I <resources>/velocut/app/desktop/launcher.py --shell`，在自己的窗口加载工作台；File 菜单「打开数据目录」。macOS 关窗口后继续运行，点 Dock 图标重开，Cmd+Q 退出；Windows 关窗口即退出。窗口数据在默认位置下的 `window/`。
- **`--shell` 协议**：launcher 就绪后向 stdout 写一行 ready JSON（地址、数据目录），stdin 关闭即停止服务。
- **打包**：`desktop/build.py` 先把 Python 与应用暂存到 `stage/velocut/`，用 @electron/packager 打包外壳，再把 `velocut/` 移入 `VeloCut.app/Contents/Resources`（Windows `resources`）。不用 packager 的 `--extra-resource`：它用 fs.cp 复制，会把 Python 目录里的相对符号链接改写成构建机绝对路径（VeloTrace 已实测）。`desktop/electron` 不进应用目录；macOS 用 `plutil` 保持最低 14.0，不再手写 Info.plist 与 shell 启动脚本；Inno Setup 改为打包 packager 输出并启动 `VeloCut.exe`。
- **去掉托盘**：不再依赖 pystray / PyObjC，也不再打开默认浏览器。
- **应用间链接（2026-12-06，用户要求）**：两个程序之间的跳转改为在对方窗口打开，不再走系统浏览器。各自注册 scheme（VeloCut `velocut`，VeloTrace `velotrace`），链接格式 `<scheme>://open?path=<encodeURIComponent(路径+查询+锚点)>`。发送：外壳拦截到本机（`127.0.0.1` / `localhost`）且不是本程序 origin 的 http 链接时，读共享登记中对方的记录（规则同 `pipeline/desktop_registry.py`，不做健康检查），origin 相同（`localhost` 与 `127.0.0.1` 视为相同）则打开对方 scheme，失败（对方未安装）时回退系统浏览器。接收：只接受以 `/` 开头的页面路径，拒绝 `//`、`/\` 开头以及 `/api`、`/api/...`（防止任意网页借链接让窗口发起 API 请求）；后端就绪前收到的链接在首个窗口打开。注册：macOS 由 `build.py` 给 packager 传 `--protocol`（写入 `CFBundleURLTypes`），Windows 由 `velocut.iss` 写 HKCU `Software\Classes\velocut`；未打包的开发运行不注册。协议须与 VeloTrace 仓库 `docs/integrate/velocut-bridge.md` 保持一致。
- **新版提醒（2026-12-06，用户选择）**：用户询问自动更新后选择先做「新版提醒」。全自动更新在 macOS 需正式代码签名与公证，与 D2「不购买签名」冲突，未做。外壳在打包版启动时请求 GitHub Releases API，只认已发布、非预发布的 `vX.Y.Z` 标签（`bgm-v1` 等不计），比当前版本新则弹窗并可打开 Release 页；Help 菜单可手动检查。启动时无新版、离线或失败均不提示，手动检查才报告「已是最新」或错误。
