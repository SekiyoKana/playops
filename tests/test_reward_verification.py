import io
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from slg_agent.agent_memory import AgentMemory
from slg_agent.autonomous import AutonomousAgent
from slg_agent.device import Frame
from slg_agent.image_hash import dhash, distance
from slg_agent.reward_verification import REWARD_VERIFIED, is_reward_claim, reward_verdict
from tests.test_assistant_updates import finished, options, tap


def reward_frame(state):
    image = Image.new('RGB', (256, 512), '#1f3257')
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 78, 245, 90), fill='#627b9b')
    for y in (128, 208, 288):
        draw.rectangle((12, y, 244, y + 58), fill='#bad8f3')
        draw.rectangle((187, y + 20, 236, y + 37), fill='#22754e')
    if state == 'claimed':
        draw.line((208, 313, 213, 319, 225, 307), fill='white', width=3)
    elif state == 'animation':
        draw.ellipse((204, 26, 222, 44), fill='yellow')
    png = io.BytesIO()
    image.save(png, 'PNG')
    return Frame(png.getvalue(), *image.size)


class RewardVerificationTests(unittest.TestCase):
    def run_reward(self, folder, frames, verdict, *, recovering=True):
        device = Mock()
        device.screenshot.side_effect = iter(frames)
        decision = tap([.72, .60, .93, .64])
        decision['action'].update(risk='reward', label='领取累计登录4天奖励')
        model = Mock()
        model.complete.side_effect = [decision, verdict, finished()]
        stop = threading.Event()
        emitted = []
        with patch.object(stop, 'wait', return_value=False):
            agent = AutonomousAgent(device, folder, '领取活动奖励', options(
                allowed_risks=['reward']), stop, model=model, emit=emitted.append)
            if recovering:
                agent.watchdog_correction = {'trigger': '前序操作无变化'}
                agent.watchdog.history = [(('0000000000000000', 256, 512), 'no_visible_change')] * 3
            result = agent.run()
        device.tap.assert_called_once()
        return result, agent, model, emitted

    def test_delayed_local_confirmation_clears_watchdog_and_keeps_actual_proof(self):
        before, after = reward_frame('ready'), reward_frame('claimed')
        self.assertLessEqual(distance(dhash(before.png), dhash(after.png)), 3)
        proof = dict(status='claimed', frame=2, target='累计登录4天', before='绿色领取按钮',
                     after='该条目移到第三行并显示对勾', evidence='claimed_marker')
        with tempfile.TemporaryDirectory() as folder:
            result, agent, model, events = self.run_reward(folder, [before] * 3 + [after] * 3, proof)
            with AgentMemory(folder) as memory:
                step = memory.recent()[0]
                self.assertEqual(step['outcome'], REWARD_VERIFIED)
                self.assertIn('累计登录4天', step['note'])
                self.assertTrue(memory.evidence(step['id'], 'after').is_file())
                self.assertFalse(memory.unresolved())
        self.assertEqual(result['status'], 'completed')
        self.assertIsNone(agent.watchdog_correction)
        self.assertEqual(len(agent.watchdog.history), 0)
        self.assertTrue(any(event.get('watchdog_active') is False for event in events))
        self.assertEqual(model.complete.call_count, 3)

    def test_animation_without_confirmation_stops_after_one_click(self):
        before, after = reward_frame('ready'), reward_frame('animation')
        with tempfile.TemporaryDirectory() as folder:
            result, agent, model, _ = self.run_reward(folder, [before] * 2 + [after] * 3, {'status': 'unknown'})
            with AgentMemory(folder) as memory:
                step, = memory.unresolved()
                self.assertEqual(step['outcome'], 'uncertain')
                self.assertTrue(memory.evidence(step['id'], 'after').is_file())
        self.assertEqual(result['status'], 'attention')
        self.assertEqual(len(agent.watchdog.history), 3)
        self.assertEqual(model.complete.call_count, 2)

    def test_no_change_still_checks_whether_reward_is_claimable(self):
        before = reward_frame('ready')
        with tempfile.TemporaryDirectory() as folder:
            result, _, model, _ = self.run_reward(folder, [before] * 5, {'status': 'unknown'})
        self.assertEqual(result['status'], 'attention')
        self.assertEqual(model.complete.call_count, 2)

    def test_visible_unclaimed_reward_continues_after_one_click(self):
        before = reward_frame('ready')
        verdict = dict(status='not_applied', frame=1, target='累计登录4天', before='领取按钮',
                       after='领取按钮', evidence='still_claimable')
        with tempfile.TemporaryDirectory() as folder:
            result, _, model, _ = self.run_reward(folder, [before] * 6, verdict, recovering=False)
            with AgentMemory(folder) as memory:
                click, observation = memory.recent()
                self.assertEqual(observation['outcome'], 'observation')
                self.assertEqual(click['outcome'], 'not_applied')
                self.assertIn('仍可领取', click['note'])
                self.assertFalse(memory.unresolved())
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(model.complete.call_count, 3)

    def test_rejects_unrelated_evidence_and_excludes_dismissal(self):
        self.assertIsNone(reward_verdict(dict(status='claimed', frame=1, target='4天',
            before='可领取', after='动画', evidence='screen_changed'), 1))
        self.assertIsNone(reward_verdict(dict(status='not_applied', frame=1, target='4天',
            before='可领取', after='可领取', evidence='still_claimable'), 2))
        self.assertFalse(is_reward_claim(dict(type='tap', risk='reward', label='关闭获得奖励浮层')))
        self.assertTrue(is_reward_claim(dict(type='tap', risk='reward', label='点击确定领取并关闭弹窗')))
