import json
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from slg_agent.agent_memory import AgentMemory
from slg_agent.autonomous import AutonomousAgent
from slg_agent.errors import ConfigError
from slg_agent.image_hash import dhash
from slg_agent.menu_tree import MenuTree
from tests.test_assistant_updates import options, tap
from tests.test_screen_memory import frame


class MenuTreeTests(unittest.TestCase):
    def test_verified_fixed_menu_click_is_remembered_and_reused(self):
        before, after = frame(), frame(True)
        device, model, stop = Mock(), Mock(), threading.Event()
        device.screenshot.side_effect = lambda: after if device.tap.called else before
        decision = tap([.2, .3, .4, .5])
        decision['menu_kind'] = 'menu'
        decision['action']['fixed_control'] = True
        settings = options(plugins=['mobile_use', 'menu_tree'], probe_after_miss=False)
        with tempfile.TemporaryDirectory() as folder, patch.object(stop, 'wait', return_value=False):
            model.complete.side_effect = [
                decision, dict(screen='设置', screen_context='target_game', observation='设置页可见', done=True),
            ]
            first = AutonomousAgent(device, folder, '打开设置', settings.copy(), stop, model=model).run()
            self.assertEqual(first['status'], 'completed')
            device.tap.assert_called_once_with(30, 80)
            with AgentMemory(folder) as memory:
                tree = MenuTree(memory)
                result = tree.search(before, '返回设置页面')
                self.assertEqual(result['current']['name'], '主城')
                self.assertEqual(result['depth'], 0)
                branch, = result['branches']
                self.assertEqual(branch['verified_click_px'], [30, 80])
                self.assertEqual(result['targets'][0]['steps'], 1)
                self.assertEqual(tree.search(after, '主城')['depth'], 1)
                self.assertIsNone(tree.search(after, '主城')['targets'][0]['route'])
                target = branch['node_id']
                with self.assertRaises(ConfigError):
                    tree.replay_box(after, target)
            device.reset_mock()
            def replay(system, prompt, current, **kwargs):
                data = json.loads(prompt)
                if device.tap.called:
                    return dict(screen='设置', screen_context='target_game', observation='设置页可见', done=True)
                self.assertEqual(data['menu_tree']['current']['name'], '主城')
                self.assertEqual(kwargs['user_screenshot'], after.png)
                return dict(screen='主城', screen_context='target_game', action=dict(
                    type='tap', risk='navigation', confidence=.99, label='打开设置', menu_target_id=target))
            model.complete.side_effect = replay
            second = AutonomousAgent(device, folder, '查看设置', settings.copy(), stop, model=model,
                                     user_screenshot=after.png).run()
            self.assertEqual(second['status'], 'completed')
            device.tap.assert_called_once_with(30, 80)
            with AgentMemory(folder) as memory:
                self.assertEqual(memory.user_screenshot('run', second['id']), after.png)
                self.assertTrue(any(m.get('has_screenshot') for m in memory.conversation()
                                    if m.get('run_id') == second['id']))

    def test_lookup_updates_current_node_and_keeps_general_paths_without_coordinates(self):
        first, second = frame(), frame(True)
        with tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
            tree = MenuTree(memory)
            source = tree.observe('页面', first.width, first.height, dhash(first.png))
            result = tree.tool(dict(operation='add', name='设置弹框', screen_context='target_game',
                                    observation='标题显示设置'), second, '设置')
            target = result['node_id']
            tree.connect(source, target, tap()['action'], 1)
            result = tree.tool(dict(operation='update', node_id=target, name='游戏设置',
                                    screen_context='target_game', observation='设置标题'), second, '游戏设置')
            self.assertEqual(result['current']['name'], '游戏设置')
            branch, = tree.search(first, '游戏设置')['branches']
            self.assertNotIn('verified_click_px', branch)
            self.assertNotIn('box', branch['action'])
