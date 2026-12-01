import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from slg_agent.adapter_generation import (
    Transition,
    adapter_id_for_package,
    generate,
    remove_task_from_bundle,
    verified_bundle,
    verify,
)
from slg_agent.agent_memory import AgentMemory
from slg_agent.config import load_adapter
from slg_agent.device import Frame
from slg_agent.errors import ConfigError
from slg_agent.runner import Runner
from slg_agent.store import Store
from slg_agent.vision import Vision


def bundle(runtime, key='test_game', package='org.playops.game', task_id='daily_rewards', revision=1):
    folder = runtime / 'adapters' / key / f'v{revision}'
    folder.mkdir(parents=True)
    (folder / 'detector.onnx').write_bytes(b'fixture')
    selectors = {name: dict(kind='yolo', label=name, unique=True) for name in ('start', 'done', 'tap')}
    steps = [dict(id='open', action='tap', when='start', target='tap', expect='done',
                  risk='navigation', timeout=.05)]
    content = dict(schema=1, revision=revision, game=dict(id=key, package=package),
                   detector='detector.onnx', labels=list(selectors), selectors=selectors,
                   tasks=[dict(id=task_id, final='done', steps=steps)])
    path = folder / 'manifest.json'
    path.write_text(json.dumps(content))
    (folder / 'verification.json').write_text(json.dumps(dict(status='passed',
        replay=[dict(status='complete', actions=1, expected_actions=1)],
        digests={name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
                 for name in ('manifest.json', 'detector.onnx')})))
    return load_adapter(path)


def multi_task_bundle(runtime, package='org.playops.game', tasks=None, revision=1, key=None):
    """Build a verified schema=2 per-game multi-task YOLO bundle."""
    key = key or adapter_id_for_package(package)
    tasks = tasks or [
        dict(id='daily_rewards', description='领取每日奖励', depends_on=[]),
        dict(id='alliance_help', description='联盟帮助', depends_on=['daily_rewards']),
    ]
    folder = runtime / 'adapters' / key / f'v{revision}'
    (folder / 'detectors').mkdir(parents=True)
    selectors = {}
    task_defs = []
    digests = {}
    task_reports = {}
    for item in tasks:
        tid = item['id']
        detector_rel = f'detectors/{tid}.onnx'
        detector_path = folder / detector_rel
        detector_path.write_bytes(f'fixture-{tid}-v{revision}'.encode())
        digests[detector_rel] = hashlib.sha256(detector_path.read_bytes()).hexdigest()
        labels = ['start', 'done', 'tap']
        for name in labels:
            selectors[f'{tid}.{name}'] = dict(kind='yolo', label=name, detector=detector_rel, unique=True)
        task_defs.append(dict(
            id=tid,
            description=item.get('description', tid),
            schedule=item.get('schedule', 'daily'),
            detector=detector_rel,
            labels=labels,
            depends_on=item.get('depends_on', []),
            final=f'{tid}.done',
            steps=[dict(id='open', action='tap', when=f'{tid}.start', target=f'{tid}.tap',
                        expect=f'{tid}.done', risk='navigation', timeout=.05)],
        ))
        task_reports[tid] = dict(status='passed', replay=[dict(status='complete', actions=1, expected_actions=1)])
    content = dict(
        schema=2,
        revision=revision,
        game=dict(id=key, package=package, platform='android', timezone='Asia/Shanghai', reset_hour=0),
        selectors=selectors,
        tasks=task_defs,
    )
    path = folder / 'manifest.json'
    path.write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding='utf-8')
    digests['manifest.json'] = hashlib.sha256(path.read_bytes()).hexdigest()
    (folder / 'verification.json').write_text(json.dumps(dict(
        status='passed',
        task_id=tasks[-1]['id'],
        replay=[dict(status='complete', actions=1, expected_actions=1)],
        tasks=task_reports,
        digests=digests,
    ), ensure_ascii=False, indent=2), encoding='utf-8')
    return load_adapter(path)


def _color_onnx(path: Path, start_rgb, done_rgb):
    import numpy as np
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    # Channels: [R, G, B]. Row 0 = start (anchor 0), Row 1 = done (anchor 0), Row 2 = tap (anchor 1 = center).
    # 2 anchor boxes -> shape (1, 7, 2)
    proj = np.array([
        start_rgb, [0, 0, 0],
        done_rgb, [0, 0, 0],
        [0, 0, 0], start_rgb,
    ], dtype=np.float32)
    model = helper.make_model(helper.make_graph([
        helper.make_node('ReduceMean', ['image'], ['channels'], axes=[0, 2, 3], keepdims=0),
        helper.make_node('MatMul', ['projection', 'channels'], ['scores']),
        helper.make_node('Reshape', ['scores', 'shape'], ['score_rows']),
        helper.make_node('Concat', ['coordinates', 'score_rows'], ['result'], axis=1),
    ], 'screen_fixture', [helper.make_tensor_value_info('image', TensorProto.FLOAT, [1, 3, 640, 640])],
        [helper.make_tensor_value_info('result', TensorProto.FLOAT, [1, 7, 2])],
        [numpy_helper.from_array(proj, 'projection'),
         numpy_helper.from_array(np.array([1, 3, 2], np.int64), 'shape'),
         numpy_helper.from_array(np.array([[[100, 320], [100, 320], [40, 55], [40, 55]]], np.float32), 'coordinates')]),
        ir_version=8, opset_imports=[helper.make_opsetid('', 12)])
    onnx.save(model, path)


def _color_frame(color):
    image = Image.new('RGB', (100, 100))
    ImageDraw.Draw(image).rectangle((0, 0, 99, 99), fill=color)
    output = io.BytesIO()
    image.save(output, 'PNG')
    return Frame(output.getvalue(), 100, 100)


class YoloAdapterTests(unittest.TestCase):
    def test_manifest_rejects_cycles_and_tampered_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter = bundle(Path(directory))
            self.assertEqual(verified_bundle(adapter.path.parent)[0], adapter)
            raw = json.loads(adapter.path.read_text())
            raw['tasks'][0]['steps'][0]['expect'] = 'start'
            adapter.path.write_text(json.dumps(raw))
            with self.assertRaisesRegex(ConfigError, '无法到达'):
                load_adapter(adapter.path)
            with self.assertRaisesRegex(ConfigError, '不一致'):
                verified_bundle(adapter.path.parent)

    def test_schema2_multi_task_validation_tampering_and_task_removal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = multi_task_bundle(root)
            self.assertEqual(adapter.schema, 2)
            self.assertTrue(adapter.is_yolo)
            self.assertEqual([t.id for t in adapter.tasks], ['daily_rewards', 'alliance_help'])
            self.assertEqual(verified_bundle(adapter.path.parent)[0], adapter)

            # Cross-detector selector mismatch is rejected by config loader.
            bad = json.loads(adapter.path.read_text(encoding='utf-8'))
            bad['tasks'][1]['final'] = 'daily_rewards.done'
            bad_path = adapter.path.parent / 'bad.json'
            bad_path.write_text(json.dumps(bad), encoding='utf-8')
            with self.assertRaisesRegex(ConfigError, '不匹配'):
                load_adapter(bad_path)

            # Dependency blocks deletion of daily_rewards while alliance_help depends on it.
            with self.assertRaisesRegex(ConfigError, '依赖'):
                remove_task_from_bundle(adapter.path.parent, 'daily_rewards', root / 'out1', revision=2)

            # Deleting alliance_help succeeds and keeps daily_rewards verified.
            out_v2 = root / 'adapters' / adapter.id / 'v2'
            updated, _ = remove_task_from_bundle(adapter.path.parent, 'alliance_help', out_v2, revision=2)
            self.assertEqual([t.id for t in updated.tasks], ['daily_rewards'])
            self.assertEqual(updated.revision, 2)
            self.assertEqual(verified_bundle(out_v2)[0], updated)
            self.assertFalse((out_v2 / 'detectors' / 'alliance_help.onnx').exists())

            # Deleting the last remaining task is rejected.
            with self.assertRaisesRegex(ConfigError, '最后一项'):
                remove_task_from_bundle(out_v2, 'daily_rewards', root / 'out3', revision=3)

            # Tampering with any per-task detector breaks verification.
            (out_v2 / 'detectors' / 'daily_rewards.onnx').write_bytes(b'tampered')
            with self.assertRaisesRegex(ConfigError, '不一致'):
                verified_bundle(out_v2)

    def test_schema2_generate_merges_second_task_into_single_game_adapter(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            existing = multi_task_bundle(
                root,
                tasks=[dict(id='daily_rewards', description='领取每日奖励', depends_on=[])],
                revision=1,
            )
            memory = AgentMemory(root / 'agent')
            self.addCleanup(memory.close)
            attempts = [
                ('run-1', [Transition(_color_frame('red'), _color_frame('blue'), (.5, .5), '点击联盟')], _color_frame('blue')),
                ('run-2', [Transition(_color_frame('red'), _color_frame('blue'), (.5, .5), '点击联盟')], _color_frame('blue')),
                ('run-3', [Transition(_color_frame('green'), _color_frame('yellow'), (.5, .5), '点击联盟')], _color_frame('yellow')),
            ]

            def fake_train(_dataset_path, out_path, _emit, stop=None):
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(b'trained-alliance-onnx')

            merged_folder = root / 'adapters' / existing.id / 'v2'
            with patch('slg_agent.adapter_generation.require_training'), \
                    patch('slg_agent.adapter_generation.trace', side_effect=attempts), \
                    patch('slg_agent.adapter_generation.dataset', return_value=(root / 'dataset.yaml', ['state_0', 'state_1', 'target_0'])), \
                    patch('slg_agent.adapter_generation.train', side_effect=fake_train), \
                    patch('slg_agent.adapter_generation.verify', return_value=[dict(status='complete', actions=1, expected_actions=1)]):
                adapter_id, report = generate(
                    memory, ['t1', 't2', 't3'], '联盟帮助', 'org.playops.game', 'Asia/Shanghai', 0,
                    merged_folder, model=None, emit=lambda _: None, revision=2,
                    existing_folder=existing.path.parent, task_id='alliance_help',
                )
            self.assertEqual(adapter_id, adapter_id_for_package('org.playops.game'))
            loaded, verified = verified_bundle(merged_folder)
            self.assertEqual(loaded.schema, 2)
            self.assertEqual(loaded.revision, 2)
            self.assertEqual([t.id for t in loaded.tasks], ['daily_rewards', 'alliance_help'])
            self.assertEqual(report['task_id'], 'alliance_help')
            self.assertIn('daily_rewards', verified['tasks'])
            self.assertIn('alliance_help', verified['tasks'])

    def test_onnx_replay_exercises_runtime_and_zero_click_completion(self):
        try:
            import cv2
            import numpy as np
            import onnx
            import onnxruntime
        except ImportError:
            self.skipTest('ONNX test dependencies unavailable')

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = bundle(root)
            _color_onnx(adapter.detector, [1, 0, 0], [0, 1, 0])
            before, after = _color_frame('red'), _color_frame('lime')
            result = verify(adapter, ('run', [Transition(before, after, (.5, .5), '点击')], after), root)
            self.assertEqual([entry['actions'] for entry in result], [1, 0])

    def test_schema2_multi_task_runner_switches_per_task_onnx_detectors(self):
        try:
            import cv2
            import numpy as np
            import onnx
            import onnxruntime
        except ImportError:
            self.skipTest('ONNX test dependencies unavailable')

        class MultiTaskDevice:
            identity = 'multi-yolo-device'

            def foreground_package(self):
                return 'org.playops.game'

            def __init__(self):
                self.stage = 0
                self.frames = [
                    _color_frame('red'),    # task 1 start (R=1)
                    _color_frame('lime'),   # task 1 done  (G=1) -> also task 2 start (G=1)!
                    _color_frame('blue'),   # task 2 done  (B=1)
                ]
                self.taps = []

            def screenshot(self):
                return self.frames[min(self.stage, len(self.frames) - 1)]

            def tap(self, x, y):
                self.taps.append((x, y))
                self.stage += 1

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = multi_task_bundle(root)
            # Task 1 detector: red -> lime; Task 2 detector: lime -> blue
            _color_onnx(adapter.tasks[0].detector, [1, 0, 0], [0, 1, 0])
            _color_onnx(adapter.tasks[1].detector, [0, 1, 0], [0, 0, 1])
            device = MultiTaskDevice()
            store = Store(root / 'state.sqlite3')
            self.addCleanup(store.close)
            runner = Runner(adapter, device, Vision(adapter), store, 'tester', root / 'shots')
            results = runner.run(['alliance_help'])  # depends_on daily_rewards -> runs both in order
            self.assertEqual([(r['task'], r['status']) for r in results],
                             [('daily_rewards', 'complete'), ('alliance_help', 'complete')])
            self.assertEqual(len(device.taps), 2)
