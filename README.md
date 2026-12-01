<p align="center">
  <img src="docs/images/logo.svg" width="92" alt="PLAYOPS">
</p>

<h1 align="center">PLAYOPS · SLG Agent</h1>

<p align="center">
  <strong>本地优先的 Android SLG 自动化工作台：确定性多任务 YOLO 编排 + 看得懂画面的视觉游戏助手</strong>
</p>

<p align="center">
  <b>简体中文</b> · <a href="README_EN.md">English</a>
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-Local%20Workbench-009688?logo=fastapi&logoColor=white">
  <img alt="Android" src="https://img.shields.io/badge/Android-ADB%20%C2%B7%20App%20Link%20%C2%B7%20Emulator-3DDC84?logo=android&logoColor=white">
  <img alt="YOLO" src="https://img.shields.io/badge/YOLO-Multi--Task%20ONNX-f59e0b">
  <img alt="Local Only" src="https://img.shields.io/badge/Bind-127.0.0.1%20Only-c5f66b">
</p>

<p align="center">
  <img src="docs/images/social-preview.png" alt="PLAYOPS Banner" width="100%">
</p>

<p align="center">
  <a href="#为什么是双引擎">双引擎设计</a> ·
  <a href="#系统架构总览">系统架构</a> ·
  <a href="#核心能力与界面预览">界面与能力</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#接入真实-android-游戏">接入真机</a> ·
  <a href="#数据与安全边界">数据与安全</a> ·
  <a href="#项目结构与测试">项目结构</a>
</p>

---

## 为什么是双引擎

把 SLG 游戏里高频重复的「看截图 → 判断界面 → 执行点击 → 二次确认」日常操作，变成**可配置、可恢复、可审计、零云端依赖**的本地自动化系统。

PLAYOPS 在同一套设备通道、实时画面和本地存储之上，提供**互补的两条执行引擎**：

| 维度 | 左引擎 · 确定性多任务编排（Runner） | 右引擎 · 自主视觉游戏助手（VLM Agent） |
| --- | --- | --- |
| **决策来源** | 每款游戏一份版本化多任务 YOLO 适配器（`yolo.<package>`，`schema=2`） | 视觉语言模型每轮结合实时截图、候选框与长期记忆决策 |
| **典型场景** | 固定日常托管（每日领奖、联盟帮助、队列巡检、资源采集） | 尚未沉淀适配器的新游戏、新手引导、开放目标探索、轨迹采集 |
| **运行成本** | **零大模型调用**（本地 ONNX Runtime CPU 推理） | 按轮调用 OpenAI 兼容视觉模型，支持 75% 窗口增量压缩 |
| **安全约束** | 先写 `pending` 再输入，结果必须二次验证，设备+账号双租约 | 每轮仅执行单个经校验动作，风险白名单 + 置信度 ≥ 0.85 |
| **异常处理** | 不可重放动作结果不明立即进入 `attention` 等人工核实，绝不盲目重放 | 停滞 Watchdog 自动介入，无法确认或涉及高敏操作立即停止并留证 |

> **明确边界（不做）**：云端调度、多用户登录体系、自动战斗策略、自动支付/充值/抽卡/删号、密码输入、绕过锁屏或反作弊机制。

---

## 系统架构总览

![PLAYOPS 系统架构](docs/images/architecture.png)

> 矢量源文件：[architecture.svg](docs/images/architecture.svg) · 详细分层与数据流见 [架构与使用指南](docs/架构与使用指南.md)。

系统按职责清晰拆分为五层，无核心循环依赖：

1. **入口与交互层（`web.py` + `routes/` + `static/`）**：单页无构建本地工作台（5 个视图），后端网关仅绑定 `127.0.0.1`，按 `devices`、`sessions`、`agent`、`adapters` 四个路由模块拆分，写请求强制校验 `Host`、`Origin` 与一次性 `X-Playops-Token`。
2. **平台编排与领域服务层（`platform.py`、`adapter_service.py`、`model_config.py`）**：每台设备拥有独立会话线程与统一派生状态；`AdapterService` 管理 `yolo.<package>` 多任务适配器生成、版本发布与单任务安全删除；`ModelConfigManager` 维护单一真相源的模型配置（主模型 + 3 个可独立覆盖角色）。
3. **双执行引擎层**：左引擎由 `config.py` / `vision.py` / `runner.py` / `store.py` 组成，负责多任务 ONNX 切换与 SQLite WAL 事务账本；右引擎由 `autonomous.py` / `frame_utils.py` / `subagent.py` / `agent_memory.py` / `agent_progress.py` 组成，负责自主视觉决策、候选吸附、框内校正与 FTS5 长期记忆。
4. **设备传输与插件层**：统一抽象 `ADBDevice`（USB / Wi-Fi + scrcpy H.264）、`LanDevice`（PlayOps Link 免 ADB 局域网 App）、`AndroidEmulatorDevice`（内置多实例 Android 15 AVD + gRPC）、`IOSSimulatorDevice` 与内置 `DemoDevice`（IRONHAVEN 模拟器）。
5. **安全不变量**：动作先落盘再执行、模型仅返回结构化 JSON、严禁任意代码/Shell 注入、本地运行数据与密钥严格限制在本机 `runtime/` 目录（`0600` 权限）。

---

## 核心能力与界面预览

### 1. 单屏指挥工作台与识别框叠加

工作台由五个视图组成：**指挥工作台 / 任务编排 / 游戏适配器 / 插件管理 / 经验与知识**，设备连接与管理以弹窗就地打开。

![指挥工作台与候选识别框](docs/images/region-overlay.png)

- **左侧实时画面与「自动化任务」浮窗**：Android 默认采用 scrcpy H.264（WebCodecs 解码，最长边 1280、≤30 FPS），不支持时自动回退 MJPEG；浮窗集中提供任务勾选、周期定时托管、实时执行动态与截图审计证据。
- **识别框叠加（仅人工监看）**：实时将助手本轮看到的无障碍节点（绿实线）、本地 YOLO 检测（蓝虚线）、面板启发式候选（橙点线）叠加到画面上，方便快速排查点击定位问题。
- **右侧「游戏助手」对话与目标托管**：明确区分「执行目标 / 自由探索」双模式，右上角聚合单段预算、操作权限、助手插件、识别游戏、统一模型配置、目标进度与导航脚本、经验库与清空历史入口。

---

### 2. 当前设备模型与多通道无缝切换

![切换设备与多通道模型](docs/images/device-switch-dialog.png)

- **一台设备 = 多条连接通道**：同一台手机的 USB ADB、Wi-Fi ADB 与 PlayOps Link App 连接自动归组为同一台设备；任务、助手、APK 安装和实时画面全部作用于「当前设备」，切换通道不切换设备上下文。
- **XAPK / APK 拖放安装**：支持拖入 `.apk`（≤2 GiB）与 `.xapk/.apks/.apkm`（≤4 GiB），自动解包并识别主包与 ABI/密度分包，`install-multiple` 一次装完并自动推送 `Android/obb/<包名>/`。
- **内置多实例 Android 15 模拟器**：支持在线安装或离线上传 Google 官方 Emulator + Android 15 系统镜像 ZIP 创建多个独立 AVD，独立开关机，关机释放内存并保留磁盘状态。

| 连接方式 | 能力范围 | 适用场景 |
| --- | --- | --- |
| **Android ADB（USB / Wi-Fi）** | 截图、点击、滑动、返回、主页、启动应用、无障碍树、装 APK/XAPK | 真机与常规模拟器；内置三平台 ADB 37.0.1，免配 PATH |
| **PlayOps Link（局域网 App）** | 截图、点击、加速滑动、返回、启动游戏、无障碍树、扫码配对 | 免 ADB、免数据线局域网直连（不提供 shell 与静默安装） |
| **内置 Android 模拟器** | 同 ADB + gRPC 直连输入、剪贴板粘贴、只读实例、多 AVD 开关机 | 无真机或需要独立隔离测试环境 |
| **iOS Simulator** | 截图、点击、滑动、启动、装 `.app` | macOS + Xcode + idb（无通用系统返回键） |
| **IRONHAVEN 演示环境** | 内置可交互 SLG 模拟游戏，含 4 项完整日常任务 | 零设备、零模型 1 分钟体验完整工作流 |

---

### 3. 游戏助手运行时闭环（VLM + 插件 + 双 Watchdog）

![PLAYOPS 游戏助手运行时闭环](docs/images/playops-agent-runtime.png)

> 矢量源文件：[playops-agent-runtime.svg](docs/images/playops-agent-runtime.svg) · 完整设计见 [游戏助手与知识审核](docs/游戏助手与知识审核.md) 与 [agent-loop-lifecycle.md](docs/agent-loop-lifecycle.md)。

- **精准定位三道防线（吸附 → 框内校正 → 红准星反馈）**：
  1. 模型框中心落入无障碍节点或本地 YOLO 候选内时，自动吸附至候选中心（优先文字匹配，其次最小节点），未覆盖目标保留模型坐标；
  2. 点击后画面无变化时，自动在框内最多试探 4 个校正点（限 `navigation`、面积 ≤ 屏幕 25%），命中即写入页面记忆；
  3. 仍未命中时，在下一轮发给模型的图片上绘制不遮挡中心像素的开放式红色准星与 `LAST TAP` 标记，帮助模型直接修正坐标。
- **8 个可组合插件**：`mobile_use`（手机操作）、`user_select`（人机交互表单）、`memory`（分类经验检索与沉淀）、`plan_tasks`（多任务目录编排）、`screen_memory`（页面操作记忆）、`region_detect`（本地视觉候选框）、`timer`（1–600s 定时等待）、`subagent`（子任务委派，默认关闭、权限只缩不扩、禁止递归）。
- **游戏级长期记忆（`agent.sqlite3`）**：按「游戏 + 账号」隔离，支持中文二元切词 FTS5 检索、5 类来源校验即时入库经验、逐步核对画面的可复用导航脚本、75% 窗口自动上下文压缩以及 JSON 记忆包导出/导入。
- **统一模型配置与双 Watchdog**：右上角集中配置主模型、`loop_watchdog`（停滞恢复）、`progress_watchdog`（每 5 分钟进度汇总）与 `task_planner`（任务编排与标注）；辅助角色默认继承主模型，可按需独立覆盖并支持设置思考等级（`reasoning_effort`）。
- **人机协作与敏感输入保护**：运行中可随时追加指令（自动中断等待/表单）；手机号、短信验证码与已授权实名字段仅通过 `ask_user` 用户回答引用写入并回读核验，工作上下文中严格脱敏。

---

### 4. 两段式闭环：自由探索 → 单游戏多任务 YOLO 适配器（`schema = 2`）

![两段式探索与多任务 YOLO 沉淀](docs/images/agent-two-stage.png)

> 矢量源文件：[agent-two-stage.svg](docs/images/agent-two-stage.svg) · 详细规则见 [适配器与任务编排](docs/适配器与任务编排.md)。

- **1 游戏 = 1 份版本化适配器（`yolo.<package>/v<N>/`）**：
  - 同游戏的多个自动化任务聚合在同一份 `manifest.json`（`schema = 2`），每项任务拥有独立的 `detectors/<task_id>.onnx` 权重与 `<task_id>.<label>` 命名空间选择器，彻底避免跨任务标签污染。
  - `Vision` 按 `(frame, detector_path)` 缓存并自动切换对应任务的 ONNX 检测器，兼容早期 `schema = 1` 单模型包。
- **一键自动采集、标注、训练与盲测回放**：
  - 点击「新增自动化任务」触发 `POST /api/sessions/{key}/adapter-generation/automatic`：自动筛选或用纯 `navigation` 权限补采 ≥3 条同路线独立轨迹（内部采集与用户目标进度完全隔离），由 `task_planner` 模型完成标注，本机导出 YOLO11n ONNX，留出最后一条轨迹交给正式 `Runner` 完成离线回放并写入全部文件的 SHA-256 摘要，通过后自动热启用。
- **增量合并、多任务规划与单任务安全删除**：
  - 同游戏新增任务自动合并保留既有已验证任务并递增版本号；`plan_tasks` 技能根据目标自动挑选任务并按 `depends_on` 展开依赖；支持通过「任务编排」页面或 `DELETE /api/adapters/{id}/tasks/{task_id}` 删除单个任务（自动保护依赖任务、运行中设备与最后一项任务）。

---

### 5. 确定性任务执行与恢复闭环

![确定性任务执行闭环](docs/images/execution-flow.png)

> 矢量源文件：[execution-flow.svg](docs/images/execution-flow.svg)。

- **幂等与可恢复**：每步先查 `expect`，已成立直接跳过输入；发送输入前写 `pending`，输入后轮询验证写 `verified`，最终检查 `final` 并保留截图证据；不可重放步骤结果不明时进入 `attention`，由人工在工作台或 CLI 选择 `retry / complete / failed` 核实恢复。
- **周期调度与双租约**：支持 `daily`（按游戏 IANA 时区 + `reset_hour`）与 `interval` 调度窗口，同窗口已完成直接返回 `already_complete`；SQLite WAL 账本配合设备 + 账号双租约保证多进程并发安全。

---

### 6. 本地视觉候选框插件（OmniParser YOLOv8）

![视觉候选框插件](docs/images/detector-plugin.png)

开启「视觉候选框」插件时，工作台会在取得明确确认后下载固定版本的 OmniParser YOLOv8 图标检测 ONNX 模型（约 12 MB，来自 [onnx-community/OmniParser-icon_detect](https://huggingface.co/onnx-community/OmniParser-icon_detect)），校验文件大小、SHA-256 并运行真实推理验证后启用。全部推理在本机 ONNX Runtime CPU 上完全离线执行（最多 2 线程）。

---

## 快速开始

### 1. 环境准备

需要 **Python 3.11+**（推荐搭配 `uv`）：

```bash
git clone https://github.com/SekiyoKana/playops.git
cd playops

# 使用 uv（推荐）
uv venv .venv
uv pip install --python .venv/bin/python -e '.[vision]'

# 或使用标准 venv
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[vision]'

# 如需本机训练与导出多任务 YOLO 适配器，额外安装 training 依赖：
uv pip install --python .venv/bin/python -e '.[vision,training]'
```

> ADB 37.0.1（macOS / Windows / Linux）已随仓库打包在 `src/slg_agent/vendor/adb/` 并带固定 SHA-256 清单，首次启动自动校验解压，无需手工安装或配置 `PATH`。

### 2. 启动本地工作台

| 方式 | 操作 |
| --- | --- |
| **双击启动（推荐）** | macOS：`PlayOps.app` 或 `启动工作台.command` · Windows：`启动工作台.bat` · Linux：`启动工作台.sh` |
| **命令行启动** | `.venv/bin/python -m slg_agent.web --root . --port 8765`，浏览器打开 `http://127.0.0.1:8765` |
| **VS Code** | 按 `F5` 运行内置配置「启动系统（前端 + 后端）」，服务就绪后自动打开浏览器 |

打开后默认进入内置 **IRONHAVEN 演示环境**，无需手机或模型 API 即可体验任务编排、实时画面、游戏助手与人工恢复全流程。

### 3. 命令行（CLI）独立运行演示

```bash
# 校验适配器清单结构与环路
.venv/bin/slg-agent validate --adapter src/slg_agent/adapters/demo_slg.json

# 查看任务目录与依赖顺序
.venv/bin/slg-agent plan --adapter src/slg_agent/adapters/demo_slg.json

# 运行全部演示任务（同窗口再次执行将返回 already_complete）
.venv/bin/slg-agent run --adapter src/slg_agent/adapters/demo_slg.json \
  --device demo --account demo --runtime runtime/demo

# 仅运行指定任务 / 查看账本状态 / 常驻轮询
.venv/bin/slg-agent run --adapter src/slg_agent/adapters/demo_slg.json \
  --device demo --account demo --tasks daily_rewards,alliance_help --runtime runtime/demo
.venv/bin/slg-agent status --account demo --runtime runtime/demo
.venv/bin/slg-agent serve --adapter src/slg_agent/adapters/demo_slg.json \
  --device demo --account demo --poll 30 --runtime runtime/demo
```

CLI 退出码：`0` 完成或当前窗口已完成，`1` 未完成或需要人工处理，`2` 配置/环境错误，`130` 人工停止。

---

## 接入真实 Android 游戏

1. **连接设备**：在工作台点击右上角「添加设备」，选择以下任一通道：
   - **USB / Wi-Fi ADB**：开启手机开发者选项与 USB/无线调试，使用 6 位配对码连接（Android 10 及以下支持 USB 转 TCP/IP）；
   - **PlayOps Link App（免 ADB）**：在手机安装随包提供的 `playops-link.apk` 并开启无障碍服务，扫描工作台二维码配对；
   - **内置 Android 15 模拟器**：在设备中心安装模拟器插件（在线或离线 ZIP）后创建 AVD 并点击开机。
2. **配置视觉模型**：点击游戏助手右上角设置图标，填写任意 OpenAI 兼容端点（`base_url`、`name`、`api_key`），或按环境变量 `.env.example` 配置。可使用 `tools/model_probe.py` 探测端点文本/JSON/规划/视觉能力：
   ```bash
   .venv/bin/python tools/model_probe.py --base http://127.0.0.1:8000/v1 --model <your-model-name>
   ```
3. **打开游戏并自动生成多任务适配器**：
   - 使用游戏助手「识别游戏」确认当前游戏包名；
   - 点击「新增自动化任务」，填写目标（留空时自动识别带每日刷新标识的入口），工作台自动完成轨迹补采、标注、本地 YOLO11n 训练、独立离线回放与热启用；
   - 后续可反复添加同一游戏的其他日常任务（自动合并至 `yolo.<package>`），在「任务编排」页一键勾选执行、周期托管或按需删除单任务。

---

## 核心 HTTP API 速览

所有写操作（`POST / PUT / PATCH / DELETE`）必须携带 `/api/bootstrap` 下发的 `X-Playops-Token`。

| 模块 | 关键接口 | 说明 |
| --- | --- | --- |
| **系统引导** | `GET /api/health` · `GET /api/bootstrap` | 健康检查、CSRF Token、会话列表、适配器目录、模型摘要 |
| **设备与通道** | `GET /api/devices` · `POST /api/wireless/{pair,connect,disconnect,tcpip}` · `/api/device-link/*` · `/api/plugins/android/*` | ADB 扫描、无线配对、PlayOps Link、内置模拟器多实例管理 |
| **会话与执行** | `GET /api/sessions/{key}` · `POST /api/sessions/{key}/{run,stop,recover,apk,power,input}` · `WS /api/sessions/{key}/video` | 确定性任务运行、人工恢复、APK/XAPK 安装、H.264/MJPEG 实时流 |
| **游戏助手** | `POST /api/sessions/{key}/agent/{identify,start,skill,messages}` · `GET /api/agents/{aid}/{conversation,progress,memory-export}` | 自主执行、`plan_tasks` 技能规划、运行中追加指令、进度与记忆迁移 |
| **多任务适配器** | `POST /api/sessions/{key}/adapter-generation/automatic{,/stop}` · `GET/DELETE /api/adapters/{key}` · `DELETE /api/adapters/{key}/tasks/{task_id}` | 自动生成/停止、适配器目录查看、单任务热删除与整份配置删除 |
| **模型与插件** | `PUT /api/agent-model` · `PUT /api/agent-model/{role}` · `GET/PUT /api/agent-plugins` · `POST /api/plugins/detector/install` | 统一主模型与角色覆盖、8 个插件开关、本地检测器安装 |

---

## 数据与安全边界

本地运行数据全部保存在被 `.gitignore` 忽略的 `runtime/` 目录中：

```text
runtime/workbench/
  platform.json                  # 会话与模型配置（文件权限 0600，API Key 永不回传前端）
  device_links.json              # PlayOps Link 已配对设备与令牌
  state.sqlite3                  # 确定性任务运行账本（runs / actions / events / locks）
  screenshots/                   # 任务执行审计截图
  adapters/yolo.<package>/v<N>/  # 版本化多任务 YOLO 适配器（manifest + detectors/*.onnx + verification）
  detectors/                     # 本地 OmniParser YOLOv8 图标检测权重
  agents/<id>/                   # 每个「游戏 + 账号」独立的 agent.sqlite3 与前后帧证据
```

- **仅限本地访问**：默认绑定 `127.0.0.1`，中间件强制校验 `Host` 白名单、同源 `Origin` 与随机 `X-Playops-Token`，关闭 Swagger/ReDoc；没有公网鉴权，请勿暴露到公网。
- **最小权限与零代码注入**：模型输出仅作为受限 JSON 数据解析（归一化坐标、已有任务 ID、用户回答引用），永不作为代码或 Shell 执行。
- **截图外发说明**：自主游戏助手会将截屏发送至你自行配置的视觉模型服务；确定性 YOLO 适配器执行与本地图标候选检测完全离线运行。

---

## 项目结构与测试

```text
ai_gamer/
├── src/slg_agent/
│   ├── web.py                    # FastAPI 安全壳、静态资源版本化与启动入口
│   ├── routes/                   # 模块化路由（devices / sessions / agent / adapters）
│   ├── platform.py               # 会话线程、画面采集、设备接入与助手编排
│   ├── adapter_service.py        # 单游戏多任务 YOLO 适配器生命周期与热发布
│   ├── adapter_generation.py     # 轨迹筛选、自动标注、YOLO11n 训练、合并与离线回放
│   ├── model_config.py           # 统一模型配置管理（主模型 / Watchdog / Task Planner）
│   ├── config.py vision.py runner.py store.py   # 确定性任务引擎、多检测器与 SQLite 账本
│   ├── autonomous.py frame_utils.py subagent.py # 游戏助手主循环、图像标注与子任务代理
│   ├── agent_memory.py agent_progress.py memory_common.py image_hash.py  # FTS5 记忆、进度与哈希
│   ├── assistant_plugins.py skills.py questions.py harness/retry/input  # 插件、表单与输入护栏
│   ├── device.py emulator.py device_link.py wireless.py adb_runtime.py  # 全通道设备层
│   ├── adapters/                 # 内置演示与手动模式 JSON 清单（demo_slg / android_manual）
│   └── static/                   # 单页工作台前端（原生 HTML/CSS/JS，零构建步骤）
├── android-app/                  # PlayOps Link Android 客户端（Kotlin，无障碍 + WebSocket）
├── .agents/skills/               # 项目内置 Agent Skills（适配器与任务编排 JSON 生成与校验）
├── docs/                         # 架构图、设计文档与使用指南
├── tools/                        # 模型能力探测与工作台消融检查脚本
└── tests/                        # 548 项 Python 单元测试 + 14 项 Node 前端测试
```

### 运行离线回归测试

所有单元测试完全离线运行，不需要真机、模拟器或外部模型服务：

```bash
# Python 全量测试（548 项）
.venv/bin/python -m unittest discover -s tests

# Node 前端逻辑与渲染测试
for f in tests/*.cjs; do node "$f"; done
```

> 注：`tests/test_question_frontend.cjs` 依赖可选 Node 包 `linkedom`，其余 13 项 Node 测试仅使用 Node 内置模块即可直接运行。

---

## 延伸文档与已知边界

### 文档索引

- [架构与使用指南](docs/架构与使用指南.md) — 分层架构、模块地图与 CLI 详解
- [适配器与任务编排](docs/适配器与任务编排.md) — `schema=2` 多任务清单、自动生成、单任务删除与模拟器管理
- [游戏助手与知识审核](docs/游戏助手与知识审核.md) — 自主循环、插件机制、长期记忆与人机表单
- [Agent 循环生命周期](docs/agent-loop-lifecycle.md) — 任务模式、探索模式、Watchdog 与技能交互流转
- [新手使用指南](docs/新手使用指南.md) — 零基础上手步骤
- [PlayOps Link Android 客户端说明](android-app/README.md) — APK 构建、权限说明与配对协议
- Agent Skills：[适配器生成 Skill](.agents/skills/playops-adapter-generator/SKILL.md) · [任务编排生成 Skill](.agents/skills/playops-task-generator/SKILL.md)

### 已知边界

- 游戏内自定义渲染 UI 通常不在 Android 无障碍树中，无障碍吸附主要覆盖系统弹窗与原生控件；游戏内按钮依赖视觉模型、本地 YOLO 检测或框内校正。
- 通用预训练图标检测模型不理解具体游戏的业务语义，操作决策仍由视觉模型或训练后的游戏专属 YOLO 权重承担。
- 当前自动适配器生成器聚焦**纯点击导航**轨迹；涉及领奖/消耗类业务任务需确保配置具备明确的可观察前后条件（`expect` / `final`）并遵守 `replay_safe=false` 保护。

---

<p align="center"><sub>PLAY MORE. REPEAT LESS.</sub></p>
