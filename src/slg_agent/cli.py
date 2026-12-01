from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .config import load_adapter
from .device import ADBDevice, DemoDevice
from .errors import AgentError, ConfigError
from .model import ModelClient
from .runner import Runner, select_tasks
from .store import Store
from .vision import Vision


def dump(value):
    print(json.dumps(value, ensure_ascii=False, indent=2), flush=True)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="slg-agent", description="Android SLG visual task runner")
    sub = p.add_subparsers(dest="command", required=True)
    for command in ["validate", "plan", "run", "serve", "inspect"]:
        cmd = sub.add_parser(command)
        cmd.add_argument("--adapter", required=True, type=Path)
        if command in {"plan", "run", "serve"}:
            cmd.add_argument("--tasks", help="Comma-separated task IDs; prerequisites are included")
            cmd.add_argument("--goal", help="Use a model to select tasks from this adapter's catalog")
        if command in {"run", "serve", "inspect"}:
            cmd.add_argument("--device", choices=["demo", "adb"], default="adb")
            cmd.add_argument("--serial", help="Explicit ADB device serial")
            cmd.add_argument("--adb", default=None, help="Optional ADB override; defaults to bundled runtime")
            cmd.add_argument("--account", default="default", help="Stable account label, not login credentials")
            cmd.add_argument("--runtime", type=Path, default=Path("runtime"))
        if command == "serve":
            cmd.add_argument("--poll", type=float, default=30, help="Scheduler poll interval in seconds, 1..60")
        if command == "inspect":
            cmd.add_argument("--selectors", help="Comma-separated selector IDs to test on one screenshot")

    status = sub.add_parser("status")
    status.add_argument("--runtime", type=Path, default=Path("runtime"))
    status.add_argument("--account")
    for name in ["retry", "resolve"]:
        recovery = sub.add_parser(name, help="Operator recovery of an unresolved task")
        recovery.add_argument("--runtime", type=Path, default=Path("runtime"))
        for arg in ["account", "game", "task", "window"]:
            recovery.add_argument("--" + arg, required=True)
        if name == "resolve":
            recovery.add_argument("--outcome", choices=["complete", "failed"], required=True)
            recovery.add_argument("--note", required=True)
    return p


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    store = None
    try:
        if args.command in {"status", "retry", "resolve"}:
            store = Store(args.runtime / "state.sqlite3")
            if args.command == "status":
                dump(store.status(args.account))
            elif args.command == "retry":
                store.retry_attention((args.account, args.game, args.task, args.window))
                dump({"status": "retry_enabled", "task": args.task})
            else:
                store.resolve((args.account, args.game, args.task, args.window), args.outcome, args.note)
                dump({"status": "resolved_by_operator", "task": args.task, "outcome": args.outcome})
            return 0
        adapter = load_adapter(args.adapter)
        if args.command == "validate":
            dump({
                "adapter": adapter.id,
                "status": "valid",
                "selectors": len(adapter.selectors),
                "tasks": [t.id for t in adapter.tasks],
                "note": "Configuration validation only; no real-game verification",
            })
            return 0
        if getattr(args, "tasks", None) and getattr(args, "goal", None):
            raise ConfigError("Use either --tasks or --goal")
        model = None
        chosen = args.tasks.split(",") if getattr(args, "tasks", None) else None
        if getattr(args, "goal", None):
            model = ModelClient.from_env()
            chosen = model.plan(adapter, args.goal)
        selected = select_tasks(adapter, chosen)
        if args.command == "plan":
            dump({
                "adapter": adapter.id,
                "tasks": [
                    {
                        "id": t.id,
                        "description": t.description,
                        "schedule": t.schedule,
                        "depends_on": t.depends_on,
                        "steps": [
                            {"id": s.id, "action": s.action, "target": s.target, "expect": s.expect, "risk": s.risk}
                            for s in t.steps
                        ],
                    }
                    for t in selected
                ],
            })
            return 0
        if args.command == "serve" and not 1 <= args.poll <= 60:
            raise ConfigError("--poll must be between 1 and 60 seconds")
        if args.device == "adb":
            if adapter.platform != "android":
                raise ConfigError("ADB only supports Android adapters")
            if not args.serial:
                raise ConfigError("--serial is required for ADB")
            if any(s.kind == "demo" for s in adapter.selectors.values()):
                raise ConfigError("A demo adapter cannot control an ADB device")
            if adapter.package.startswith("com.example."):
                raise ConfigError("Replace the example game.package before connecting a real game")
            device = ADBDevice(args.serial, args.adb)
        else:
            if any(s.kind not in {"demo", "all", "any"} for s in adapter.selectors.values()):
                raise ConfigError("The simulator only supports the demo adapter")
            from hashlib import sha256

            label = sha256(json.dumps([adapter.id, args.account]).encode()).hexdigest()[:24]
            device = DemoDevice(args.runtime / f"demo-{label}.json")
        if any(s.kind == "vlm" for s in adapter.selectors.values()) and model is None:
            model = ModelClient.from_env()
        vision = Vision(adapter, model, demo=args.device == "demo")
        if args.command == "inspect":
            if args.selectors:
                requested = args.selectors.split(",")
                if any(s not in adapter.selectors for s in requested):
                    raise ConfigError("Unknown selector in --selectors")
            else:
                requested = []
            frame = device.screenshot()
            args.runtime.mkdir(parents=True, exist_ok=True)
            path = args.runtime / "inspect.png"
            path.write_bytes(frame.png)
            matches = {}
            for name in requested:
                match = vision.find(name, frame)
                matches[name] = {"confidence": match.confidence, "box": match.box} if match else None
            dump({"screenshot": str(path.resolve()), "size": [frame.width, frame.height], "matches": matches})
            return 0
        store = Store(args.runtime / "state.sqlite3")
        runner = Runner(adapter, device, vision, store, args.account, args.runtime / "screenshots")
        while True:
            result = runner.run([t.id for t in selected])
            dump({"results": result})
            failed = any(
                r["status"] in {"failed", "attention", "dependency_pending", "running", "unavailable"}
                for r in result
            )
            if args.command == "run":
                return 1 if failed else 0
            if any(r["status"] == "attention" for r in result):
                return 1
            time.sleep(args.poll)
    except KeyboardInterrupt:
        dump({"status": "stopped"})
        return 130
    except AgentError as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False), file=sys.stderr)
        return 2
    finally:
        if store:
            store.close()


if __name__ == "__main__":
    raise SystemExit(main())
