---
name: playops-adapter-generator
description: 根据真实游戏包名、平台和界面证据生成或修改 PlayOps 游戏适配器 JSON（支持 schema=1 与 schema=2 单游戏多任务 YOLO 适配器），验证识别条件、策略和任务引用。用于配置生成，不用于直接操作游戏或训练模型。
---

# PlayOps 游戏适配器生成

为 PlayOps 生成完整且可由 `slg_agent.config.load_adapter` 加载的 JSON 适配器清单（`manifest.json`）。先读取 [配置约定](references/schema.md)。当前项目的 `src/slg_agent/config.py` 为字段和校验规则的依据；`runner.py` 与 `vision.py` 为执行语义的依据。

## 输入与边界

- 使用用户提供或通过获准设备只读检查确认的应用包名、平台、时区、重置时间、截图及界面证据。
- 缺少事实时列出具体缺项。不要编造包名、YOLO 模型、类别标签或完成证据，不把示例声明为已验证配置。
- 一款真实游戏聚合为一份适配器（自动生成 ID 为 `yolo.<package>`，`schema = 2`），同游戏的多个自动化任务放在同一份 `manifest.json` 的 `tasks` 数组中，每个任务引用各自位于 `detectors/<task_id>.onnx` 的 YOLO 检测权重。
- 修改已有适配器时保留未请求修改的任务、识别条件和策略。使用 JSON 解析器处理结构。
- 本 Skill 仅生成和校验文件。启动自动采集与训练或执行游戏任务分别遵循当前用户的授权范围。不要自行部署到云端或启动任务。

## 生成

1. 确认应用标识与 Android / iOS 平台。填写 `schema`（推荐 `2`）、`revision`、`game.id/package/platform/timezone/reset_hour`；`game.id` 不得占用 `demo_slg` 或 `android_manual`。
2. 为每个任务准备 `detector`（相对路径，例如 `detectors/<task_id>.onnx`）与 `labels`，并将该任务使用的 `selectors` 命名为 `<task_id>.<label>`，显式声明 `"kind": "yolo"` 与 `"detector"`，避免跨任务冲突。
3. 按用户已授权的操作类别填写 `policy.allowed_risks`。保留已有阻断条件，避免生成付费、账号修改或未授权操作。
4. 配置有界的 `runtime` 参数。需要自动化时生成完整 `tasks` 与 `steps`；仅手动控制时保留空 `tasks: []` 与 `"manual_only": true`。
5. 为每个步骤定义有效 `expect`，为每个任务定义 `final`。仅在重复执行已知安全时写 `"replay_safe": true`。
6. 使用项目 Python 运行校验器，修复错误后再次校验：

```bash
<project>/.venv/bin/python <skill>/scripts/validate.py --project <project> <manifest.json>
```

## 交付

输出 JSON 文件位置、包名、平台、Schema 版本、任务与识别条件数量、证据缺项以及校验结果。区分“已通过结构校验”和“已通过离线回放 / 设备验证”。没有真实设备执行证据时写“未进行设备验证”。

真实游戏适配器默认通过工作台自动生成流水线（`POST /api/sessions/{id}/adapter-generation/automatic`）完成采集、训练、离线回放并写入 `runtime/workbench/adapters/yolo.<package>/v<N>/` 自动启用；切换设备绑定使用 `PUT /api/sessions/{id}/adapter`，删除单个任务使用 `DELETE /api/adapters/{id}/tasks/{task_id}`，删除整份未绑定适配器使用 `DELETE /api/adapters/{id}`。
