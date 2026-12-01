import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

from PIL import Image, ImageDraw

from slg_agent.agent_memory import AgentMemory
from slg_agent.autonomous import AutonomousAgent, model_frame
from slg_agent.autonomous import action_trace_frame
from slg_agent.device import Frame


def screenshot(changed=False, native_size=(300, 600)):
    image = Image.new('RGB', (150, 300), 'black')
    if changed:
        ImageDraw.Draw(image).rectangle((0, 0, 74, 299), fill='white')
    out = io.BytesIO()
    image.save(out, 'PNG')
    return Frame(out.getvalue(), *native_size)


def options():
    return dict(package='com.test.game', minutes=1, max_actions=4, max_model_calls=4,
                allowed_risks=['navigation'], plugins=['mobile_use'], frame_settle_attempts=0,
                probe_after_miss=False)


def tap(box):
    return dict(type='tap', label='目标按钮', risk='navigation', confidence=.95, box=box)


class ClickFeedbackTests(unittest.TestCase):
    def test_before_action_image_marks_tap_and_swipe_start_end(self):
        source=screenshot()
        tap=action_trace_frame(source,{'type':'tap','box':[.1,.2,.2,.3]})
        swipe=action_trace_frame(source,{'type':'swipe','path':[.1,.2,.8,.7]})
        with Image.open(io.BytesIO(source.png)) as original, Image.open(io.BytesIO(tap.png)) as marked:
            self.assertNotEqual(marked.getpixel((22,75)),original.getpixel((22,75)))
            self.assertEqual(original.getpixel((22,75)),(0,0,0))
        self.assertNotEqual(swipe.png,source.png)
    def test_next_model_image_marks_failed_tap_and_success_clears_feedback(self):
        before, after = screenshot(), screenshot(changed=True)
        device = Mock()
        device.screenshot.side_effect = lambda: after if device.tap.call_count >= 2 else before
        model = Mock()
        model.complete.side_effect = [
            dict(screen='主屏', action=tap([.1, .1, .2, .2])),
            dict(screen='主屏', action=tap([.6, .6, .8, .8])),
            dict(screen='目标界面', done=True, reason='完成'),
        ]
        with tempfile.TemporaryDirectory() as folder:
            agent = AutonomousAgent(device, folder, '点击目标按钮', options(), threading.Event(), model=model)
            result = agent.run()
            self.assertEqual(result['status'], 'completed')
            calls = model.complete.call_args_list
            self.assertEqual(len(calls), 3)
            self.assertNotIn('click_feedback', json.loads(calls[0].args[1]))
            feedback = json.loads(calls[1].args[1])['click_feedback']
            self.assertEqual(feedback['point'], list(device.tap.call_args_list[0].args))
            self.assertEqual(feedback['box'], [.1, .1, .2, .2])
            self.assertEqual(feedback['outcome'], 'no_visible_change')
            self.assertIn('修正 box', calls[1].args[0])
            marked = calls[1].args[2]
            self.assertNotEqual(marked.png, model_frame(before).png)
            with Image.open(io.BytesIO(marked.png)) as image:
                x, y = feedback['point']
                px = round(x / (before.width-1) * (image.width-1))
                py = round(y / (before.height-1) * (image.height-1))
                # Open-center crosshair keeps the target pixel readable while marking arms in red.
                self.assertEqual(image.getpixel((px + 6, py)), (255, 69, 58))
            self.assertNotIn('click_feedback', json.loads(calls[2].args[1]))
            self.assertNotEqual(calls[2].args[2].png, model_frame(after).png)
            with Image.open(io.BytesIO(calls[2].args[2].png)) as image:
                self.assertEqual(image.getpixel((104, 209)), (255, 69, 58))
            with AgentMemory(folder, initialize=False) as memory:
                row = next(row for row in memory.recent() if row['outcome'] == 'no_visible_change')
                with Image.open(Path(folder) / row['after_path']) as evidence:
                    self.assertEqual(evidence.getpixel((22, 45)), (0, 0, 0))
            self.assertEqual(model_frame(before).png, calls[0].args[2].png)

    def test_feedback_expires_when_screen_changes_or_rotates(self):
        for current in (screenshot(changed=True), screenshot(native_size=(600, 300))):
            with self.subTest(size=(current.width, current.height)), tempfile.TemporaryDirectory() as folder:
                model = Mock()
                agent = AutonomousAgent(Mock(), folder, 'test', options(), threading.Event(), model=model)
                agent._track_no_change(tap([.1, .1, .2, .2]), 'no_visible_change', screenshot())
                agent._decision(current, [], [], 4, 4)
                feedback = json.loads(model.complete.call_args.args[1])['click_feedback']
                self.assertFalse(feedback['same_screen'])
                self.assertEqual(model.complete.call_args.args[2].png, model_frame(current).png)
                self.assertIsNone(agent.failed_tap)

    def test_non_tap_and_unexecuted_actions_do_not_create_feedback(self):
        with tempfile.TemporaryDirectory() as folder:
            agent = AutonomousAgent(Mock(), folder, 'test', options(), threading.Event())
            agent._track_no_change(dict(type='swipe'), 'no_visible_change', screenshot())
            self.assertIsNone(agent.failed_tap)
            agent._track_no_change(tap([.1, .1, .2, .2]), 'observation', screenshot())
            self.assertIsNone(agent.failed_tap)
            agent._track_no_change(tap([.1, .1, .2, .2]), 'no_visible_change', screenshot())
            self.assertIsNotNone(agent.failed_tap)
            agent._track_no_change(dict(type='home'), 'no_visible_change', screenshot())
            self.assertIsNone(agent.failed_tap)
