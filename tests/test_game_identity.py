import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from slg_agent.device import DemoDevice, Frame
from slg_agent.errors import ConfigError, DeviceError
from slg_agent.game_identity import foreground_package, identify_game
from slg_agent.platform import SynchronizedDevice, Session
from slg_agent.web import create_app

ROOT=Path(__file__).resolve().parents[1]


class GameIdentityTests(unittest.TestCase):
    def device(self):
        inner=Mock(wraps=DemoDevice())
        inner.identity='adb:test'
        inner._run=Mock(side_effect=lambda *a:b'package:com.game.clash\npackage:org.game.other\n' if 'pm' in a else b'mCurrentFocus=Window{ab u0 com.game.clash/.GameActivity}')
        return SynchronizedDevice(inner)

    def test_foreground_vendor_formats(self):
        for text in ['mResumedActivity: ActivityRecord{ab u0 com.game.clash/.Game t123}',
                     'topResumedActivity=ActivityRecord{xy u0 com.game.clash/com.game.Game}',
                     'mCurrentFocus=Window{ab u0 com.game.clash/.GameActivity}']:
            self.assertEqual(foreground_package(text),'com.game.clash')
        self.assertIsNone(foreground_package('old task com.wrong.game/.Activity'))

    def test_vision_receives_frame_and_verified_candidates(self):
        device=self.device();model=Mock()
        model.complete.return_value=dict(package='com.game.clash',game_name='部落冲突',confidence=.98,reason='当前显示主城')
        game=identify_game(device,model,'探索当前游戏')
        self.assertEqual(game['game_name'],'部落冲突')
        self.assertFalse(game['launch_required'])
        args=model.complete.call_args.args
        payload=json.loads(args[1]);self.assertEqual(payload['foreground_package'],'com.game.clash')
        self.assertEqual(payload['installed_packages'],['com.game.clash','org.game.other'])
        self.assertGreater(args[2].width,0)
        device.inner.tap.assert_not_called();device.inner.launch.assert_not_called()

    def test_hallucinated_unknown_and_uncertain_games_rejected(self):
        for result in [dict(package='com.invented.game',game_name='Game',confidence=.99),
                       dict(package=None,game_name='',confidence=0),
                       dict(package='com.game.clash',game_name='Game',confidence=.7),
                       dict(package='com.game.clash',game_name='',confidence=.99),
                       dict(package='com.game.clash',game_name='Game',confidence=float('nan'))]:
            with self.subTest(result=result),self.assertRaises(ConfigError):
                identify_game(self.device(),Mock(complete=Mock(return_value=result)))

    def test_detection_from_launcher_requires_verified_installed_game(self):
        device=self.device()
        device.inner._run.side_effect=lambda *a:b'package:com.game.clash\n' if 'pm' in a else b'mCurrentFocus=Window{ab com.android.launcher/.Launcher}'
        model=Mock();model.complete.return_value=dict(package='com.game.clash',game_name='Game',confidence=.95)
        self.assertTrue(identify_game(device,model,'探索 Game')['launch_required'])

    def test_companion_foreground_can_identify_and_launch_game(self):
        device=self.device()
        device.inner._run.side_effect=lambda *a:b'package:com.game.clash\npackage:com.playops.link\n' if 'pm' in a else b'mCurrentFocus=Window{ab u0 com.playops.link/.MainActivity}'
        model=Mock();model.complete.return_value=dict(package='com.game.clash',game_name='部落冲突',confidence=.96)
        game=identify_game(device,model,'继续部落冲突')
        self.assertEqual(game['package'],'com.game.clash')
        self.assertTrue(game['launch_required'])

    def test_known_goal_with_installed_game_launches_without_opening(self):
        device=self.device()
        device.inner._run.side_effect=lambda *a: (b'package:com.supercell.clashofclans\npackage:com.playops.link\n'
                                                   if 'pm' in a else b'mCurrentFocus=Window{ab u0 com.playops.link/.MainActivity}')
        model=Mock();model.complete.return_value=dict(package=None,game_name='',confidence=0)
        game=identify_game(device,model,'打开部落冲突帮我过新手关')
        self.assertEqual(game['package'],'com.supercell.clashofclans')
        self.assertEqual(game['game_name'],'部落冲突')
        self.assertTrue(game['launch_required'])

    def test_lan_device_identifies_via_companion_commands(self):
        from PIL import Image
        out=io.BytesIO();Image.new('RGB',(24,24),'black').save(out,'PNG')
        frame=Frame(out.getvalue(),24,24)
        class Lan:
            lock=threading.RLock()
            def installed_packages(self): return ['com.supercell.clashofclans','com.playops.link']
            def foreground_package(self): return 'com.playops.link'
            def screenshot(self): return frame
        model=Mock();model.complete.return_value=dict(package='com.supercell.clashofclans',game_name='部落冲突',confidence=.97)
        game=identify_game(Lan(),model,'打开部落冲突')
        self.assertEqual(game['package'],'com.supercell.clashofclans')
        self.assertTrue(game['launch_required'])
        payload=json.loads(model.complete.call_args.args[1])
        self.assertEqual(payload['installed_packages'],['com.playops.link','com.supercell.clashofclans'])

    def test_identification_does_not_navigate_or_launch(self):
        device=self.device()
        model=Mock();model.complete.return_value=dict(package=None,game_name='',confidence=0)
        with self.assertRaisesRegex(ConfigError,'没有找到目标游戏'):
            identify_game(device,model,'找一个游戏')
        device.inner.home.assert_not_called()
        device.inner.tap.assert_not_called()
        device.inner.launch.assert_not_called()

    def test_finder_does_not_use_home_when_app_capability_is_missing(self):
        from PIL import Image
        out=io.BytesIO();Image.new('RGB',(24,24),'black').save(out,'PNG')
        frame=Frame(out.getvalue(),24,24)
        class OldApp:
            lock=threading.RLock()
            capabilities={'screenshot','gesture','launch','apps','foreground'}
            homes=0
            launches=[]
            def installed_packages(self): return ['com.supercell.clashofclans','com.playops.link']
            def foreground_package(self): return 'com.playops.link'
            def screenshot(self): return frame
            def home(self): self.homes+=1
            def launch(self,pkg): self.launches.append(pkg)
            def back(self): pass
            def tap(self,*a): pass
            def swipe(self,*a): pass
        device=OldApp(); model=Mock()
        model.complete.side_effect=[
            dict(package=None,game_name='',confidence=0),
            dict(found=False,action=dict(type='home',label='返回桌面',risk='navigation')),
            dict(found=False,action=dict(type='launch',package='com.supercell.clashofclans',label='打开部落冲突',risk='navigation')),
            dict(found=True,package='com.supercell.clashofclans',game_name='部落冲突',confidence=.96),
        ]
        game=identify_game(device,model,'找一个游戏')
        self.assertEqual(device.homes,0)
        self.assertEqual(device.launches,['com.supercell.clashofclans'])
        self.assertEqual(game['package'],'com.supercell.clashofclans')

    def test_ai_asks_user_when_phone_exploration_finds_nothing(self):
        device=self.device()
        device.inner._run.side_effect=lambda *a: (b'package:com.game.clash\n' if 'pm' in a
                                                   else b'mCurrentFocus=Window{ab u0 com.playops.link/.MainActivity}')
        model=Mock()
        model.complete.side_effect=[
            dict(package=None,game_name='',confidence=0),
            dict(found=False,action=None),
        ]
        with self.assertRaisesRegex(ConfigError,'没有找到目标游戏'):
            identify_game(device,model,'找一个游戏')

    def test_different_foreground_game_does_not_load_wrong_memory(self):
        model=Mock();model.complete.return_value=dict(package='org.game.other',game_name='Other game',confidence=.99)
        with self.assertRaisesRegex(ConfigError,'前台应用不一致'):
            identify_game(self.device(),model,'探索 Other game')

    def test_disconnected_phone_has_actionable_message(self):
        device=self.device();device.inner._run.side_effect=DeviceError('not found')
        with self.assertRaisesRegex(DeviceError,'已连接'):identify_game(device,Mock())


class GameIdentityAPITests(unittest.TestCase):
    def test_new_goals_reuse_selected_game_after_session_recreation(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app(ROOT,Path(folder));p=app.state.platform
            config=dict(id='phone',name='phone',mode='adb',serial='test',account='test',adapter_id='android_manual')
            p.sessions['phone']=Session(p,config,p.adapters['android_manual'],DemoDevice())
            fake=Mock();fake.complete.return_value=dict(screen='主城',observation='可见主城',stop=True,reason='观察结束')
            with TestClient(app) as client,patch('slg_agent.platform.identify_game',side_effect=AssertionError('must reuse selection')) as detect,patch.object(p,'agent_model_client',return_value=fake):
                headers={'X-Playops-Token':client.get('/api/bootstrap').json()['token']}
                aid=None
                for index in range(3):
                    if index==2:
                        p.sessions['phone'].close()
                        p.sessions['phone']=Session(p,config,p.adapters['android_manual'],DemoDevice())
                    body=dict(goal=f'新的目标 {index}',dry_run=True)
                    if index==0:body.update(package='com.game.clash',game_name='部落冲突')
                    response=client.post('/api/sessions/phone/agent/start',headers=headers,json=body)
                    self.assertEqual(response.status_code,200,response.text)
                    agent=response.json()['agent']
                    self.assertEqual(agent['package'],'com.game.clash')
                    self.assertEqual(agent['game_name'],'部落冲突')
                    self.assertEqual(agent['goal'],body['goal'])
                    if aid:self.assertEqual(agent['id'],aid)
                    aid=agent['id']
                    p.sessions['phone'].worker.join(3)
                    self.assertFalse(p.sessions['phone'].running)
                detect.assert_not_called()

    def test_start_without_package_resolves_identity_and_preserves_memory_key(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app(ROOT,Path(folder));p=app.state.platform
            config=dict(id='phone',name='phone',mode='adb',serial='test',account='test',adapter_id='android_manual')
            p.sessions['phone']=Session(p,config,p.adapters['android_manual'],DemoDevice())
            p.settings['sessions'].append(config)
            identified=dict(package='com.game.clash',game_name='部落冲突',confidence=.99,reason='game screenshot',launch_required=False)
            fake=Mock();fake.complete.return_value={'screen':'主城','observation':'可见主城','stop':True,'reason':'观察结束'}
            with TestClient(app) as client,patch('slg_agent.platform.identify_game',return_value=identified) as detect,patch.object(p,'agent_model_client',return_value=fake):
                headers={'X-Playops-Token':client.get('/api/bootstrap').json()['token']}
                r=client.post('/api/sessions/phone/agent/start',headers=headers,json={'goal':'探索当前游戏','dry_run':True})
                self.assertEqual(r.status_code,200,r.text)
                self.assertEqual(r.json()['agent']['game_name'],'部落冲突')
                self.assertEqual(r.json()['agent']['package'],'com.game.clash')
                detect.assert_called_once()
                p.sessions['phone'].worker.join(3)
                agents=client.get('/api/agents').json()['agents']
                self.assertEqual(agents[0]['game_name'],'部落冲突')
                self.assertEqual(agents[0]['package'],'com.game.clash')
                self.assertFalse(p.sessions['phone'].planning)

    def test_identification_failure_releases_session_and_creates_no_memory(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app(ROOT,Path(folder));p=app.state.platform
            p.sessions['phone']=Session(p,dict(id='phone',name='p',mode='adb',serial='test',account='test',adapter_id='android_manual'),p.adapters['android_manual'],DemoDevice())
            with TestClient(app) as client,patch('slg_agent.platform.identify_game',side_effect=ConfigError('请打开游戏')),patch.object(p,'agent_model_client',return_value=Mock()):
                h={'X-Playops-Token':client.get('/api/bootstrap').json()['token']}
                r=client.post('/api/sessions/phone/agent/start',headers=h,json={'goal':'探索当前游戏'})
                self.assertEqual(r.status_code,400)
                self.assertFalse(p.sessions['phone'].planning)
                self.assertFalse(p.sessions['phone'].running)
                self.assertEqual(client.get('/api/agents').json()['agents'],[])
                self.assertEqual(client.post('/api/sessions/phone/agent/identify',json={'goal':'test'}).status_code,403)
