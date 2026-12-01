# 适配器配置约定（JSON）

读取项目 `src/slg_agent/config.py` 可确认完整规则。以下为生成时需要保留的约束。

| 区域 | 字段与语义 |
|---|---|
| 顶层 | `schema`（`1` 或 `2`，多任务 YOLO 适配器推荐 `2`）、`revision`（正整数）；`schema=1` 可在顶层声明共享 `detector` 与 `labels` |
| `game` | `id` 为字母、数字、下划线、点或连字符（单游戏多任务约定 `yolo.<package>`）；`package` 为真实应用标识；`platform` 为 `android` 或 `ios`；`timezone` 为 IANA 时区；`reset_hour` 为 0 至 23 的整数 |
| `selectors` | 每个键对应识别条件；正式游戏适配器仅支持 `yolo`（及 `all`/`any` 组合）；`demo` 仅供内置演示 |
| `policy` | `allowed_risks`、`min_confidence`（0.01 至 1）、`blocked_selectors` |
| `runtime` | `lease_seconds` 30 至 3600；`poll_seconds` 0.01 至 30；`max_actions_per_task` 1 至 1000 |
| `tasks` | 至少一个任务；手动模式允许空列表并要求 `game.manual_only = true` |

识别条件：`yolo` 需非空 `label`，可选 `detector`（相对路径，须位于适配器目录内并指向存在的 `.onnx` 文件，且 `label` 须属于该检测器声明的 `labels`）、`unique`（布尔）、`confidence`、`roi`（0 至 1 的递增 `[left, top, right, bottom]`）。`all/any` 的 `selectors` 须存在且无环，点击目标不能使用组合条件。

`schema = 2` 多任务约束：每个任务声明自己的 `detector`（如 `detectors/<task_id>.onnx`）与 `labels`；同一任务下 `final` 以及所有步骤引用的 `when`、`target`、`expect` 必须与该任务的 `detector` 一致（推荐使用 `<task_id>.<label>` 命名空间）。

操作类别为 `navigation`、`reward`、`alliance_help`、`construction`、`training`、`gather`、`premium`、`combat`、`account`。生成配置不自动扩大已有授权。

任务必含唯一 `id`、`final` 和非空 `steps`。周期为 `daily` 或 `interval`，后者 `interval_seconds` 为正整数。`max_attempts` 为 1 至 20。`depends_on` 引用的任务需在 `tasks` 列表中先出现。

步骤必含任务内唯一 `id`、`action`、`expect`（可选 `when`）。动作支持 `tap`、`swipe`、`back`、`launch`、`wait`。`tap` 必须有 `target` 和显式 `risk`；其他动作默认 `navigation`。iOS 不支持 `back`。`timeout` 为 0.05 至 300 秒；`replay_safe`/`optional` 为布尔值。`swipe` 需归一化 `[x1, y1, x2, y2]`，起终点不同，`duration_ms` 为 50 至 5000，`acceleration` 为 -1 至 1。

执行前先检查 `expect`；如果已满足，步骤直接完成并跳过输入。因此 `expect` 不能仅代表操作之前就可见的整个页面。`final` 同样必须证明任务已完成。无法确认不可重放步骤结果时，执行器进入 `attention` 待人工处理状态。

不要引入 shell、Python、条件分支或任意脚本字段；当前执行器只支持声明式状态机与有限动作。
