---
name: playops-task-generator
description: 为现有 PlayOps 游戏适配器（JSON）生成任务定义、步骤、完成条件、周期和依赖，或从已有任务中生成执行计划。用于任务配置生成与校验，不直接执行设备操作。
---

# PlayOps 任务编排生成

先读取现有适配器 JSON（`manifest.json`）及 [任务执行约定](references/tasks.md)。同一款游戏的全部自动化任务与识别条件共同保存在一份游戏适配器 JSON（`schema = 2` 时为 `yolo.<package>`）中，「任务编排」页面展示当前设备绑定适配器的任务列表。

## 选择输出

- 用户要求新增、修改任务：输出包含任务定义的完整 JSON（`manifest.json`）。保留应用标识、既有任务、识别条件和策略，只修改请求范围。`schema = 2` 下新增任务拥有独立 `detector`（`detectors/<task_id>.onnx`）与命名空间化识别条件（`<task_id>.<label>`）。
- 用户要求从已配置任务中安排本次执行：输出 `{"tasks":["已有任务ID"]}`，不创建新 ID、不修改适配器文件。依赖由执行器自动补齐，按原文件顺序执行。无匹配任务时输出空数组。

## 生成任务定义

1. 从用户目标与真实截图确认入口、每次操作结果及最终完成证据。缺少证据时列出缺项；不使用无法观察的推断作为完成条件。
2. 设置唯一任务 ID、说明、`daily` 或 `interval` 周期、最终条件 `final`。依赖任务需排在 `tasks` 列表前面。
3. 用当前执行器支持的 `launch`、`tap`、`swipe`、`back`、`wait` 组织有限步骤，每步都有唯一 ID 和 `expect`。点击目标必须对应单个识别条件（不可使用 `all`/`any`）。
4. 保留用户的权限范围。需要新操作类别时说明该任务当前不可执行，不自动扩大 `allowed_risks`。
5. 对可能重复领奖、消耗资源或提交建造的步骤保留 `replay_safe = false`。仅为已确认可重复执行的导航等动作启用 `replay_safe = true`。不要通过盲目重试替代结果校验。
6. 保留有效的超时、动作上限、重试次数和任务依赖。iOS 使用应用内返回按钮。
7. 执行结构校验：

```bash
<project>/.venv/bin/python <skill>/scripts/validate.py --project <project> <manifest.json>
```

若输出本次任务选择，另行验证 ID、重复值及依赖展开：

```bash
<project>/.venv/bin/python <skill>/scripts/validate.py --project <project> <manifest.json> --plan <plan.json>
```

## 交付与运行时操作

交付完整 JSON 文件、变更任务 ID、周期、依赖、操作类别与验证结果。区分“已通过结构校验”和“已通过离线回放 / 设备验证”。不要把通过解析写成真实游戏执行成功。

在工作台运行时，新增或更新真实游戏的自动化任务请使用 `POST /api/sessions/{id}/adapter-generation/automatic`（同游戏自动合并进 `yolo.<package>` 并生成新版本 `v<N>` 自动启用）；从现有目录挑选本次执行任务请使用助手技能 `POST /api/sessions/{id}/agent/skill`（`skill="plan_tasks"`）；删除单个任务请使用 `DELETE /api/adapters/{id}/tasks/{task_id}`。没有执行授权时不调用 `run` 接口。
