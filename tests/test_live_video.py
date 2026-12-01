import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
from slg_agent.errors import DeviceError
from slg_agent.live_video import VideoHub, CONFIG_FLAG, KEY_FLAG, MAX_PACKET, packet_header
from slg_agent.web import create_app

ROOT=Path(__file__).resolve().parents[1]


class VideoTests(unittest.TestCase):
    def test_packet_validation(self):
        self.assertEqual(packet_header(struct.pack('>QI',KEY_FLAG|123,10)),(KEY_FLAG|123,10))
        for size in [0, MAX_PACKET+1]:
            with self.assertRaises(DeviceError):packet_header(struct.pack('>QI',0,size))

    def test_late_viewer_starts_with_config_and_keyframe(self):
        hub=VideoHub(None)
        hub._append(CONFIG_FLAG,b'config')
        hub._append(KEY_FLAG|1,b'old key')
        hub._append(2,b'old delta')
        hub._append(KEY_FLAG|3,b'new key')
        hub._append(4,b'new delta')
        after,packets,reset=hub.batch(None)
        self.assertTrue(reset)
        self.assertEqual([p[12:] for p in packets],[b'config',b'new key',b'new delta'])
        self.assertEqual(hub.batch(after)[1],[])
        hub._append(5,b'next delta')
        self.assertEqual([p[12:] for p in hub.batch(after)[1]],[b'next delta'])

    def test_backpressure_resynchronizes_at_keyframe(self):
        hub=VideoHub(None);hub._append(CONFIG_FLAG,b'config')
        hub._append(KEY_FLAG,b'key')
        for n in range(200):hub._append(n,b'delta')
        self.assertEqual(hub.batch(0)[1],[])
        hub._append(KEY_FLAG|201,b'fresh key')
        _,packets,reset=hub.batch(0)
        self.assertTrue(reset)
        self.assertEqual([p[12:] for p in packets],[b'config',b'fresh key'])
        self.assertLessEqual(len(hub.packets),180)

    def test_new_config_invalidates_previous_gop(self):
        hub=VideoHub(None);hub._append(CONFIG_FLAG,b'config')
        hub._append(KEY_FLAG,b'key');after,_,_=hub.batch(None)
        hub._append(CONFIG_FLAG,b'new config')
        self.assertEqual(hub.batch(after)[1],[])
        hub._append(KEY_FLAG,b'new key')
        self.assertEqual([p[12:] for p in hub.batch(after)[1]],[b'new config',b'new key'])

    def test_websocket_auth_origin_and_shared_lifecycle(self):
        from starlette.websockets import WebSocketDisconnect
        with tempfile.TemporaryDirectory() as folder:
            app=create_app(ROOT,Path(folder))
            hub=Mock()
            hub.stop.is_set.return_value=False
            hub.info.return_value=dict(width=592,height=1280,error=None)
            hub.batch.return_value=(1,[b'packet'],True)
            app.state.platform.sessions['phone']=SimpleNamespace(video=hub,power_state=None,close=Mock())
            with TestClient(app) as client:
                # The fake session intentionally only supplies the video interface.
                del app.state.platform.sessions['phone']
                token=client.get('/api/bootstrap').json()['token']
                app.state.platform.sessions['phone']=SimpleNamespace(video=hub,power_state=None,close=Mock())
                for origin,query in [('http://evil.example',token),('http://testserver','invalid')]:
                    with self.assertRaises(WebSocketDisconnect):
                        with client.websocket_connect('/api/sessions/phone/video?token='+query,headers={'Origin':origin}):pass
                with client.websocket_connect('/api/sessions/phone/video?token='+token,headers={'Origin':'http://testserver'}) as ws:
                    self.assertEqual(ws.receive_json()['type'],'metadata')
                    self.assertEqual(ws.receive_json()['type'],'reset')
                    self.assertEqual(ws.receive_bytes(),b'packet')
                hub.subscribe.assert_called_once()
            hub.unsubscribe.assert_called_once()
