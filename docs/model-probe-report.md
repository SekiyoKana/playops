# 模型测试记录

- 时间：2026-11-03 13:56:23
- 端点：`http://<local-llm-host>:8000/v1`
- 模型：`<local-text-model>`

## /v1/models

- HTTP：200
- 模型：`<local-text-model>`
- capabilities：`['completion']`

## 文本 + JSON

- 结果：OK（0.94s）
- 返回：`{"ok": true, "probe": "text"}`
- tokens：`{"completion_tokens": 76, "prompt_tokens": 72, "total_tokens": 148, "prompt_tokens_details": {"cached_tokens": 68}}`

## 任务选择（ModelClient.plan）

- 结果：OK（1.09s）
- 任务：`['daily_rewards', 'alliance_help']`

## 视觉输入

- HTTP：500（0.00s）
- 错误：`{"error":{"code":500,"message":"image input is not supported - hint: if this is unexpected, you may need to provide the mmproj","type":"server_error"}}`

## 结论

- 文本与任务选择可用；**视觉不可用**，不能驱动 VLM 探索/selector。
- llama.cpp 需要加载 VL 模型和 `--mmproj`；当前服务是纯文本模型。
- 在配置 VL 模型之前，这个端点只能用于文字规划（`slg-agent plan --goal`）。

> 本记录由 `tools/model_probe.py` 生成；端点与错误信息已脱敏。复现：`python3 tools/model_probe.py --base http://127.0.0.1:8000/v1 --model <your-model-name>`
