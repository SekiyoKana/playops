import tempfile
import json
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from PIL import Image
from slg_agent.platform import StoreContext, letterbox_crop
from slg_agent.web import create_app

ROOT = Path(__file__).resolve().parents[1]


class LetterboxCropTests(unittest.TestCase):
    def test_crops_black_bars_from_landscape_game(self):
        image = Image.new('RGB', (100, 200), 'black')
        for x in range(100):
            for y in range(75, 125):
                image.putpixel((x, y), (20, 80, 20))
        cropped, box = letterbox_crop(image)
        self.assertEqual(cropped.size, (100, 50))
        self.assertAlmostEqual(box[1], 0.375, places=3)
        self.assertAlmostEqual(box[3], 0.625, places=3)
        plain, plain_box = letterbox_crop(Image.new('RGB', (100, 100), 'black'))
        self.assertEqual(plain.size, (100, 100))
        self.assertEqual(plain_box, (0.0, 0.0, 1.0, 1.0))


class PlatformTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = create_app(ROOT, Path(self.temp.name))
        for session in self.app.state.platform.sessions.values():
            session.device.demo_delay = .04
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.bootstrap = self.client.get("/api/bootstrap").json()
        self.headers = {"X-Playops-Token": self.bootstrap["token"]}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.temp.cleanup()

    def wait_idle(self):
        end = time.monotonic() + 8
        while time.monotonic() < end:
            result = self.client.get("/api/sessions/demo").json()
            if not result["running"]:
                return result
            time.sleep(.03)
        self.fail("Worker did not finish")

    def test_static_ui_and_request_validation(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("PLAYOPS", response.text)
        self.assertEqual(response.headers.get("cache-control"), "no-cache")
        self.assertRegex(response.text, r'/assets/android-plugin\.js\?v=\d+')
        self.assertRegex(response.text, r'/assets/style\.css\?v=\d+')
        self.assertEqual(self.client.get("/assets/app.js").status_code, 200)
        self.assertEqual(self.client.get("/assets/app.js").headers.get("cache-control"), "no-cache")
        self.assertEqual(self.client.post("/api/demo/reset", json={}).status_code, 403)
        stale = self.client.post("/api/demo/reset", headers={"X-Playops-Token": "expired"}, json={})
        self.assertEqual(stale.status_code, 403)
        self.assertEqual(stale.json()["code"], "token_expired")
        bad_origin = {**self.headers, "Origin": "http://other-site.example"}
        self.assertEqual(self.client.post("/api/demo/reset", headers=bad_origin, json={}).status_code, 403)
        self.assertEqual(self.client.get("/api/bootstrap", headers={"Host": "other-site.example"}).status_code, 403)
        self.assertEqual(self.client.post("/api/sessions/demo/run", headers=self.headers, json={"tasks": []}).status_code, 422)

    def test_tasks_start_in_ui_api_and_produce_evidence(self):
        response = self.client.post("/api/sessions/demo/run", headers=self.headers,
                                    json={"tasks": ["daily_rewards", "alliance_help", "city_queues", "resource_gather"]})
        self.assertEqual(response.status_code, 200)
        result = self.wait_idle()
        self.assertEqual([r["status"] for r in result["result"]], ["complete"] * 4)
        self.assertGreater(result["verified_actions"], 0)
        event = next(e for e in result["events"] if e["kind"] == "task_complete")
        evidence = self.client.get(f"/api/evidence/{event['id']}")
        self.assertEqual(evidence.status_code, 200)
        self.assertTrue(evidence.content.startswith(b"\x89PNG"))
        self.assertEqual(self.client.get("/api/evidence/99999").status_code, 404)

    def test_shared_live_frame_cache_updates(self):
        session = self.app.state.platform.session("demo")
        end = time.monotonic() + 4
        while not session.frames.stats()["connected"] and time.monotonic() < end:
            time.sleep(.02)
        response = self.client.get("/api/sessions/demo/frame.jpg")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"\xff\xd8"))
        first = session.frames.stats()["sequence"]
        self.app.state.platform.session("demo")
        self.assertIs(self.app.state.platform.session("demo").frames.thread, session.frames.thread)
        time.sleep(.8)
        self.assertGreater(session.frames.stats()["sequence"], first)

    def test_candidate_preview_serves_the_requested_source_frame(self):
        from slg_agent.agent_memory import AgentMemory
        from slg_agent.autonomous import save_evidence
        aid='a'*32
        directory=self.app.state.platform.agents_directory/aid
        with AgentMemory(directory):
            pass
        frame=self.app.state.platform.sessions['demo'].device.screenshot()
        frame_id='b'*32
        path=directory/'region-previews'/(frame_id+'.jpg')
        save_evidence(frame,path)
        url=f'/api/agents/{aid}/region-previews/{frame_id}.jpg'
        response=self.client.get(url)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.content,path.read_bytes())
        self.assertEqual(response.headers['content-type'],'image/jpeg')
        self.assertEqual(response.headers['cache-control'],'no-store')
        self.assertEqual(self.client.get(url.replace(frame_id,'c'*32)).status_code,404)
        self.assertEqual(self.client.get(url.replace(frame_id,'invalid')).status_code,404)

    def test_scheduled_worker_stop_and_demo_reset(self):
        self.client.post("/api/sessions/demo/run", headers=self.headers,
                         json={"tasks": ["daily_rewards"], "scheduled": True})
        time.sleep(.15)
        self.assertEqual(self.client.post("/api/demo/reset", headers=self.headers, json={}).status_code, 409)
        self.assertEqual(self.client.post("/api/sessions/demo/stop", headers=self.headers, json={}).status_code, 200)
        self.wait_idle()
        self.assertEqual(self.client.post("/api/demo/reset", headers=self.headers, json={}).status_code, 200)
        result = self.client.get("/api/sessions/demo").json()
        self.assertTrue(all(t["status"] == "pending" for t in result["tasks"]))
        self.assertEqual(result["verified_actions"], 0)

    def test_model_secret_is_saved_but_never_returned(self):
        body = {"base_url": "http://127.0.0.1:8000/v1", "name": "test-vlm", "api_key": "secret-test-only"}
        response = self.client.put("/api/model", headers=self.headers, json=body)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["has_key"])
        self.assertNotIn("secret-test-only", response.text)
        self.assertNotIn("secret-test-only", self.client.get("/api/bootstrap").text)
        self.assertEqual((Path(self.temp.name)/"platform.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.client.post("/api/sessions/demo/plan", headers=self.headers, json={"goal": "help allies"}).status_code, 404)
        with patch.object(self.app.state.platform.model_client().__class__, "plan", return_value=["alliance_help"]):
            response = self.client.post("/api/sessions/demo/agent/skill", headers=self.headers,
                                        json={"skill": "plan_tasks", "goal": "help allies"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([t["id"] for t in response.json()["tasks"]], ["alliance_help"])

    def test_adapter_toml_import_is_removed_and_demo_is_restricted(self):
        response = self.client.post("/api/adapters", headers=self.headers, json={"content": "[game]"})
        self.assertEqual(response.status_code, 405)
        self.assertEqual(self.client.post("/api/sessions", headers=self.headers, json={"serial": "emulator-5554", "adapter_id": "demo_slg", "account": "main", "name": "test"}).status_code, 400)

    def test_recovery_api_preserves_operator_note(self):
        platform = self.app.state.platform
        session = platform.sessions["demo"]
        key = (session.config["account"], session.adapter.id, "daily_rewards", "daily:2026-11-01")
        with StoreContext(platform.db_path) as store:
            store.claim(key, "test", 60, 2)
            store.finish(key, "test", "attention", "unverified input")
        response = self.client.post("/api/sessions/demo/recover", headers=self.headers,
                                    json={"task": key[2], "window": key[3], "outcome": "complete", "note": "Checked in game"})
        self.assertEqual(response.status_code, 200)
        result = self.client.get("/api/sessions/demo").json()
        self.assertEqual(result["runs"][0]["status"], "complete")
        self.assertEqual(result["events"][0]["detail"]["note"], "Checked in game")

    def test_device_scan_uses_bundled_runtime_without_path_setting(self):
        from types import SimpleNamespace
        runtime = self.app.state.platform.adb_runtime
        runtime.ensure()
        with patch("slg_agent.platform.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=b"List of devices attached\nemulator-5554 device product:sdk model:Pixel_9\n")) as run:
            result = self.client.get("/api/devices").json()
        self.assertTrue(result["available"])
        self.assertEqual(result["devices"][0]["serial"], "emulator-5554")
        self.assertEqual(run.call_args.args[0][0], runtime.path)
        self.assertEqual(result["runtime"]["source"], "bundled")
        self.assertNotIn("adb", self.bootstrap)
        self.assertEqual(self.client.get("/api/adb-runtime").json()["status"], "ready")
        self.assertEqual(self.client.post("/api/adb-runtime/prepare", headers=self.headers, json={}).status_code, 200)

    def test_wireless_routes_pair_connect_disconnect_and_no_secret_persistence(self):
        from types import SimpleNamespace
        self.app.state.platform.adb_runtime.ensure()
        def output(text):
            return SimpleNamespace(returncode=0, stdout=text.encode(), stderr=b"")
        with patch("slg_agent.wireless.subprocess.run", side_effect=[output("Successfully paired to device"), output("connected"), output("device\n"), output("disconnected")]):
            paired = self.client.post("/api/wireless/pair", headers=self.headers, json={"address": "192.168.1.20:37123", "code": "123456"})
            connected = self.client.post("/api/wireless/connect", headers=self.headers, json={"address": "192.168.1.20:39567"})
            disconnected = self.client.post("/api/wireless/disconnect", headers=self.headers, json={"address": "192.168.1.20:39567"})
        self.assertEqual(paired.json()["status"], "paired")
        self.assertEqual(connected.json()["serial"], "192.168.1.20:39567")
        self.assertEqual(disconnected.json()["status"], "disconnected")
        self.assertNotIn("123456", paired.text)
        self.assertNotIn("123456", json.dumps(self.app.state.platform.settings))
        self.assertEqual(self.client.post("/api/wireless/connect", json={"address": "192.168.1.20:39567"}).status_code, 403)
        invalid = self.client.post("/api/wireless/pair", headers=self.headers, json={"address": "192.168.1.20:37123", "code": "secret-bad-code"})
        self.assertEqual(invalid.status_code, 400)
        self.assertNotIn("secret-bad-code", invalid.text)

    def test_cannot_disconnect_transport_with_active_session(self):
        from types import SimpleNamespace
        session = SimpleNamespace(config={"serial": "192.168.1.20:39567"}, lock=threading.RLock(), running=True, planning=False)
        platform = self.app.state.platform
        platform.sessions["wireless-test"] = session
        try:
            with patch.object(platform.wireless, "disconnect") as disconnect:
                response = self.client.post("/api/wireless/disconnect", headers=self.headers, json={"address": "192.168.1.20:39567"})
                self.assertEqual(response.status_code, 409)
                disconnect.assert_not_called()
        finally:
            del platform.sessions["wireless-test"]

    def test_wireless_transport_can_attach_to_frame_and_task_session(self):
        from slg_agent.device import DemoDevice
        from types import SimpleNamespace
        platform = self.app.state.platform
        from tests.test_yolo_adapter import bundle
        adapter = bundle(platform.runtime, key='wifi_slg')
        platform.adapters[adapter.id] = adapter
        platform.adb_runtime.ensure()
        with patch("slg_agent.wireless.subprocess.run", side_effect=[SimpleNamespace(returncode=0, stdout=b"connected", stderr=b""), SimpleNamespace(returncode=0, stdout=b"device\n", stderr=b"")]):
            response = self.client.post("/api/wireless/connect", headers=self.headers, json={"address": "192.168.1.20:39567"})
        serial = response.json()["serial"]
        with patch("slg_agent.platform.ADBDevice") as device:
            device.return_value = DemoDevice()
            response = self.client.post("/api/sessions", headers=self.headers, json={"serial": serial, "adapter_id": "wifi_slg", "account": "wifi-main", "name": "Wi-Fi 手机"})
        self.assertEqual(response.status_code, 201)
        key = response.json()["id"]
        detail = self.client.get(f"/api/sessions/{key}").json()
        self.assertEqual(detail["serial"], serial)
        self.assertEqual(detail["mode"], "adb")
        end = time.monotonic() + 3
        while time.monotonic() < end:
            frame = self.client.get(f"/api/sessions/{key}/frame.jpg")
            if frame.status_code == 200:
                break
            time.sleep(.03)
        self.assertEqual(frame.status_code, 200)
        self.assertTrue(frame.content.startswith(b"\xff\xd8"))

    def test_usb_tcpip_route(self):
        platform = self.app.state.platform
        with patch.object(platform.wireless, "enable_tcpip", return_value={"status": "tcpip_enabled", "port": 5555}) as enable:
            response = self.client.post("/api/wireless/tcpip", headers=self.headers, json={"serial": "USB123", "port": 5555})
            self.assertEqual(response.status_code, 200)
            enable.assert_called_once_with("USB123", 5555)


if __name__ == "__main__":
    unittest.main()
