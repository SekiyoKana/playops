import json
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from slg_agent.errors import ConfigError, DeviceError
from slg_agent.wireless import WirelessADB, endpoint


def result(stdout=b"", returncode=0, stderr=b""):
    return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)


class WirelessTests(unittest.TestCase):
    def setUp(self):
        self.runtime = Mock()
        self.runtime.ensure.return_value = "/bundled/platform-tools/adb"
        self.wifi = WirelessADB(self.runtime)

    def test_normalized_endpoints(self):
        self.assertEqual(endpoint(" 192.168.1.20:05555 "), "192.168.1.20:5555")
        self.assertEqual(endpoint("[fe80::1%en0]:37123"), "[fe80::1%en0]:37123")
        self.assertEqual(endpoint("[fd00::2]:39567"), "[fd00::2]:39567")
        self.assertEqual(endpoint("127.0.0.1:5555"), "127.0.0.1:5555")

    def test_reject_invalid_addresses_before_process_execution(self):
        for address in ["192.168.1.1", "-s 123", "host.example:5555", "1.1.1.1:0", "1.1.1.1:65536", "0.0.0.0:5555", "224.0.0.1:5555", "192.168.1.1:5555;touch /tmp/file", "[fe80::1%bad/interface]:5555", "::1:5555"]:
            with self.subTest(address=address), patch("slg_agent.wireless.subprocess.run") as run:
                with self.assertRaises(ConfigError):
                    self.wifi.connect(address)
                run.assert_not_called()

    def test_pair_code_sent_through_stdin_not_argv_or_result(self):
        with patch("slg_agent.wireless.subprocess.run", return_value=result(b"Successfully paired to 192.168.1.20:37123 [guid=peer]")) as run:
            paired = self.wifi.pair("192.168.1.20:37123", "123456")
        self.assertEqual(run.call_args.args[0], [self.runtime.ensure(), "pair", "192.168.1.20:37123"])
        self.assertEqual(run.call_args.kwargs["input"], b"123456\n")
        self.assertEqual(paired["status"], "paired")
        self.assertNotIn("123456", json.dumps(paired))
        self.assertNotIn("guid", json.dumps(paired))

    def test_pair_failures_and_code_validation_do_not_leak_output(self):
        with patch("slg_agent.wireless.subprocess.run", return_value=result(b"123456: wrong pairing code", 1)):
            with self.assertRaises(DeviceError) as error:
                self.wifi.pair("192.168.1.20:37123", "123456")
            self.assertNotIn("123456", str(error.exception))
        for code in ["12345", "1234567", "12x456", "１２３４５６"]:
            with patch("slg_agent.wireless.subprocess.run") as run:
                with self.assertRaises(ConfigError):
                    self.wifi.pair("192.168.1.20:37123", code)
                run.assert_not_called()

    def test_connect_verifies_get_state(self):
        with patch("slg_agent.wireless.subprocess.run", side_effect=[result(b"connected to 192.168.1.20:39567"), result(b"device\n")]) as run:
            connected = self.wifi.connect("192.168.1.20:39567")
        self.assertEqual(connected["serial"], "192.168.1.20:39567")
        self.assertEqual(run.call_args.args[0][-3:], ["-s", "192.168.1.20:39567", "get-state"])

    def test_zero_exit_connect_failure_does_not_report_success(self):
        with patch("slg_agent.wireless.subprocess.run", side_effect=[result(b"failed to connect"), result(b"", 1, b"device not found")]):
            with self.assertRaises(DeviceError):
                self.wifi.connect("192.168.1.20:39567")
        with patch("slg_agent.wireless.subprocess.run", side_effect=[result(b"already connected"), result(b"offline\n")]):
            with self.assertRaises(DeviceError):
                self.wifi.connect("192.168.1.20:39567")

    def test_timeout_has_actionable_error(self):
        with patch("slg_agent.wireless.subprocess.run", side_effect=subprocess.TimeoutExpired("adb", 20)):
            with self.assertRaisesRegex(DeviceError, "超时"):
                self.wifi.connect("192.168.1.20:39567")

    def test_disconnect_targets_only_requested_address(self):
        with patch("slg_agent.wireless.subprocess.run", return_value=result(b"disconnected 192.168.1.20:39567")) as run:
            disconnected = self.wifi.disconnect("192.168.1.20:39567")
        self.assertEqual(disconnected["status"], "disconnected")
        self.assertEqual(run.call_args.args[0][-2:], ["disconnect", "192.168.1.20:39567"])
        with patch("slg_agent.wireless.subprocess.run", return_value=result(b"unknown response")):
            with self.assertRaises(DeviceError):
                self.wifi.disconnect("192.168.1.20:39567")

    def test_usb_tcpip_requires_authorized_usb_transport(self):
        with patch("slg_agent.wireless.subprocess.run", side_effect=[result(b"List of devices attached\nUSB123 device usb:1-2 product:phone model:Pixel\n"), result(b"restarting in TCP mode port: 5555\n")]) as run:
            enabled = self.wifi.enable_tcpip("USB123", 5555)
        self.assertEqual(enabled["status"], "tcpip_enabled")
        self.assertEqual(run.call_args.args[0][-4:], ["-s", "USB123", "tcpip", "5555"])
        for listing in [b"USB123 unauthorized usb:1-2\n", b"USB123 device product:phone\n"]:
            with patch("slg_agent.wireless.subprocess.run", return_value=result(listing)) as run:
                with self.assertRaises(DeviceError):
                    self.wifi.enable_tcpip("USB123", 5555)
                self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main()
