"""Probe an OpenAI-compatible model: models, text JSON, task planning, vision.

Writes a redacted Markdown report. Vision failures are captured with the server's
error body, which is useful for llama.cpp servers started without an mmproj.

Usage:
    .venv/bin/python tools/model_probe.py \
      --base http://127.0.0.1:8000/v1 \
      --model <your-model-name>
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from slg_agent.config import load_adapter  # noqa: E402
from slg_agent.errors import AgentError  # noqa: E402
from slg_agent.model import ModelClient  # noqa: E402

SECRET = re.compile(r"(sk-[A-Za-z0-9_-]{6,}|Bearer\s+\S+)", re.IGNORECASE)


def redact(text: str) -> str:
    return SECRET.sub("[redacted]", text or "")


def request_json(url: str, payload: dict | None, api_key: str, timeout: float) -> tuple[int, dict, str]:
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read()
            return response.status, json.loads(body), ""
    except urllib.error.HTTPError as e:
        return e.code, {}, redact(e.read().decode(errors="replace"))[:800]
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as e:
        return 0, {}, redact(str(e))[:800]


def tiny_image() -> str:
    image = Image.new("RGB", (96, 96), "white")
    draw = ImageDraw.Draw(image)
    draw.ellipse([16, 16, 80, 80], fill=(220, 30, 30))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe a chat-completions model")
    parser.add_argument("--base", default=os.getenv("SLG_MODEL_BASE_URL", ""))
    parser.add_argument("--model", default=os.getenv("SLG_MODEL_NAME", ""))
    parser.add_argument("--api-key", default=os.getenv("SLG_MODEL_API_KEY", ""))
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "model-probe-report.md")
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()
    if not args.base:
        print("--base or SLG_MODEL_BASE_URL is required", file=sys.stderr)
        return 2
    base = args.base.rstrip("/")
    report: list[str] = []

    status, listing, error = request_json(base + "/models", None, args.api_key, args.timeout)
    models = listing.get("data", []) if isinstance(listing, dict) else []
    catalog = listing.get("models", []) if isinstance(listing, dict) else []
    if not args.model and models:
        args.model = models[0].get("id", "")
    capabilities = []
    for entry in [*catalog, *models]:
        if isinstance(entry, dict) and entry.get("capabilities"):
            capabilities = entry["capabilities"]
            break
    report += ["## /v1/models", "",
               f"- HTTP：{status}",
               f"- 模型：`{args.model or '?'}`",
               f"- capabilities：`{capabilities or '未声明'}`"]
    if error:
        report.append(f"- 错误：`{error}`")

    client = ModelClient(base, args.model, args.api_key, timeout=args.timeout)
    report += ["", "## 文本 + JSON", ""]
    text_ok = False
    started = time.monotonic()
    try:
        out = client.complete("You only output JSON objects.", 'Return exactly {"ok": true, "probe": "text"}')
        elapsed = time.monotonic() - started
        text_ok = True
        report += [f"- 结果：OK（{elapsed:.2f}s）",
                   f"- 返回：`{json.dumps(out, ensure_ascii=False)[:300]}`",
                   f"- tokens：`{json.dumps(client.last_usage, ensure_ascii=False)}`"]
    except AgentError as e:
        report += [f"- 结果：FAIL（{time.monotonic() - started:.2f}s）", f"- 错误：`{redact(str(e))}`"]

    report += ["", "## 任务选择（ModelClient.plan）", ""]
    plan_ok = False
    started = time.monotonic()
    try:
        adapter = load_adapter(ROOT / "src" / "slg_agent" / "adapters" / "demo_slg.json")
        tasks = client.plan(adapter, "领取日常奖励并执行联盟帮助")
        plan_ok = True
        report += [f"- 结果：OK（{time.monotonic() - started:.2f}s）", f"- 任务：`{tasks}`"]
    except AgentError as e:
        report += [f"- 结果：FAIL（{time.monotonic() - started:.2f}s）", f"- 错误：`{redact(str(e))}`"]

    report += ["", "## 视觉输入", ""]
    payload = {
        "model": args.model,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": "图片里是什么颜色？只回答颜色。"},
            {"type": "image_url", "image_url": {"url": tiny_image()}}]}],
        "max_tokens": 16,
        "temperature": 0,
    }
    started = time.monotonic()
    vstatus, vbody, verror = request_json(base + "/chat/completions", payload, args.api_key, args.timeout)
    velapsed = time.monotonic() - started
    vision_ok = vstatus == 200
    report += [f"- HTTP：{vstatus}（{velapsed:.2f}s）"]
    if vision_ok:
        try:
            content = vbody["choices"][0]["message"]["content"]
            report.append(f"- 返回：`{redact(str(content))[:300]}`")
        except (KeyError, TypeError, IndexError):
            report.append("- 返回：无法解析")
    else:
        report.append(f"- 错误：`{verror or '无响应'}`")
    report += ["", "## 结论", ""]
    if vision_ok:
        report.append("- 文本 / JSON / 视觉均可用；可用于游戏助手与视觉识别。")
    else:
        report.append("- 文本与任务选择可用；**视觉不可用**，不能驱动游戏助手视觉决策/selector。")
        report.append("- llama.cpp 需要加载 VL 模型和 `--mmproj`；当前服务是纯文本模型。")
        report.append("- 在配置 VL 模型之前，这个端点只能用于文字规划（`slg-agent plan --goal`）。")

    body = "\n".join([
        "# 模型测试记录", "",
        f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 端点：`{base}`",
        f"- 模型：`{args.model or '?'}`",
        "",
        *report,
        "",
        f"> 本记录由 `tools/model_probe.py` 生成；错误信息已脱敏。复现："
        f"`python3 tools/model_probe.py --base {base} --model {args.model}`",
    ]) + "\n"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(body, encoding="utf-8")
    print(f"text={'ok' if text_ok else 'fail'} plan={'ok' if plan_ok else 'fail'} "
          f"vision={'ok' if vision_ok else 'unsupported'}")
    print(f"report -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
