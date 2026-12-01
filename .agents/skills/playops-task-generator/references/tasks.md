# 任务执行约定

依据文件：`src/slg_agent/config.py`（解析与引用校验）、`src/slg_agent/runner.py`（周期与执行）、`src/slg_agent/adapter_service.py`（版本与绑定）、`src/slg_agent/skills.py`（`plan_tasks` 目录规划）。

任务字段：`id`、`description`、`schedule`、`interval_seconds`、`max_attempts`、`final`、`depends_on`、`steps`（`schema = 2` 时另含任务级 `detector` 与 `labels`）。`schedule` 为 `daily` 或 `interval`；`interval_seconds` 为正整数；`max_attempts` 为 1 至 20。依赖任务必须在 `tasks` 列表前部出现，执行选择会自动补齐传递依赖，最终按文件顺序执行。

步骤字段：`id`、`action`、`when`、`target`、`expect`、`risk`、`replay_safe`、`timeout`、`optional`。可用动作是 `tap`、`swipe`、`back`、`launch`、`wait`。`tap` 需单元素 `target` 和显式 `risk`；其他动作默认 `navigation`。iOS 不支持 `back`。`timeout` 为 0.05 至 300 秒。`swipe` 的 `path` 为四个 0 至 1 的坐标，起终点不同；`duration_ms` 为 50 至 5000；`acceleration` 为 -1 至 1。任务至少有一步；`when`、`expect` 和 `final` 必须引用有效的 `selectors`，且在 `schema = 2` 下须绑定到当前任务的 `detector`。

识别条件类型为 `yolo`、`all`、`any`（`demo` 仅供内置演示）。`tap` 不能使用 `all`/`any` 作为目标。`roi` 为递增的归一化矩形。

允许的操作类别为 `navigation`、`reward`、`alliance_help`、`construction`、`training`、`gather`、`premium`、`combat`、`account`。步骤类别需在 `policy.allowed_risks` 中，才可执行。

执行语义：

- `daily` 按游戏时区及 `reset_hour` 划分日期区间；`interval` 按 Unix 时间除以 `interval_seconds` 划分区间。
- 每次观察会检查 `blocked_selectors`。步骤执行前先检查 `expect`，已满足便跳过输入。
- 输入前记录 `pending`，输入后反复观察 `expect`，确认后标记 `verified`。
- 不可重放步骤存在未确认输入时进入 `attention`，等待重新验证或人工处理。
- 完成步骤后检查 `final`。`final` 应能证明目标已完成，不能仅表示“进入页面”。
- 周期定时托管每轮使用同一任务选择，按任务周期判断是否需要执行；不会因此自动生成任务。

删除约定：单任务通过 `DELETE /api/adapters/{id}/tasks/{task_id}` 删除（生成新版本 `v<N+1>` 并热更新绑定设备）。存在依赖该任务的任务时拒绝删除；任一关联设备运行、规划或安装中时拒绝删除（HTTP 409）；仅剩最后一项任务时拒绝单任务删除，请改用 `DELETE /api/adapters/{id}` 删除整份未绑定配置。`demo_slg` 和 `android_manual` 为系统适配器，受保护；删除后保留版本文件与历史记录。
