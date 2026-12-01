# VLM dry-run 记录

- 时间：2026-11-03 13:56:23
- 状态：**skipped**
- 原因：服务声明只支持 `completion`，未提供视觉能力
- 端点：`http://<local-llm-host>:8000/v1`
- 模型：`<local-text-model>`
- 证据：[model-probe-report](model-probe-report.md)
- 处理：VLM dry-run 跳过；该端点仍可用于文字任务规划（`slg-agent plan --goal`）
- 下一步：llama.cpp 加载 VL 模型并带 `--mmproj`，或切换到视觉服务后重跑

> 本记录由 `tools/vlm_dryrun.py` 生成；不会写入 API Key。
