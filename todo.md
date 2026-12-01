# TODO

> 更新时间：2026-11-25
> **架构迁移说明**：本文件下方记录的是早期 P0/P1a 沙箱设计清单（`memory.py` / `capture.py` / `flows.py` / `explorer.py` 与旧 TOML 草稿方案均已下线移除）。当前主线已演进为：**本地 FastAPI 工作台 + 游戏助手（`autonomous.py` + `agent_memory.py` + `agent_progress.py`）+ 单游戏多任务 YOLO 适配器（`yolo.<package>`，`schema=2`，自动采集/训练/离线回放/热启用）**，最新状态与接口见 [README.md](README.md) 与 [docs/适配器与任务编排.md](docs/适配器与任务编排.md)。
>
> 历史阶段记录与尚未覆盖的长期能力（保留作参考）：

---

## 0. 当前基线（已完成）

- [x] `memory.py`：64 位 dHash 屏幕指纹、相似屏合并、`screens` / `episodes` / `edges` / `flow_runs` / `candidates` 表。
- [x] `capture.py`：人工导航截图入库，默认接上一次屏幕，写 episode + 聚合 edge；不向游戏发送输入。
- [x] `flows.py`：`flows/<id>/v<N>.json`；`draft → validated → promoted → stale/retired`；`promote` 要求 validated + reviewer；`activate` 回滚。
- [x] CLI：`capture`、`memory stats|screens|episodes|edges`、`flow import|list|show`。
- [x] 验收：模拟器采集「主城 → 每日任务」得到 2 屏 / 1 episode / 1 edge。
- [x] `explorer.py`：观察 → 规划 → 执行 → 记录；仅执行 navigation；预算/急停/卡死检测。
- [x] P1a 验收：DemoDevice 探索 5 屏 / 8 边，`report.json` + `report.md`；被拒动作写入 `rejections`。
- [x] 屏幕身份：pHash 入库、旧库自动回填；`capture` / `explore` 都要求标题一致。
- [x] 模型评测：`tools/model_probe.py` + token/耗时；云端 Qwen3.8-27B 文本/JSON/任务规划通过，视觉 500（缺 mmproj），VLM dry-run 跳过。
- [x] 记录：[model-probe-report](docs/model-probe-report.md) · [vlm-dryrun-report](docs/vlm-dryrun-report.md)。
- [x] 文档：README「记忆与流程库（P0）」、双模式设计第 13 节、模块地图。

---

## 1. 没做什么（缺口清单）

### 1.1 P0 欠账（不阻塞 P1，但 P2 前要补）

- [x] **pHash + 标题匹配**：64 位 pHash 入库、旧库回填；`capture` / `explore` 都要求标题一致。
- [ ] **标题 OCR + 多帧投票**：相似面板实测 dHash 距离 1、pHash 距离 4；标题仍是主要信号，需补 OCR 标题与多帧确认。
- [ ] **同一屏改标题**：目前首见标题保留，改名/别名未支持。
- [ ] **记忆脱敏**：截图与备注可能含 UID、账号名、联盟名；入库前遮罩或警告，提供 `memory prune` / 导出。
- [ ] **记忆检索**：按标题、时间、边查询；`memory show <screen>`；分页与总量上限。
- [ ] **流程库 CLI 补全**：`flow validate / promote / activate / stale`；记录审批人、理由、时间；JSON 输出。
- [ ] **流程库并发与迁移**：版本号原子分配（文件锁）、`schema_version`、旧文件迁移。
- [ ] **`candidates` / `flow_runs` 写入路径**：目前只有建表和 `record_flow_run` API，等 miner / operator 接入。
- [ ] **Web 只读页**：记忆与流程库查看；P0 暂不做编辑。
- [ ] **示例数据**：一键生成演示记忆 + 流程草稿，方便验收和演示。
- [ ] **文档**：`flow.json` schema、capture 手工流程、脱敏说明、失败排查。

### 1.2 P1 自由探索（沙箱）

- [x] `explorer.py` 主循环：观察 → 规划 → 执行 → 记录；写入同一套记忆。
- [x] 规划器 JSON 契约与校验：`box` 越界/反转、未知 `risk`、低置信度、非法 `type` 一律拒绝。
- [x] 预算与急停：动作数、时长、模型调用数；连续同屏 / 不涨新屏的卡死检测。
- [x] `DemoDevice` 闭环：不接真机；探索 5 个屏幕、8 条边。
- [x] 探索报告：屏幕、边、候选路径、模型成本、被拒动作。
- [x] 失败样本：点空、误点、弹窗遮挡写入负面记忆（`rejections`）。
- [x] Fake model / Fake device 测试，覆盖预算、急停、拒绝路径。
- [x] **VLM 评测框架**：`--planner vlm --dry-run`、`--model-config`、token/耗时统计、能力检测与跳过记录。
- [ ] **P1b 真实 VLM 质量评估**：当前端点只有 `completion` 能力；加载 VL 模型 + `--mmproj`（或换视觉服务）后重跑 `tools/vlm_dryrun.py`。
- [ ] **分离规划模型与视觉模型**：文本 27B 负责 `--goal` 选任务，VL 模型负责 selector/探索，避免一个端点承担两种能力。
- [ ] **P1b 业务动作**：默认只提议不执行；审批通过后才允许 L2 动作。

### 1.3 P2 沉淀流水线

- [ ] `miner.py`：成功轨迹聚类、最短路径、去重/合并/命名。
- [ ] `compiler.py`：`box → selector`（OCR 优先，其次模板，最后 VLM）；路径 → steps；`expect` / `final` / `risk`。
- [ ] 模板裁剪质量检查：尺寸、方差、跨帧稳定性。
- [ ] `verifier.py`：离线命中率 ≥ 90%、跨屏误命中 ≤ 5%、真机 3 次回放、截图对比。
- [ ] `promote.py` / CLI：人工签字、证据链、版本 v1；晋升后写入流程库。
- [ ] `report.md`：每个候选的选择器、命中率、TODO、失败原因。
- [ ] 验收：一条流程走完 3/3 回放并被人工晋升。

### 1.4 P3 沉淀执行（Operator）

- [ ] `operator.py`：流程库 → 现有 task 扁平 steps；只读流程库，不改 Runner 语义。
- [ ] 版本固定与回滚：任务引用 `flow@version`；新版本失败可回滚。
- [ ] `flow_runs` 指标：完成、失败、attention、耗时、人工干预。
- [ ] `stale` 检测：连续失败/游戏改版 → 标记过期，不临场发挥。
- [ ] 验收：一个任务连续 3 天稳定，attention 率可统计。

### 1.5 P4 Web / 能力账本

- [ ] 顶部模式开关：自由探索 / 沉淀执行；账户、横幅、主按钮不同。
- [ ] 探索页：实时画面、Agent 理由、记忆地图、预算、急停。
- [ ] 沉淀收件箱：候选、验证报告、差异、签字/驳回。
- [ ] 执行页：流程库、今日任务、版本历史、回滚。
- [ ] 能力账本：覆盖、质量、效率、成本、stale 数、转化漏斗。

### 1.6 横向工程

- [ ] 多分辨率 / 多语言：模板 `scales`、语言包、锁定分辨率探索。
- [ ] 自愈：流程 `stale` → 自动排一个沙箱重探任务（不自动改生产）。
- [ ] 安全评审：脱敏、日志、截图保留期、只允许沙箱探索的硬开关。
- [ ] 性能：dHash 全表扫描改为索引/pHash 分桶；大记忆库的清理与压缩。
- [ ] 发布：版本号、变更记录、迁移说明。

---

## 2. 要做什么（按顺序）

| 顺序 | 任务 | 产出 | 验收 | 依赖 | 粗估 |
| --- | --- | --- | --- | --- | --- |
| 0 | **P1a 探索器骨架** | `explorer.py`：循环、预算、急停、记忆写入 | ✅ DemoDevice 5 屏 / 8 边，报告与拒绝样本齐全 | P0 记忆 | 已完成 |
| 1 | **P1b 真实 VLM 稳定** | 提示词、dry-run 评估、拒绝策略、成本报告 | 框架已就绪；当前端点文本-only，待 VL 模型 | P1a | 1 周 |
| 2 | **P2a 候选与编译** | `miner.py`、`compiler.py`、`draft.toml` | 从一条成功轨迹生成可加载草稿，`validate` 通过 | P1 | 2 周 |
| 3 | **P2b 回放与晋升** | `verifier.py`、`flow validate/promote` | 离线命中率 + 3/3 回放 + 人签字 | P2a | 1–2 周 |
| 4 | **P3 Operator** | 流程库 → task、指标、stale | 一个任务 3 天稳定 | P2b | 2 周 |
| 5 | **P4 Web/账本** | 模式开关、收件箱、能力账本 | 全流程在 Web 可看、可审、可回滚 | P3 | 2 周 |

### 建议的下一步（本周）

1. **加载 VL 模型**（Qwen2.5-VL / Qwen3-VL + `--mmproj`）后运行 `tools/vlm_dryrun.py`，把跳过记录变成真实质量/成本数据。
2. **分离两个模型端点**：文本 27B 做 `--goal` 规划，VL 模型做视觉选择器/探索。
3. **P1b**：补标题 OCR + 多帧投票，解决相似面板（dHash 距离 1、pHash 距离 4）的误合并。
4. **P2a**：从 DemoDevice 的成功轨迹里挖第一条候选流程，编译成 `draft.toml`。

### 每个阶段的 Definition of Done

- 代码：模块 + CLI（如适用）+ 单元测试；不破坏现有 86 项测试。
- 证据：至少一条真实运行记录（截图 / graph / report）。
- 安全：不绕过 Runner 的 `pending → verified → attention` 语义；探索不接正式账号。
- 文档：README 或 docs 更新用法与限制。

---

## 3. 明确不做（边界）

- **不在正式账号上自由探索**：探索只允许一次性账号/模拟器；产品层面直接禁止。
- **不自动付费/抽卡/删除/解散/实名**：L3 动作永不执行，不做「确认后放行」。
- **不绕过反作弊/ToS**：不做高频点击、不改包、不注入。
- **不做无人工签字的自动晋升**：`promote` 必须有 reviewer；P2 之前不开放批量晋升。
- **生产不即兴**：流程失败不调用模型临场找按钮；失败即 `failed` / `attention`。
- **v1 不做文本输入**：账号、密码、聊天、改名一律不碰。
- **不做跨主机分布式锁**：保持单机多设备边界。

---

## 4. 风险与依赖

| 项 | 说明 | 处理 |
| --- | --- | --- |
| 一次性账号 | P1 只跑模拟器；P2 真机需要测试账号 | 没有测试账号不启动 P3 |
| 模型定位质量 | 坐标会漂、会幻觉 | 二次截图确认 + 低置信度拒绝 + 人工审批 |
| 屏幕误合并 | dHash 对相似面板不敏感（实测距离 1；pHash 也有 4） | 标题匹配已加；补标题 OCR + 多帧投票 |
| 模型能力不匹配 | 当前云端端点只有 `completion`，图片请求 500 | 加载 VL 模型 + mmproj，或使用独立视觉服务 |
| 游戏改版 | 选择器失效 | `stale` → 沙箱重探，生产不临场改 |
| 成本 | 探索/回放烧模型调用 | 三重预算 + 优先 OCR/模板 + 缓存 |
| 数据隐私 | 截图含账号信息 | 入库脱敏、保留期、导出审计 |
| 记忆污染 | 失败轨迹被当成功 | 出处 + 回放 + 人工签字 |

---

## 5. 参考

- [双模式设计](docs/双模式设计.md)：探索 / 沉淀 / 执行的总体设计（P0 已实现）
- [自动适配器探索方案](docs/自动适配器探索方案.md)：探索器与安全闸门细节（P1 的技术底稿）
- [游戏适配器编写指南](docs/游戏适配器编写指南.md)：最终 TOML 的写法与验收
- [架构与使用指南](docs/架构与使用指南.md)：现有 Runner / Store / 任务语义
