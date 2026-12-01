import io
import json
import tempfile
import threading
import unittest
from unittest.mock import Mock
from PIL import Image, ImageDraw
from slg_agent.autonomous import AutonomousAgent
from slg_agent.device import DemoDevice, Frame
from slg_agent.agent_memory import AgentMemory
from slg_agent.image_hash import dhash, distance


class HomeNavigationTests(unittest.TestCase):
    def test_other_app_home_swipe_icon_then_target_without_launch(self):
        device=Mock(wraps=DemoDevice())
        model=Mock()
        model.complete.side_effect=[
            dict(screen='浏览器',screen_context='other',observation='当前为其他应用',
                 action=dict(type='tap',label='无关按钮',risk='navigation',confidence=.99,box=[.1,.1,.2,.2])),
            dict(screen='主屏',screen_context='launcher',observation='需要翻页',
                 action=dict(type='swipe',label='主屏翻页',risk='navigation',confidence=.99,path=[.8,.5,.2,.5],duration_ms=300)),
            dict(screen='主屏',screen_context='launcher',observation='可见游戏图标',
                 action=dict(type='tap',label='点击游戏图标',risk='navigation',confidence=.99,box=[.1,.2,.3,.4])),
            dict(screen='目标游戏',screen_context='target_game',observation='游戏已打开',done=True,reason='完成')]
        settings=dict(package='com.test.game',game_name='测试游戏',minutes=1,max_actions=6,max_model_calls=6,
                      allowed_risks=['navigation'],plugins=['mobile_use','memory'],resume=False,
                      frame_settle_attempts=0,launch_required=True,probe_after_miss=False)
        with tempfile.TemporaryDirectory() as folder:
            result=AutonomousAgent(device,folder,'进入测试游戏',settings,threading.Event(),model=model).run()
            self.assertEqual(result['status'],'completed')
            self.assertEqual([call[0] for call in device.method_calls if call[0] in {'home','swipe','tap','launch'}],['home','swipe','tap'])
            device.launch.assert_not_called()
            with AgentMemory(folder) as memory:
                actions=[r['action']['type'] for r in memory.recent() if r['action']]
                self.assertEqual(actions,['home','swipe','tap'])
            self.assertIn('禁止使用 launch',model.complete.call_args.args[0])
            self.assertTrue(json.loads(model.complete.call_args.args[1])['recovery_home_sent'])

    def test_observation_never_returns_home(self):
        model=Mock();model.complete.return_value=dict(screen='其他应用',screen_context='other',stop=True,reason='仅观察')
        device=Mock(wraps=DemoDevice())
        settings=dict(package='com.test.game',minutes=1,max_actions=2,max_model_calls=2,allowed_risks=['navigation'],
                      plugins=['mobile_use'],dry_run=True,launch_required=True)
        with tempfile.TemporaryDirectory() as folder:
            AutonomousAgent(device,folder,'test',settings,threading.Event(),model=model).run()
        device.home.assert_not_called();device.launch.assert_not_called();device.tap.assert_not_called()

    def test_chat_refresh_allows_navigation_and_does_not_count_as_progress(self):
        def frame(columns, header_color='navy'):
            image = Image.new('RGB', (200, 400), 'black')
            draw = ImageDraw.Draw(image)
            draw.rectangle((0, 0, 199, 23), fill=header_color)
            draw.rectangle((0, 379, 199, 399), fill='gray')
            for x in columns:
                draw.rectangle((x, 45, x+21, 352), fill='white')
            out = io.BytesIO()
            image.save(out, 'PNG')
            return Frame(out.getvalue(), 200, 400)

        chat = frame([0, 50, 100, 150])
        new_messages = frame([25, 75, 125, 175])
        main = frame([25, 75, 125, 175], header_color='orange')
        self.assertGreater(distance(dhash(chat.png), dhash(new_messages.png)), 12)

        back = dict(screen='聊天面板（世界页签）', screen_context='target_game',
                    action=dict(type='back', risk='navigation', label='退出聊天'))
        close = dict(screen='聊天面板（世界页签）', screen_context='target_game',
                     action=dict(type='tap', risk='navigation', label='关闭聊天', confidence=.95,
                                 box=[.9, .01, .99, .05]))
        done = dict(screen='营地主城', done=True, reason='完成')
        for name, frames, decisions, expected_outcomes, expected_inputs in (
            ('back_exits', [chat, new_messages, main, main], [back], ['screen_changed'], ['back']),
            ('back_then_close', [chat, new_messages, chat, new_messages, chat, main, main],
             [back, close], ['no_visible_change', 'screen_changed'], ['back', 'tap']),
            ('header_changes', [chat, main, main], [back], ['stale_screen'], []),
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                device, model = Mock(), Mock()
                device.screenshot.side_effect = frames
                model.complete.side_effect = [*decisions, done]
                settings = dict(package='com.test.game', minutes=1, max_actions=4, max_model_calls=4,
                                allowed_risks=['navigation'], plugins=['mobile_use'], frame_settle_attempts=0)
                agent = AutonomousAgent(device, folder, '返回营地主城', settings, threading.Event(), model=model)

                result = agent.run()

                self.assertEqual(result['status'], 'completed', result)
                inputs = [call[0] for call in device.method_calls if call[0] in {'back', 'tap'}]
                self.assertEqual(inputs, expected_inputs)
                with AgentMemory(folder) as memory:
                    steps = [row for row in memory.recent() if row['action']]
                    self.assertEqual([row['outcome'] for row in steps], expected_outcomes)
