"""Persistent page locations and observed navigation for an assistant profile."""
import io
import json
from collections import defaultdict, deque

from PIL import Image

from .errors import ConfigError
from .image_hash import dhash, distance


MENU_TREE_SCHEMA = """
CREATE TABLE IF NOT EXISTS menu_nodes (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, note TEXT NOT NULL DEFAULT '',
  is_root INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS menu_views (
  node_id INTEGER NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL, fingerprint TEXT NOT NULL,
  PRIMARY KEY(node_id,width,height,fingerprint));
CREATE TABLE IF NOT EXISTS menu_edges (
  source INTEGER NOT NULL, target INTEGER NOT NULL, action TEXT NOT NULL, step_id INTEGER NOT NULL,
  PRIMARY KEY(source,target));
CREATE TABLE IF NOT EXISTS menu_clicks (
  source INTEGER NOT NULL, target INTEGER NOT NULL, width INTEGER NOT NULL, height INTEGER NOT NULL,
  fingerprint TEXT NOT NULL, control_hash TEXT NOT NULL, x INTEGER NOT NULL, y INTEGER NOT NULL,
  PRIMARY KEY(source,target));
"""


class MenuTree:
    def __init__(self, memory):
        self.memory, self.db = memory, memory.db

    def seed(self):
        if self.db.execute('SELECT 1 FROM menu_nodes LIMIT 1').fetchone():
            return
        records = self.memory.navigation_memories(100)
        for row in reversed(records):
            after = (self.memory.directory / row['after_path']).resolve()
            if not after.is_relative_to(self.memory.directory.resolve()) or not after.is_file():
                continue
            try:
                fingerprint = dhash(after.read_bytes())
            except (OSError, ConfigError):
                continue
            width, height = row['width'], row['height']
            source = self.observe(row['source_screen'], width, height, row['source_hash'])
            target = self.observe(row['target_screen'], width, height, fingerprint)
            self.connect(source, target, row['action'], row['step_id'])

    def observe(self, name, width, height, fingerprint):
        self.db.execute('INSERT OR IGNORE INTO menu_nodes(name) VALUES(?)', (name,))
        node = self.db.execute('SELECT id FROM menu_nodes WHERE name=?', (name,)).fetchone()['id']
        if not self.db.execute('SELECT 1 FROM menu_views WHERE node_id=? AND fingerprint=? AND width=? AND height=?',
                               (node, fingerprint, width, height)).fetchone():
            self.db.execute('INSERT INTO menu_views VALUES(?,?,?,?)', (node, width, height, fingerprint))
            self.db.execute('''DELETE FROM menu_views WHERE node_id=? AND rowid NOT IN
                (SELECT rowid FROM menu_views WHERE node_id=? ORDER BY rowid DESC LIMIT 16)''', (node, node))
        return node

    def connect(self, source, target, action, step, *, fixed_click=None):
        if source != target:
            fields = ('type', 'label')
            entry = {key: action[key] for key in fields if key in action}
            self.db.execute('''INSERT INTO menu_edges VALUES(?,?,?,?) ON CONFLICT(source,target)
                DO UPDATE SET action=excluded.action,step_id=excluded.step_id
                WHERE ? OR NOT EXISTS(SELECT 1 FROM menu_clicks WHERE source=? AND target=?)''',
                (source, target, json.dumps(entry, ensure_ascii=False), step, fixed_click is not None, source, target))
            if fixed_click is not None:
                self.db.execute('INSERT OR REPLACE INTO menu_clicks VALUES(?,?,?,?,?,?,?,?)',
                                (source, target, *fixed_click))

    @staticmethod
    def control_hash(frame, x, y):
        radius = max(8, round(min(frame.width, frame.height) * .045))
        with Image.open(io.BytesIO(frame.png)) as image:
            patch = image.crop((max(0, x-radius), max(0, y-radius),
                                min(frame.width, x+radius+1), min(frame.height, y+radius+1)))
            output = io.BytesIO()
            patch.save(output, 'PNG')
        return dhash(output.getvalue())

    def fixed_clicks(self, frame, source):
        if source is None:
            return {}
        fingerprint = dhash(frame.png)
        rows = self.db.execute('SELECT * FROM menu_clicks WHERE source=? AND width=? AND height=?',
                               (source, frame.width, frame.height))
        return {row['target']: [row['x'], row['y']] for row in rows
                if distance(fingerprint, row['fingerprint']) <= 3
                and distance(self.control_hash(frame, row['x'], row['y']), row['control_hash']) <= 6}

    def replay_box(self, frame, target):
        candidates, _ = self.locate(frame)
        source = candidates[0] if len(candidates) == 1 else None
        point = self.fixed_clicks(frame, source).get(target)
        if point is None:
            raise ConfigError('当前截图与已验证的固定菜单落点不匹配，请按当前截图重新定位')
        x, y = point
        width, height = max(1, frame.width - 1), max(1, frame.height - 1)
        return [max(0, x-.25)/width, max(0, y-.25)/height,
                min(width, x+.25)/width, min(height, y+.25)/height]

    def locate(self, frame):
        fingerprint = dhash(frame.png)
        scores = {}
        for row in self.db.execute('SELECT node_id,fingerprint FROM menu_views WHERE width=? AND height=?',
                                   (frame.width, frame.height)):
            node = row['node_id']
            score = distance(fingerprint, row['fingerprint'])
            scores[node] = min(score, scores.get(node, score))
        candidates = sorted((score, node) for node, score in scores.items() if score <= 6)
        if not candidates:
            return [], None
        best = candidates[0][0]
        return [node for score, node in candidates[:4] if score <= best + 2], best

    def search(self, frame, query='', *, target_id=None):
        nodes = {row['id']: dict(row) for row in self.db.execute('SELECT * FROM menu_nodes ORDER BY id')}
        if not nodes:
            return dict(status='empty')
        root = next((node['id'] for node in nodes.values() if node['is_root']), next(iter(nodes)))
        candidates, score = self.locate(frame)
        current = candidates[0] if len(candidates) == 1 else None
        edges = defaultdict(list)
        for row in self.db.execute('SELECT * FROM menu_edges ORDER BY step_id DESC'):
            edges[row['source']].append((row['target'], json.loads(row['action'])))

        def routes(start):
            if start is None:
                return {}
            known, queue = {start: (0, None, None)}, deque([start])
            while queue:
                source = queue.popleft()
                for target, action in edges[source]:
                    if target not in known:
                        known[target] = (known[source][0] + 1, source, action)
                        queue.append(target)
            return known

        def normal(value):
            return ''.join(value.split()).casefold()

        def route_to(target):
            route = []
            while paths[target][1] is not None:
                _, source, action = paths[target]
                route.append(dict(page=nodes[target]['name'], action=action))
                target = source
            return route[::-1]

        term = normal(query)
        matches = [node for node in nodes.values() if node['id'] == target_id or (
            target_id is None and term and (term in normal(node['name']) or normal(node['name']) in term))]
        matches.sort(key=lambda node: (normal(node['name']) != term, -len(node['name'])))
        depth = routes(root)
        paths = routes(current)
        result = dict(status='matched' if current else 'ambiguous' if candidates else 'unmatched',
                      root=nodes[root]['name'], candidates=[nodes[node] for node in candidates],
                      current=nodes.get(current), distance=score, depth=depth[current][0] if current in depth else None)
        if current is not None:
            clicks = self.fixed_clicks(frame, current)
            result['branches'] = [dict(node_id=node, page=nodes[node]['name'], action=action,
                                       **({'verified_click_px': clicks[node]} if node in clicks else {}))
                                  for node, action in edges[current][:8]]
        result['targets'] = [dict(node_id=node['id'], page=node['name'],
                                  steps=paths[node['id']][0] if node['id'] in paths else None,
                                  route=route_to(node['id']) if node['id'] in paths else None) for node in matches[:4]]
        return result

    def tool(self, raw, frame, goal):
        op = raw.get('operation')
        if op == 'search':
            query = raw.get('query', goal)
            target = raw.get('node_id')
            if not isinstance(query, str) or (target is not None and type(target) is not int):
                raise ConfigError('菜单树查询需要页面名称或节点 ID')
            return self.search(frame, query[:200], target_id=target)
        name = raw.get('name', '')
        note = raw.get('note', '')
        if (op not in ('add', 'update') or raw.get('screen_context') != 'target_game'
                or not isinstance(name, str) or not name.strip() or not isinstance(note, str)):
            raise ConfigError('新增或修改节点需提供当前游戏页面、节点名称和可见依据')
        if not isinstance(raw.get('observation'), str) or not raw['observation'].strip():
            raise ConfigError('请提供当前画面的可见依据')
        name = name.strip()[:120]
        if op == 'update':
            node = raw.get('node_id')
            candidates, _ = self.locate(frame)
            if type(node) is not int or candidates != [node]:
                raise ConfigError('请在截图能够定位到待修改节点时更新')
            duplicate = self.db.execute('SELECT id FROM menu_nodes WHERE name=? AND id!=?', (name, node)).fetchone()
            if duplicate:
                raise ConfigError('已有同名菜单节点')
            self.db.execute('UPDATE menu_nodes SET name=?,note=? WHERE id=?', (name, note[:500], node))
        else:
            node = self.observe(name, frame.width, frame.height, dhash(frame.png))
            if note:
                self.db.execute('UPDATE menu_nodes SET note=? WHERE id=?', (note[:500], node))
        if raw.get('root') is True:
            self.db.execute('UPDATE menu_nodes SET is_root=(id=?)', (node,))
        return dict(node_id=node, **self.search(frame, goal))
