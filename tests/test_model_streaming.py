import http.client
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from slg_agent.agent_memory import AgentMemory
from slg_agent.errors import TaskCancelled, VisionError
from slg_agent.model import ModelClient, STREAM_PREVIEW_CHARS
from slg_agent.model_retry import RetryingModelClient
from slg_agent.platform import Platform
from tests.test_screen_memory import frame


def event(delta=None, finish=None, **extra):
    body = dict(choices=[dict(index=0, delta=delta or {}, finish_reason=finish)], **extra)
    return b'data: ' + json.dumps(body, ensure_ascii=False).encode() + b'\r\n\r\n'


class Stream(io.BytesIO):
    headers = {'Content-Type': 'text/event-stream; charset=utf-8'}

    def read(self, *args):
        raise AssertionError('SSE must be consumed incrementally')


class StreamingTransportTests(unittest.TestCase):
    def setUp(self):
        self.client = ModelClient('http://example.invalid/v1', 'local', 'secret', timeout=180)
        self.events = []

    def complete(self, data, **kwargs):
        with patch('slg_agent.model.urllib.request.urlopen', return_value=Stream(data)) as request:
            result = self.client.complete('system', 'prompt', on_stream=self.events.append, **kwargs)
        self.assertTrue(json.loads(request.call_args.args[0].data)['stream'])
        self.assertEqual(request.call_args.kwargs['timeout'], 180)
        return result

    def test_reasoning_content_and_reasoning_alias_are_streamed_before_result(self):
        data = (b': heartbeat\r\n\r\n' + event({'role': 'assistant'}) +
                event({'reasoning_content': '检查界面。'}) + event({'reasoning': '确认入口。'}) +
                event({'content': '{"summary":'}) + event({'content': '"完成"}'}, 'stop') +
                b'data: {"choices":[],"usage":{"prompt_tokens":40000,"completion_tokens":200}}\n\n' +
                b'data: [DONE]\n\n')
        with patch('slg_agent.model.time.monotonic', side_effect=range(100, 200)):
            self.assertEqual(self.complete(data), {'summary': '完成'})
        self.assertTrue(any(e['status'] == 'thinking' and not e['content'] for e in self.events))
        self.assertTrue(any(e['content'] == '{"summary":' for e in self.events))
        self.assertEqual(self.events[-1]['reasoning'], '检查界面。确认入口。')
        self.assertEqual(self.events[-1]['status'], 'completed')
        self.assertEqual(self.client.last_usage['prompt_tokens'], 40000)
        self.assertEqual(len({e['id'] for e in self.events}), 1)

    def test_continuous_output_can_exceed_three_minutes(self):
        now = [0]

        class SlowStream(Stream):
            def readline(inner, *args):
                now[0] += 40  # Each read is active within the idle timeout.
                return super().readline(*args)

        data = event({'reasoning_content': '持续输出'}) * 4 + event({'content': '{"ok":true}'}, 'stop') + b'data: [DONE]\n\n'
        with patch('slg_agent.model.time.monotonic', side_effect=lambda: now[0]), \
             patch('slg_agent.model.urllib.request.urlopen', return_value=SlowStream(data)):
            self.assertEqual(self.client.complete('s', 'p', on_stream=self.events.append), {'ok': True})
        self.assertGreater(now[0], 180)
        self.assertEqual(self.events[-1]['status'], 'completed')

    def test_explicit_deadline_rejects_continuous_output(self):
        now = [0]

        class SlowStream(Stream):
            def readline(inner, *args):
                now[0] += 2
                return super().readline(*args)

        data = event({'reasoning_content': '检查截图'}) * 4 + event({'content': '{"ok":true}'}, 'stop')
        with patch('slg_agent.model.time.monotonic', side_effect=lambda: now[0]), \
                patch('slg_agent.model.urllib.request.urlopen', return_value=SlowStream(data)) as request:
            with self.assertRaisesRegex(VisionError, '超过运行时限'):
                self.client.complete('s', 'p', deadline=5, on_stream=self.events.append)
        self.assertEqual(request.call_args.kwargs['timeout'], 5)
        self.assertEqual(self.events[-1]['status'], 'failed')

    def test_http_chunk_boundaries_can_split_unicode_and_sse_lines(self):
        data = event({'reasoning_content': '思考'}) + event({'content': '{"结果":"成功"}'}, 'stop') + b'data: [DONE]\n\n'
        chunks = [data[i:i+7] for i in range(0, len(data), 7)]
        raw = (b'HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n' +
               b''.join(f'{len(chunk):x}\r\n'.encode() + chunk + b'\r\n' for chunk in chunks) + b'0\r\n\r\n')
        response = http.client.HTTPResponse(Mock(makefile=lambda *a: io.BufferedReader(io.BytesIO(raw))))
        response.begin()
        with patch('slg_agent.model.urllib.request.urlopen', return_value=response):
            self.assertEqual(self.client.complete('s', 'p', on_stream=self.events.append), {'结果': '成功'})
        self.assertEqual(self.events[-1]['reasoning'], '思考')

    def test_eof_after_explicit_stop_is_accepted_without_done_sentinel(self):
        self.assertEqual(self.complete(event({'content': '{"ok":true}'}, 'stop')), {'ok': True})

    def test_request_inspection_captures_exact_image_and_prompt_once(self):
        import base64

        screenshot = frame()
        reference = frame(True)
        prompt = '{"goal":"查看任务"}'
        with patch('slg_agent.model.urllib.request.urlopen',
                   return_value=Stream(event({'content': '{"ok":true}'}, 'stop'))) as request:
            self.client.complete('system', prompt, screenshot, user_screenshot=reference.png,
                                 on_stream=self.events.append)
        parts = json.loads(request.call_args.args[0].data)['messages'][1]['content']
        self.assertEqual(self.events[0]['input_prompt'], parts[0]['text'])
        self.assertEqual(self.events[0]['input_png'], base64.b64decode(parts[1]['image_url']['url'].split(',')[1]))
        self.assertEqual(reference.png, base64.b64decode(parts[2]['image_url']['url'].split(',')[1]))
        self.assertTrue(all('input_png' not in update for update in self.events[1:]))

    def test_interrupted_or_length_limited_output_never_returns_an_action(self):
        content = {'content': '{"action":{"type":"tap"}}'}
        for data in (event(content), event(content) + b'data: [DONE]\n\n',
                     event(content, 'length'), event(content, 'content_filter'),
                     event({'content': '{"action":'}, 'stop'),
                     b'data: {"error":{"message":"secret"}}\n\n',
                     b'data: []\n\n', b'data: {"choices":[null]}\n\n',
                     b'data: {"choices":[{"delta":"invalid"}]}\n\n'):
            with self.subTest(data=data), self.assertRaises(VisionError) as error:
                self.complete(data)
            self.assertNotIn('secret', str(error.exception))
            self.assertEqual(self.events[-1]['status'], 'failed')

    def test_idle_timeout_publishes_failure_and_discards_partial_json(self):
        response = Stream(event({'content': '{"action":'}))
        original = response.readline

        def readline(*args):
            line = original(*args)
            if not line:
                raise TimeoutError('secret')
            return line

        response.readline = readline
        with patch('slg_agent.model.urllib.request.urlopen', return_value=response), self.assertRaises(VisionError) as error:
            self.client.complete('s', 'p', on_stream=self.events.append)
        self.assertIn('连续 180 秒', str(error.exception))
        self.assertNotIn('secret', str(error.exception))
        self.assertEqual(self.events[-1]['status'], 'failed')

    def test_cancelled_stream_closes_response_and_does_not_retry(self):
        stop = threading.Event()
        response = Stream(event({'reasoning_content': '分析中'}) + event({'content': '{}'}, 'stop'))
        raw = RetryingModelClient(self.client, stop, lambda e: (self.events.append(e), stop.set()
                                  if e['model_stream']['status'] == 'thinking' else None))
        with patch('slg_agent.model.time.monotonic', side_effect=range(100, 200)), \
             patch('slg_agent.model.urllib.request.urlopen', return_value=response) as request, \
             self.assertRaises(TaskCancelled):
            raw.complete('s', 'p')
        self.assertEqual(request.call_count, 1)
        self.assertTrue(response.closed)
        self.assertEqual(self.events[-1]['model_stream']['status'], 'cancelled')

    def test_retry_creates_new_request_and_clears_partial_output(self):
        stop = threading.Event()
        client = RetryingModelClient(self.client, stop, self.events.append, max_retries=1, stream_role='loop_watchdog')
        responses = [Stream(event({'reasoning_content': '失败尝试'})),
                     Stream(event({'reasoning_content': '新尝试'}) + event({'content': '{"ok":true}'}, 'stop'))]
        with patch('slg_agent.model.urllib.request.urlopen', side_effect=responses), patch.object(stop, 'wait', return_value=False):
            self.assertEqual(client.complete('s', 'p'), {'ok': True})
        streams = [e['model_stream'] for e in self.events if 'model_stream' in e]
        starts = [e for e in streams if e['status'] == 'waiting']
        self.assertEqual(len(starts), 2)
        self.assertNotEqual(starts[0]['id'], starts[1]['id'])
        self.assertTrue(all(not e['content'] and not e['reasoning'] for e in starts))
        self.assertEqual(streams[-1]['reasoning'], '新尝试')
        self.assertTrue(all(e['role'] == 'loop_watchdog' for e in streams))

    def test_preview_is_bounded_but_full_content_is_validated(self):
        reasoning = '思' * (STREAM_PREVIEW_CHARS + 2)
        content = json.dumps({'summary': 'a' * (STREAM_PREVIEW_CHARS + 10)})
        result = self.complete(event({'reasoning_content': reasoning}) + event({'content': content}, 'stop'))
        self.assertEqual(len(result['summary']), STREAM_PREVIEW_CHARS + 10)
        self.assertEqual(len(self.events[-1]['reasoning']), STREAM_PREVIEW_CHARS)
        self.assertTrue(self.events[-1]['reasoning_truncated'])
        self.assertTrue(self.events[-1]['content_truncated'])

    def test_snapshot_emission_is_throttled(self):
        data = event({'reasoning_content': 'x'}) * 200 + event({'content': '{}'}, 'stop')
        with patch('slg_agent.model.time.monotonic', return_value=100):
            self.complete(data)
        self.assertEqual(len(self.events), 2)  # start and final flush, not 201 snapshots
        self.assertEqual(self.events[-1]['reasoning'], 'x' * 200)

    def test_non_streaming_endpoint_remains_compatible(self):
        response = io.BytesIO(json.dumps({'choices': [{'message': {'reasoning_content': '说明', 'content': '{"ok":true}'}}]}).encode())
        with patch('slg_agent.model.urllib.request.urlopen', return_value=response):
            self.assertEqual(self.client.complete('s', 'p', on_stream=self.events.append), {'ok': True})
        self.assertEqual(self.events[-1]['reasoning'], '说明')


class StreamingSessionTests(unittest.TestCase):
    def test_roles_are_isolated_and_streams_do_not_pollute_history_or_phase(self):
        with tempfile.TemporaryDirectory() as folder:
            platform = Platform(Path(__file__).resolve().parents[1], Path(folder))
            self.addCleanup(platform.close)
            with patch('slg_agent.platform.threading.Thread') as thread:
                session = platform.start_agent('demo', dict(goal='观察游戏', plugins=['mobile_use'], allowed_risks=['navigation']))
            seen = {}
            directory = platform.agent_directory(session.agent_state['id'])
            def history():
                with AgentMemory(directory, initialize=False) as memory:
                    return {table: [tuple(row) for row in memory.db.execute('SELECT * FROM '+table)]
                            for table in ('steps', 'runs', 'context_summaries')}
            original_history = history()

            def agent(*args, **kwargs):
                emit = kwargs['emit']
                emit(dict(phase='压缩上下文'))
                for role in ('main', 'progress_watchdog', 'subagent', 'loop_watchdog'):
                    for revision in range(30):
                        emit(dict(model_stream=dict(role=role, id=role, status='thinking', revision=revision,
                                                   reasoning='partial text', content='')))
                seen.update(session.agent_state)
                return Mock()

            with patch('slg_agent.platform.AutonomousAgent', side_effect=agent):
                thread.call_args.kwargs['target']()
            session.worker = None
            self.assertEqual(seen['phase'], '压缩上下文')
            self.assertEqual(len(seen['model_streams']), 4)
            self.assertEqual(len(seen['events']), 1)
            self.assertEqual(seen['model_streams']['main']['revision'], 29)
            self.assertEqual(history(), original_history)


if __name__ == '__main__':
    unittest.main()
