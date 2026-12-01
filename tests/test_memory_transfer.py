import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from slg_agent.agent_memory import AgentMemory, agent_identity
from slg_agent.web import create_app


class MemoryTransferTests(unittest.TestCase):
    def test_transfer_merges_game_memory_without_copying_private_history(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(__file__).resolve().parents[1]
            src = create_app(root, Path(folder) / 'source')
            dst = create_app(root, Path(folder) / 'destination')
            self.addCleanup(src.state.platform.close)
            self.addCleanup(dst.state.platform.close)
            platform, account, package = 'android', 'main', 'com.game.fixture'
            aid = agent_identity(platform, account, package)
            fact = dict(subject='Store', relation='sells', value='Gold', scope='Main page')
            with AgentMemory(src.state.platform.agents_directory / aid) as memory:
                memory.set_profile(dict(platform=platform, account=account, package=package,
                                        game_name='Fixture', session_id='private-device-id'))
                run = memory.start_run('private conversation', {})
                step = memory.record_step(run, 'Home', 'private observation', dict(type='tap'),
                                          'confirmed', 'private-before.png', 'private-after.png', [])
                memory.propose('Store', 'The store sells gold', step, fact=fact)
                memory.record_navigation(step, 'Home', 'Store', '0000111122223333', 360, 640,
                                         dict(type='tap', label='Store'), .5, .8, 'before.png', 'after.png')
            source = TestClient(src)
            response = source.get(f'/api/agents/{aid}/memory-export')
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotIn('private', response.text)
            self.assertNotIn('.png', response.text)
            destination = TestClient(dst)
            token = destination.get('/api/bootstrap').json()['token']
            path = '/api/agents/memory-import'
            headers = {'X-Playops-Token': token}

            def upload(content=response.content):
                result = destination.post(path, content=content, headers=headers)
                self.assertEqual(result.status_code, 200, result.text)
                return result.json()

            self.assertEqual(destination.post(path, content=response.content).status_code, 403)
            invalid = response.json()
            invalid['navigation'][0]['point_x'] = 2
            self.assertEqual(destination.post(path, content=json.dumps(invalid), headers=headers).status_code, 400)
            self.assertEqual(destination.get('/api/agents').json()['agents'], [])
            result = upload()
            self.assertEqual((result['agent'], result['experiences'], result['navigation']), (aid, 1, 1))
            self.assertEqual(upload()['skipped'], 2)
            detail = destination.get(f'/api/agents/{aid}?query=gold').json()
            self.assertEqual(detail['knowledge'][0]['title'], 'Store')
            self.assertEqual(detail['navigation_memories'][0]['action']['label'], 'Store')
            self.assertEqual(detail['steps'], [])
            self.assertEqual(detail['profile']['package'], package)
            self.assertEqual(destination.get(f'/api/agents/{aid}/memory-export').json(), response.json())
            cid = detail['candidates'][0]['id']
            destination.delete(f'/api/agents/{aid}/knowledge/{cid}', headers=headers)
            self.assertEqual(upload()['experiences'], 0)
            source.close()
            destination.close()
