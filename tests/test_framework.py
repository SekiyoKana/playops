import io
import json
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

from PIL import Image

from slg_agent.config import Selector, load_adapter
from slg_agent.device import ADBDevice, DemoDevice, Frame
from slg_agent.errors import ConfigError, DeviceError, VisionError
from slg_agent.model import ModelClient
from slg_agent.runner import Runner, select_tasks, task_window
from slg_agent.store import Store
from slg_agent.vision import Vision

ROOT = Path(__file__).resolve().parents[1]


class FrameworkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.adapter = load_adapter(ROOT / "src/slg_agent/adapters/demo_slg.json")
        self.store = Store(self.root / "state.sqlite3")
        self.device = DemoDevice()

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def runner(self, device=None, adapter=None):
        adapter = adapter or self.adapter
        return Runner(adapter, device or self.device, Vision(adapter, demo=True), self.store,
                      "test-account", self.root / "artifacts", emit=lambda _: None)

    def test_all_demo_workflows_and_same_window_deduplication(self):
        runner = self.runner()
        result = runner.run()
        self.assertEqual([r["status"] for r in result], ["complete"] * 4)
        action_count = len(self.device.actions)
        result = runner.run()
        self.assertTrue(all(r["status"] == "already_complete" for r in result))
        self.assertEqual(action_count, len(self.device.actions))
        self.assertTrue(all(self.device.state[k] for k in ["daily_done", "help_done", "build_busy", "train_busy", "march_busy"]))

    def test_persisted_device_and_scheduler_survive_restart(self):
        path = self.root / "device.json"
        first = DemoDevice(path)
        self.runner(first).run(["daily_rewards"])
        reopened = DemoDevice(path)
        result = self.runner(reopened).run(["daily_rewards"])
        self.assertEqual(result[0]["status"], "already_complete")
        self.assertEqual(reopened.actions, [])
        self.assertTrue(reopened.state["daily_done"])

    def test_daily_window_uses_game_reset_hour(self):
        task = self.adapter.tasks[0]
        before = datetime(2026, 11, 2, 3, 59, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()
        after = datetime(2026, 11, 2, 4, 0, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()
        self.assertEqual(task_window(self.adapter, task, before), "daily:2026-11-01")
        self.assertEqual(task_window(self.adapter, task, after), "daily:2026-11-02")

    def test_unsafe_uncertain_input_is_not_replayed(self):
        class LostResponse(DemoDevice):
            def tap(self, x, y):
                was_done = self.state["daily_done"]
                super().tap(x, y)
                if self.state["daily_done"] and not was_done:
                    raise DeviceError("Connection lost after input")
        device = LostResponse()
        result = self.runner(device).run(["daily_rewards"])
        self.assertEqual(result[0]["status"], "attention")
        self.assertTrue(Path(result[0]["screenshot"]).is_file())
        count = len(device.actions)
        result = self.runner(device).run(["daily_rewards"])
        self.assertEqual(result[0]["status"], "attention")
        self.assertEqual(count, len(device.actions))
        task = self.adapter.tasks[0]
        key = ("test-account", self.adapter.id, task.id, task_window(self.adapter, task))
        self.store.retry_attention(key)
        result = self.runner(device).run(["daily_rewards"])
        self.assertEqual(result[0]["status"], "complete")
        # The claim input was issued exactly once across recovery.
        claims = [a for a in device.actions if a[0] == "tap" and a[2] > 500]
        self.assertEqual(len(claims), 1)

    def test_unknown_pending_action_from_previous_window_blocks_new_work(self):
        key = ("test-account", self.adapter.id, "daily_rewards", "daily:2000-01-01")
        self.store.claim(key, "dead-worker", 120, 2)
        self.store.begin_action(key, "claim_rewards", {"action": "tap"})
        result = self.runner().run()
        self.assertEqual(result[0]["status"], "attention")
        self.assertEqual(self.device.actions, [])
        self.store.db.execute("UPDATE runs SET lease=0")
        self.store.resolve(key, "complete", "Operator verified the old reward was received")
        self.assertEqual(self.runner().run()[0]["status"], "complete")

    def test_device_and_account_mutex(self):
        self.assertTrue(self.store.lock_device(self.device.identity, "other-worker", 120))
        with self.assertRaisesRegex(Exception, "active worker"):
            self.runner().run()
        self.assertEqual(self.device.actions, [])

    def test_policy_is_checked_before_any_input(self):
        adapter = replace(self.adapter, allowed_risks=frozenset({"navigation"}))
        with self.assertRaises(ConfigError):
            self.runner(adapter=adapter).run()
        self.assertEqual(self.device.actions, [])

    def test_dependencies_are_closed_and_preserve_catalog_order(self):
        tasks = list(self.adapter.tasks)
        tasks[1] = replace(tasks[1], depends_on=(tasks[0].id,))
        adapter = replace(self.adapter, tasks=tuple(tasks))
        selected = select_tasks(adapter, [tasks[1].id])
        self.assertEqual([t.id for t in selected], [tasks[0].id, tasks[1].id])

    def test_blocked_screen_stops_without_input(self):
        adapter = replace(self.adapter, blocked=("city",))
        result = self.runner(adapter=adapter).run()
        self.assertEqual(result[0]["status"], "attention")
        self.assertEqual(self.device.actions, [])

    def test_pending_input_recovers_after_hard_crash_by_visual_verification(self):
        class Crash(DemoDevice):
            def tap(self, x, y):
                was_done = self.state["daily_done"]
                super().tap(x, y)
                if self.state["daily_done"] and not was_done:
                    raise KeyboardInterrupt()
        device = Crash()
        with self.assertRaises(KeyboardInterrupt):
            self.runner(device).run(["daily_rewards"])
        self.store.db.execute("UPDATE runs SET lease=0")
        result = self.runner(device).run(["daily_rewards"])
        self.assertEqual(result[0]["status"], "complete")
        pending = self.store.db.execute("SELECT COUNT(*) FROM actions WHERE status='pending'").fetchone()[0]
        self.assertEqual(pending, 0)

    def test_model_rejects_unknown_task_and_invalid_coordinates(self):
        client = ModelClient("http://localhost:8000/v1", "test-model")
        with patch.object(client, "complete", return_value={"tasks": ["shell_exec"]}):
            with self.assertRaises(VisionError):
                client.plan(self.adapter, "complete dailies")
        selectors = {"bad": Selector("bad", "vlm", {"text": "claim"})}
        adapter = replace(self.adapter, selectors=selectors)
        with patch.object(client, "complete", return_value={"found": True, "confidence": 1, "box": [-1, 0, 1, 1]}):
            with self.assertRaises(VisionError):
                Vision(adapter, client).find("bad", self.device.screenshot())

    def test_adb_transport_uses_explicit_serial_and_argv(self):
        frame = self.device.screenshot()
        with patch("slg_agent.device.shutil.which", return_value="/usr/bin/adb"), patch("slg_agent.device.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = frame.png
            device = ADBDevice("emulator-5554", "adb")
            self.assertEqual(device.screenshot().width, 540)
            device.tap(20, 40)
            self.assertEqual(run.call_args.args[0], ["adb", "-s", "emulator-5554", "shell", "input", "tap", "20", "40"])

    def test_template_locates_element_inside_roi(self):
        try:
            import cv2
        except ImportError:
            self.skipTest("OpenCV optional dependency not installed")
        template = Image.new("RGB", (20, 20), "#ad5320")
        template.paste("white", (5, 3, 12, 17))
        template.save(self.root / "button.png")
        source = Image.new("RGB", (200, 200), "black")
        source.paste(template, (140, 120))
        buf = io.BytesIO()
        source.save(buf, format="PNG")
        adapter = replace(self.adapter, path=self.root / "adapter.toml", selectors={
            "button": Selector("button", "template", {"image": "button.png", "roi": [.5, .5, 1., 1.], "threshold": .95})})
        match = Vision(adapter).find("button", Frame(buf.getvalue(), 200, 200))
        self.assertIsNotNone(match)
        self.assertAlmostEqual(match.box[0], .7, places=2)
        self.assertAlmostEqual(match.box[1], .6, places=2)

    def test_config_rejects_missing_postcondition_and_composite_cycle(self):
        from slg_agent.config import _parse
        import json
        data = json.loads(self.adapter.path.read_text())
        data["tasks"][0]["steps"][0]["expect"] = "unknown"
        with self.assertRaises(ConfigError):
            _parse(self.adapter.path, data)
        data["tasks"][0]["steps"][0]["expect"] = "city"
        data["selectors"]["queues_busy"]["selectors"] = ["queues_busy"]
        with self.assertRaises(ConfigError):
            _parse(self.adapter.path, data)

    def test_model_http_transport_and_image_payload(self):
        captured = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                captured.append({"path": self.path, "auth": self.headers.get("Authorization"),
                                 "body": json.loads(self.rfile.read(int(self.headers["Content-Length"])))})
                body = json.dumps({"choices": [{"message": {"content": json.dumps({"found": False})}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = ModelClient(f"http://127.0.0.1:{server.server_port}/v1", "test-vlm", "test-key")
            result = client.complete("Locate only", "claim button", self.device.screenshot())
            self.assertEqual(result, {"found": False})
            self.assertEqual(captured[0]["path"], "/v1/chat/completions")
            self.assertEqual(captured[0]["auth"], "Bearer test-key")
            self.assertEqual(captured[0]["body"]["model"], "test-vlm")
            image = captured[0]["body"]["messages"][1]["content"][1]["image_url"]["url"]
            self.assertTrue(image.startswith("data:image/png;base64,"))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_ocr_matches_only_target_word_span(self):
        from types import SimpleNamespace
        header = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        rows = ("5\t1\t1\t1\t1\t1\t10\t20\t40\t20\t98\tClaim\n"
                "5\t1\t1\t1\t1\t2\t100\t20\t50\t20\t97\tPurchase\n")
        adapter = replace(self.adapter, selectors={"claim": Selector("claim", "ocr", {"text": "Claim"})})
        with patch("slg_agent.vision.shutil.which", return_value="tesseract"), patch("slg_agent.vision.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=(header + rows).encode())):
            match = Vision(adapter).find("claim", self.device.screenshot())
        self.assertAlmostEqual(match.box[0], 10 / 540)
        self.assertAlmostEqual(match.box[2], 50 / 540)

    def test_retryable_navigation_obeys_attempt_limit(self):
        step = replace(self.adapter.tasks[0].steps[0], expect="claim", timeout=.05)
        task = replace(self.adapter.tasks[0], steps=(step,))
        adapter = replace(self.adapter, tasks=(task,))
        runner = self.runner(adapter=adapter)
        self.assertEqual(runner.run()[0]["status"], "failed")
        self.assertEqual(runner.run()[0]["status"], "failed")
        before = len(self.device.actions)
        result = runner.run()
        self.assertTrue(result[0]["skipped"])
        self.assertEqual(len(self.device.actions), before)


if __name__ == "__main__":
    unittest.main()
