"""Per-agent episodic memory and lexical knowledge retrieval, stored in SQLite WAL."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import uuid
from pathlib import Path

from .errors import ConfigError, TaskError, is_unknown_command
from .image_hash import dhash, distance
from .memory_common import MEMORY_CATEGORIES, PROGRESS_SCHEMA, normalized_label, search_tokens
from .questions import answer_summary, normalize_question, validate_answers
from .text_input import redact_question
from .identity_input import protect_answers
from .menu_tree import MENU_TREE_SCHEMA


def agent_identity(platform, account, package):
    return hashlib.sha256(json.dumps([platform, account, package], ensure_ascii=False).encode()).hexdigest()[:32]


class AgentMemory:
    def __init__(self, directory, initialize=True):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.directory / 'agent.sqlite3', timeout=3.0, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA busy_timeout=3000')
        if not initialize:
            return
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript(MENU_TREE_SCHEMA)
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS profile (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS runs (
          id TEXT PRIMARY KEY, goal TEXT NOT NULL, settings TEXT NOT NULL, status TEXT NOT NULL,
          started REAL NOT NULL, finished REAL, reason TEXT, error TEXT, parent_id TEXT);
        CREATE TABLE IF NOT EXISTS goals (
          id TEXT PRIMARY KEY, objective TEXT NOT NULL, status TEXT NOT NULL,
          progress TEXT NOT NULL DEFAULT '{}', updated REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS user_messages (
          seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, goal_id TEXT NOT NULL,
          run_id TEXT NOT NULL, content TEXT NOT NULL, created REAL NOT NULL,
          status TEXT NOT NULL DEFAULT 'pending', applied REAL);
        CREATE INDEX IF NOT EXISTS user_messages_goal ON user_messages(goal_id,status,seq);
        CREATE TABLE IF NOT EXISTS user_screenshots (
          kind TEXT NOT NULL, item_id TEXT NOT NULL, png BLOB NOT NULL,
          PRIMARY KEY(kind,item_id));
        CREATE TABLE IF NOT EXISTS subtasks (
          id TEXT PRIMARY KEY, parent_run_id TEXT NOT NULL, child_run_id TEXT,
          goal TEXT NOT NULL, request TEXT NOT NULL, status TEXT NOT NULL,
          result TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL, finished REAL);
        CREATE INDEX IF NOT EXISTS subtasks_parent ON subtasks(parent_run_id,created);
        CREATE TABLE IF NOT EXISTS steps (
          id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, ts REAL NOT NULL,
          screen TEXT NOT NULL, observation TEXT NOT NULL, action TEXT NOT NULL,
          outcome TEXT NOT NULL, before_path TEXT NOT NULL, after_path TEXT NOT NULL,
          retrieved_ids TEXT NOT NULL, note TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS candidates (
          id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
          source_step INTEGER NOT NULL REFERENCES steps(id), created REAL NOT NULL,
          status TEXT NOT NULL DEFAULT 'pending', version INTEGER NOT NULL DEFAULT 1,
          reviewer TEXT, reason TEXT, reviewed REAL, category TEXT NOT NULL DEFAULT 'operation_guide');
        CREATE TABLE IF NOT EXISTS documents (
          id TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL,
          source_candidate TEXT NOT NULL UNIQUE, approved REAL NOT NULL, reviewer TEXT NOT NULL,
          category TEXT NOT NULL DEFAULT 'operation_guide');
        CREATE TABLE IF NOT EXISTS knowledge_facts (
          fact_key TEXT PRIMARY KEY, candidate_id TEXT NOT NULL UNIQUE REFERENCES candidates(id),
          fact TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS knowledge_evidence (
          candidate_id TEXT NOT NULL REFERENCES candidates(id), step_id INTEGER NOT NULL REFERENCES steps(id),
          PRIMARY KEY(candidate_id,step_id));
        CREATE TABLE IF NOT EXISTS deleted_knowledge (fingerprint TEXT PRIMARY KEY);
        CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(id UNINDEXED, tokens);
        CREATE TABLE IF NOT EXISTS reviews (
          id INTEGER PRIMARY KEY AUTOINCREMENT, candidate_id TEXT NOT NULL, action TEXT NOT NULL,
          reviewer TEXT NOT NULL, reason TEXT NOT NULL, ts REAL NOT NULL,
          old_version INTEGER NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS step_resolutions (
          id INTEGER PRIMARY KEY AUTOINCREMENT, step_id INTEGER NOT NULL, outcome TEXT NOT NULL,
          reviewer TEXT NOT NULL, reason TEXT NOT NULL, ts REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS navigation_memory (
          id INTEGER PRIMARY KEY AUTOINCREMENT, step_id INTEGER NOT NULL UNIQUE,
          source_screen TEXT NOT NULL, target_screen TEXT NOT NULL, source_hash TEXT NOT NULL, width INTEGER NOT NULL,
          height INTEGER NOT NULL, action TEXT NOT NULL, point_x REAL NOT NULL, point_y REAL NOT NULL,
          before_path TEXT NOT NULL, after_path TEXT NOT NULL, created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS context_summaries (
          id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, through_step INTEGER NOT NULL,
          summary TEXT NOT NULL, created REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS steps_run ON steps(run_id,id);
        CREATE TABLE IF NOT EXISTS model_outputs (
          id TEXT PRIMARY KEY, run_id TEXT, started REAL NOT NULL, output TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS model_outputs_started ON model_outputs(started,id);
        CREATE TABLE IF NOT EXISTS model_inputs (
          id TEXT PRIMARY KEY, started REAL NOT NULL, prompt TEXT NOT NULL, png BLOB);
        CREATE INDEX IF NOT EXISTS navigation_memory_screen ON navigation_memory(source_screen,created);
        CREATE INDEX IF NOT EXISTS candidates_status ON candidates(status,created);
        ''')
        missing = [table for table in ('candidates', 'documents') if 'category' not in
                   {row['name'] for row in self.db.execute(f'PRAGMA table_info({table})')}]
        if missing:
            self.db.execute('BEGIN IMMEDIATE')
            try:
                for table in missing:
                    columns = {row['name'] for row in self.db.execute(f'PRAGMA table_info({table})')}
                    if 'category' not in columns:
                        # Keep legacy knowledge available; pending entries can be reclassified.
                        self.db.execute(f"ALTER TABLE {table} ADD COLUMN category TEXT NOT NULL DEFAULT 'operation_guide'")
                self.db.execute('COMMIT')
            except Exception:
                self.db.execute('ROLLBACK')
                raise
        self.repair_unsupported_operations()
        if self.db.execute("SELECT 1 FROM candidates WHERE status='pending' LIMIT 1").fetchone():
            self.db.execute('BEGIN IMMEDIATE')
            try:
                for row in self.db.execute('''SELECT c.* FROM candidates c JOIN steps s ON s.id=c.source_step
                    WHERE c.status='pending' ''').fetchall():
                    self._index_knowledge(row)
                self.db.execute('COMMIT')
            except Exception:
                self.db.execute('ROLLBACK')
                raise
        self.db.executescript(PROGRESS_SCHEMA)

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def set_profile(self, data):
        for key, value in data.items():
            self.db.execute('INSERT INTO profile VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                            (key, json.dumps(value, ensure_ascii=False)))

    def profile(self):
        return {r['key']: json.loads(r['value']) for r in self.db.execute('SELECT * FROM profile')}

    def start_run(self, goal, settings, parent_id=None, *, user_screenshot=None):
        run = uuid.uuid4().hex
        self.db.execute('SAVEPOINT start_run')
        try:
            self.db.execute('INSERT INTO runs(id,goal,settings,status,started,parent_id) VALUES(?,?,?,?,?,?)',
                            (run, goal, json.dumps(settings), 'running', time.time(), parent_id))
            if user_screenshot is not None:
                self.save_user_screenshot('run', run, user_screenshot)
            if not settings.get('manual') and not settings.get('dry_run'):
                root = self.root_run(run)
                self.db.execute('''INSERT INTO goals(id,objective,status,progress,updated) VALUES(?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET status='running',updated=excluded.updated''',
                    (root, goal, 'running', '{}', time.time()))
        except Exception:
            self.db.execute('ROLLBACK TO start_run')
            raise
        finally:
            self.db.execute('RELEASE start_run')
        return run

    def finish(self, run, status, reason, error=None):
        self.db.execute('UPDATE runs SET status=?,reason=?,error=?,finished=? WHERE id=?',
                        (status, reason, error, time.time(), run))
        current = self.get_run(run)
        if current and current['settings'].get('is_subagent'):
            return
        state = self.goal_state(run)
        if state:
            progress = {**state['progress'], 'last_run_id': run, 'stop_reason': reason, 'last_error': error or ''}
            self.db.execute('UPDATE goals SET status=?,progress=?,updated=? WHERE id=?',
                            (status, json.dumps(progress, ensure_ascii=False), time.time(), state['id']))

    def get_run(self, run):
        row = self.db.execute('SELECT * FROM runs WHERE id=?', (run,)).fetchone()
        return {**dict(row), 'settings': json.loads(row['settings'])} if row else None

    def root_run(self, run):
        row = self.db.execute('''WITH RECURSIVE ancestors(id,parent_id,depth) AS (
            SELECT id,parent_id,0 FROM runs WHERE id=? UNION ALL
            SELECT r.id,r.parent_id,a.depth+1 FROM runs r JOIN ancestors a ON r.id=a.parent_id WHERE a.depth<100)
            SELECT id FROM ancestors ORDER BY depth DESC LIMIT 1''', (run,)).fetchone()
        return row['id'] if row else None

    def goal_state(self, run):
        root = self.root_run(run)
        try:
            row = self.db.execute('SELECT * FROM goals WHERE id=?', (root,)).fetchone()
        except sqlite3.OperationalError as exc:
            # Read-only chat polling can precede the first schema migration after an upgrade.
            if 'no such table: goals' in str(exc):
                return None
            raise
        return {**dict(row), 'progress': json.loads(row['progress'])} if row else None

    def user_screenshot(self, kind, item_id):
        try:
            row = self.db.execute('SELECT png FROM user_screenshots WHERE kind=? AND item_id=?',
                                  (kind, item_id)).fetchone()
        except sqlite3.OperationalError as exc:
            if 'no such table: user_screenshots' not in str(exc):
                raise
            return None
        return row['png'] if row else None

    def save_user_screenshot(self, kind, item_id, png):
        self.db.execute('INSERT INTO user_screenshots(kind,item_id,png) VALUES(?,?,?)', (kind, item_id, png))

    def goal_screenshot(self, run):
        root = self.root_run(run)
        row = self.db.execute("""SELECT s.png FROM user_messages m JOIN user_screenshots s
            ON s.kind='message' AND s.item_id=m.id WHERE m.goal_id=? AND m.status='applied'
            ORDER BY m.seq DESC LIMIT 1""", (root,)).fetchone()
        return row['png'] if row else self.user_screenshot('run', root)

    def queue_message(self, run, content, message_id=None, *, user_screenshot=None):
        content = content.strip() if isinstance(content, str) else ''
        if len(content) > 2000 or (not content and user_screenshot is None):
            raise ConfigError('请提供截图或 1 到 2000 个字符的追加消息')
        message_id = message_id or uuid.uuid4().hex
        self.db.execute('BEGIN IMMEDIATE')
        try:
            root = self.root_run(run)
            existing = self.db.execute('SELECT * FROM user_messages WHERE id=?', (message_id,)).fetchone()
            if existing:
                if (existing['goal_id'] != root or existing['content'] != content
                        or self.user_screenshot('message', message_id) != user_screenshot):
                    raise ConfigError('消息标识已用于其他内容')
                result = dict(existing)
            else:
                current = self.get_run(run)
                if not current or current['status'] != 'running':
                    raise TaskError('目标已结束，请直接发送新目标')
                if self.db.execute("SELECT COUNT(*) FROM user_messages WHERE goal_id=? AND status='pending'", (root,)).fetchone()[0] >= 20:
                    raise TaskError('待处理消息已达 20 条，请等待助手处理')
                self.db.execute('INSERT INTO user_messages(id,goal_id,run_id,content,created) VALUES(?,?,?,?,?)',
                                (message_id, root, run, content, time.time()))
                if user_screenshot is not None:
                    self.save_user_screenshot('message', message_id, user_screenshot)
                result = dict(self.db.execute('SELECT * FROM user_messages WHERE id=?', (message_id,)).fetchone())
            self.db.execute('COMMIT')
        except Exception:
            self.db.execute('ROLLBACK')
            raise
        return result

    def has_pending_messages(self, run):
        return self.db.execute("SELECT 1 FROM user_messages WHERE goal_id=? AND status='pending' LIMIT 1",
                               (self.root_run(run),)).fetchone() is not None

    def consume_message(self, run):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            row = self.db.execute("SELECT * FROM user_messages WHERE goal_id=? AND status='pending' ORDER BY seq LIMIT 1",
                                   (self.root_run(run),)).fetchone()
            if row:
                self.db.execute("UPDATE user_messages SET status='applied',applied=? WHERE id=?", (time.time(), row['id']))
            self.db.execute('COMMIT')
        except Exception:
            self.db.execute('ROLLBACK')
            raise
        return dict(row) if row else None

    def applied_messages(self, run, limit=12):
        rows = self.db.execute("SELECT id,content,created FROM user_messages WHERE goal_id=? AND status='applied' ORDER BY seq DESC LIMIT ?",
                               (self.root_run(run), limit)).fetchall()
        return [dict(row) for row in reversed(rows)]

    def update_goal_progress(self, run, data=None, **observed):
        state = self.goal_state(run)
        if not state:
            return
        progress = state['progress']
        if isinstance(data, dict):
            for key in ('completed', 'remaining'):
                value = data.get(key)
                if isinstance(value, list) and all(isinstance(item, str) for item in value):
                    progress[key] = [item.strip()[:500] for item in value[:30] if item.strip()]
            if isinstance(data.get('summary'), str):
                progress['summary'] = data['summary'].strip()[:3000]
        progress.update(observed)
        self.db.execute('UPDATE goals SET progress=?,updated=? WHERE id=?',
                        (json.dumps(progress, ensure_ascii=False), time.time(), state['id']))

    def resumable_run(self):
        seen = set()
        rows = self.db.execute('SELECT id FROM runs WHERE started>? ORDER BY started DESC',
                               (self.profile().get('history_cleared_at', 0),)).fetchall()
        for row in rows:
            run = self.get_run(row['id'])
            settings = run['settings']
            if (settings.get('manual') or settings.get('dry_run') or settings.get('navigation_capture')
                    or not settings.get('allowed_risks')):
                continue
            root = self.root_run(run['id'])
            if root in seen:
                continue
            seen.add(root)
            state = self.goal_state(run['id'])
            if run['status'] != 'completed' and (not state or state['status'] != 'completed'):
                return run
        return None

    def goal_context(self, run, limit=10, include_subtasks=False):
        root = self.root_run(run)
        descendants = self.db.execute('''WITH RECURSIVE descendants(id) AS (
            SELECT ? UNION ALL SELECT r.id FROM runs r JOIN descendants d ON r.parent_id=d.id)
            SELECT r.id,r.settings FROM runs r JOIN descendants d ON d.id=r.id''', (root,)).fetchall()
        ids = [row['id'] for row in descendants if include_subtasks or not json.loads(row['settings']).get('is_subagent')]
        if not ids:
            return []
        placeholders = ','.join('?' for _ in ids)
        rows = self.db.execute(f'''SELECT * FROM steps WHERE run_id IN ({placeholders}) AND ts>?
            ORDER BY id DESC LIMIT ?''', (*ids, self.profile().get('history_cleared_at', 0), limit)).fetchall()
        return [redact_question({key: (json.loads(row[key]) if key == 'action' else row[key])
                 for key in ('id', 'screen', 'observation', 'action', 'outcome', 'note')}
                ) for row in reversed(rows)]

    def user_answer_context(self, run, limit=6):
        answers = []
        for row in self.goal_context(run, 200, include_subtasks=True):
            action = row['action']
            if row['outcome'] == 'answered' and action.get('type') == 'question':
                answers.append(dict(source_step=row['id'], prompt=str(action.get('prompt') or '')[:400],
                    fields=action.get('fields', []), answer=action.get('answer', {})))
        return answers[-limit:]

    def latest_run(self, device_only=False):
        rows = self.db.execute('SELECT * FROM runs WHERE started>? ORDER BY started DESC',
                               (self.profile().get('history_cleared_at', 0),)).fetchall()
        for row in rows:
            run = {**dict(row), 'settings': json.loads(row['settings'])}
            if run['settings'].get('is_subagent'):
                continue
            if device_only and (run['settings'].get('manual') or run['settings'].get('navigation_capture')
                                or not run['settings'].get('allowed_risks')):
                continue
            return run
        return None

    def record_step(self, run, screen, observation, action, outcome, before, after, retrieved_ids, note=''):
        cur = self.db.execute('''INSERT INTO steps(run_id,ts,screen,observation,action,outcome,before_path,after_path,retrieved_ids,note)
                               VALUES(?,?,?,?,?,?,?,?,?,?)''',
                             (run, time.time(), screen[:120], observation[:3000], json.dumps(action, ensure_ascii=False),
                              outcome, before, after, json.dumps(retrieved_ids), note[:2000]))
        self.update_goal_progress(run, last_step=cur.lastrowid, last_screen=screen[:120],
                                  last_observation=observation[:3000], last_outcome=outcome)
        if getattr(self, 'active_task_id', None):
            self.db.execute('INSERT INTO task_operations(step_id,task_id,finished) VALUES(?,?,?)',
                (cur.lastrowid, self.active_task_id,
                 None if outcome in {'pending','waiting_timer','waiting_input'} else time.time()))
        return cur.lastrowid

    def update_step(self, step, outcome, after, note=''):
        self.db.execute('UPDATE steps SET outcome=?,after_path=?,note=? WHERE id=?', (outcome, after, note[:2000], step))
        row = self.db.execute('SELECT run_id FROM steps WHERE id=?', (step,)).fetchone()
        if row:
            self.update_goal_progress(row['run_id'], last_step=step, last_outcome=outcome, last_note=note[:2000])
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='task_operations'").fetchone():
            self.db.execute('UPDATE task_operations SET finished=? WHERE step_id=?', (time.time(), step))

    def record_navigation(self, step, screen, target_screen, fingerprint, width, height, action, x, y, before, after):
        self.db.execute('''INSERT OR IGNORE INTO navigation_memory
            (step_id,source_screen,target_screen,source_hash,width,height,action,point_x,point_y,before_path,after_path,created)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
            (step, screen[:120], target_screen[:120], fingerprint, width, height, json.dumps(action, ensure_ascii=False),
             x, y, before, after, time.time()))

    def match_navigation(self, frame, limit=5, max_distance=10):
        fingerprint = dhash(frame.png)
        rows = self.db.execute('''SELECT * FROM navigation_memory
            WHERE width=? AND height=? ORDER BY created DESC LIMIT 500''', (frame.width, frame.height)).fetchall()
        matched = []
        for row in rows:
            score = distance(fingerprint, row['source_hash'])
            if score <= max_distance:
                action = json.loads(row['action'])
                matched.append(dict(id=row['id'], screen=row['source_screen'], label=action.get('label', ''),
                                    target_screen=row['target_screen'],
                                    type=action.get('type'), action=action, point=[row['point_x'], row['point_y']],
                                    before_path=row['before_path'], after_path=row['after_path'],
                                    hash_distance=score, created=row['created']))
        unique = {}
        for item in sorted(matched, key=lambda item: (item['hash_distance'], -item['created'])):
            key = (item['screen'], item['target_screen'], item['type'], tuple(round(p, 2) for p in item['point']))
            unique.setdefault(key, item)
        return list(unique.values())[:limit]

    def navigation_memories(self, limit=100):
        try:
            rows = self.db.execute('SELECT * FROM navigation_memory ORDER BY created DESC LIMIT ?',
                                   (max(1, min(500, int(limit))),)).fetchall()
        except sqlite3.OperationalError as exc:
            if 'no such table: navigation_memory' not in str(exc):
                raise
            return []
        return [{**dict(row), 'action': json.loads(row['action'])} for row in rows]

    def navigation_count(self):
        try:
            return self.db.execute('SELECT COUNT(*) FROM navigation_memory').fetchone()[0]
        except sqlite3.OperationalError as exc:
            if 'no such table: navigation_memory' not in str(exc):
                raise
            return 0

    def latest_context_summary(self, run_id, inherit=True):
        if not inherit:
            row = self.db.execute('SELECT * FROM context_summaries WHERE run_id=? ORDER BY id DESC LIMIT 1', (run_id,)).fetchone()
            return dict(row) if row else None
        row = self.db.execute('''WITH RECURSIVE ancestors(id,depth) AS (
            SELECT ?,0 UNION ALL
            SELECT r.parent_id,a.depth+1 FROM runs r JOIN ancestors a ON r.id=a.id
            WHERE r.parent_id IS NOT NULL AND a.depth<100)
            SELECT s.* FROM context_summaries s JOIN ancestors a ON a.id=s.run_id
            ORDER BY a.depth,s.id DESC LIMIT 1''', (run_id,)).fetchone()
        return dict(row) if row else None

    def save_context_summary(self, run_id, through_step, summary):
        summary = summary.strip()[:12000]
        if not summary:
            raise ConfigError('上下文摘要不能为空')
        self.db.execute('INSERT INTO context_summaries(run_id,through_step,summary,created) VALUES(?,?,?,?)',
                        (run_id, through_step, summary, time.time()))
        return self.db.execute('SELECT last_insert_rowid()').fetchone()[0]

    def uncompressed_context(self, run_id, limit=None, inherit=True):
        """Read unsummarized steps in order; model token budgets govern compaction."""
        summary = self.latest_context_summary(run_id, inherit=inherit)
        through = summary['through_step'] if summary else 0
        limit = -1 if limit is None else limit
        if inherit:
            rows = self.db.execute('''WITH RECURSIVE ancestors(id,depth) AS (
                SELECT ?,0 UNION ALL
                SELECT r.parent_id,a.depth+1 FROM runs r JOIN ancestors a ON r.id=a.id
                WHERE r.parent_id IS NOT NULL AND a.depth<100)
                SELECT s.* FROM steps s JOIN ancestors a ON a.id=s.run_id
                WHERE s.id>? AND s.ts>? ORDER BY s.id LIMIT ?''',
                (run_id, through, self.profile().get('history_cleared_at', 0), limit)).fetchall()
        else:
            rows = self.db.execute('''SELECT * FROM steps WHERE run_id=? AND id>? AND ts>?
                ORDER BY id LIMIT ?''',
                (run_id, through, self.profile().get('history_cleared_at', 0), limit)).fetchall()
        return [redact_question({key: json.loads(row[key]) if key == 'action' else row[key]
                for key in ('id', 'screen', 'observation', 'action', 'outcome', 'note')}) for row in rows]

    def delete_navigation(self, record_id):
        result = self.db.execute('DELETE FROM navigation_memory WHERE id=?', (record_id,))
        if not result.rowcount:
            raise ConfigError('页面操作记忆不存在')

    def start_subtask(self, parent_run, request):
        task = uuid.uuid4().hex
        self.db.execute('INSERT INTO subtasks(id,parent_run_id,goal,request,status,created) VALUES(?,?,?,?,?,?)',
                        (task, parent_run, request['goal'], json.dumps(request, ensure_ascii=False), 'running', time.time()))
        return task

    def update_subtask(self, task, status, result=None, child_run=None):
        terminal = status in {'completed','failed','attention','waiting_user','interrupted','cancelled'}
        self.db.execute('UPDATE subtasks SET status=?,result=?,child_run_id=COALESCE(?,child_run_id),finished=? WHERE id=?',
                        (status, json.dumps(result or {}, ensure_ascii=False), child_run, time.time() if terminal else None, task))

    def subtasks(self, parent_run=None, limit=20):
        clause, args = ('WHERE parent_run_id=?', [parent_run]) if parent_run else ('', [])
        try:
            rows = self.db.execute(f'SELECT * FROM subtasks {clause} ORDER BY created DESC LIMIT ?', (*args, limit)).fetchall()
        except sqlite3.OperationalError as exc:
            if 'no such table: subtasks' not in str(exc):
                raise
            return []
        return [{**dict(row), 'request': json.loads(row['request']), 'result': json.loads(row['result'])} for row in rows]

    def question(self, step):
        row = self.db.execute('SELECT * FROM steps WHERE id=?', (step,)).fetchone()
        if not row:
            return None
        return {**dict(row), 'action': json.loads(row['action'] or '{}')}

    def answer_question(self, step, answers):
        row = self.db.execute('SELECT run_id,outcome,action FROM steps WHERE id=?', (step,)).fetchone()
        if not row:
            raise ConfigError('问题记录不存在')
        action = json.loads(row['action'] or '{}')
        if action.get('type') != 'question':
            raise ConfigError('这条记录不是游戏助手的提问')
        if row['outcome'] == 'answered':
            raise TaskError('这个问题已经回答过了')
        if row['outcome'] not in {'waiting_input', 'question_expired'}:
            raise TaskError('这个问题当前不可回答')
        try:
            question = normalize_question({'prompt': action.get('prompt', ''), 'fields': action.get('fields', [])})
        except ConfigError as exc:
            raise ConfigError('问题记录无效：' + str(exc)) from exc
        clean = validate_answers(question, answers)
        protected = protect_answers(self.directory, step, question, clean)
        action['answer'] = protected
        action['answered'] = time.time()
        note = answer_summary(question, clean)
        self.db.execute('UPDATE steps SET outcome=?,action=?,note=? WHERE id=?',
                        ('answered', json.dumps(action, ensure_ascii=False), note, step))
        run = self.db.execute('SELECT status FROM runs WHERE id=?', (row['run_id'],)).fetchone()
        return {'step': step, 'answers': protected, 'summary': note, 'outcome': 'answered',
                'active': bool(run and run['status'] == 'running')}

    def approved_scope_risks(self, run):
        risks = set()
        for row in self.db.execute("SELECT action FROM steps WHERE run_id=? AND outcome='answered'", (run,)):
            action = json.loads(row['action'] or '{}')
            if not isinstance(action, dict):
                continue
            decision = (action.get('answer') or {}).get('decision')
            risk = action.get('scope_risk')
            if decision == 'allow_all':
                risks.add('*')
            elif decision == 'allow' and isinstance(risk, str):
                risks.add(risk)
        return risks

    def update_run_settings(self, run, settings):
        self.db.execute('UPDATE runs SET settings=? WHERE id=?',
                        (json.dumps(settings, ensure_ascii=False), run))

    def unresolved(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM steps WHERE outcome IN ('pending','uncertain') ORDER BY id")]

    def repair_unsupported_operations(self):
        """Repair legacy uncertain records only when the client explicitly rejected a command."""
        rows = self.db.execute('''SELECT s.id,s.run_id,s.action,s.note FROM steps s JOIN runs r ON r.id=s.run_id
            WHERE s.outcome='uncertain' AND r.status!='running' ''').fetchall()
        repaired = []
        for row in rows:
            try:
                action = json.loads(row['action']).get('type')
            except (ValueError, AttributeError):
                continue
            if action not in {'home', 'back', 'tap', 'swipe'} or not is_unknown_command(row['note'], action):
                continue
            try:
                self.resolve_step(row['id'], 'not_applied', 'system/compatibility',
                    f'自动核实：客户端明确拒绝命令，已确认未执行。原响应：{row["note"]}')
            except TaskError:
                continue
            repaired.append(row['id'])
            if not self.db.execute("SELECT 1 FROM steps WHERE run_id=? AND outcome IN ('pending','uncertain')",
                                   (row['run_id'],)).fetchone():
                changed = self.db.execute('''UPDATE runs SET status='interrupted',reason=?,error=NULL
                    WHERE id=? AND status='attention' ''',
                    ('客户端拒绝的命令已核实为未执行，可继续未完成目标', row['run_id'])).rowcount
                if changed:
                    state = self.goal_state(row['run_id'])
                    if state and state['status'] == 'attention' and state['progress'].get('last_run_id') == row['run_id']:
                        self.db.execute("UPDATE goals SET status='interrupted',updated=? WHERE id=?",
                                        (time.time(), state['id']))
                        if state['progress'].get('last_step') == row['id']:
                            self.update_goal_progress(row['run_id'], last_outcome='not_applied', last_error='',
                                last_note='客户端明确拒绝命令，已确认未执行')
        return repaired

    def resolve_step(self, step, outcome, reviewer, reason):
        if outcome not in {'confirmed', 'not_applied'} or not reviewer.strip() or not reason.strip():
            raise ConfigError('请填写操作核实结果、审核人与说明')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            r = self.db.execute('SELECT outcome FROM steps WHERE id=?', (step,)).fetchone()
            if not r or r['outcome'] not in {'pending', 'uncertain'}:
                raise TaskError('操作记录不存在或已经处理')
            self.db.execute('UPDATE steps SET outcome=?,note=? WHERE id=?', (outcome, reason[:2000], step))
            self.db.execute('INSERT INTO step_resolutions(step_id,outcome,reviewer,reason,ts) VALUES(?,?,?,?,?)',
                            (step, outcome, reviewer, reason, time.time()))
            self.db.execute('COMMIT')
        except Exception:
            self.db.execute('ROLLBACK')
            raise

    def recent(self, limit=12, run_id=None):
        clause, args = 'ts>?', [self.profile().get('history_cleared_at', 0)]
        if run_id is not None:
            clause += ' AND run_id=?'
            args.append(run_id)
        rows = self.db.execute(f'SELECT * FROM steps WHERE {clause} ORDER BY id DESC LIMIT ?',
                               (*args, limit)).fetchall()
        result = []
        for row in reversed(rows):
            item = {**dict(row), 'action': json.loads(row['action']), 'retrieved_ids': json.loads(row['retrieved_ids'])}
            item['has_action_evidence'] = (self.directory/'evidence'/row['run_id']/
                                           f"{row['id']:04d}-before-action.jpg").is_file()
            result.append(item)
        return result

    def working_context(self, limit=10, run_id=None):
        # Only observed episodes enter working memory; candidate text is never copied here.
        return [redact_question({k: r[k] for k in ('id', 'screen', 'observation', 'action', 'outcome', 'note')})
                for r in self.recent(limit, run_id)]

    def conversation_context(self, run_id, limit=3):
        """Bounded prior goals from this game's account; no knowledge promotion or replay."""
        current = self.get_run(run_id)
        if not current:
            return []
        rows = self.db.execute('SELECT id FROM runs WHERE started<? AND started>? ORDER BY started DESC',
            (current['started'], self.profile().get('history_cleared_at', 0))).fetchall()
        context, seen = [], {self.root_run(run_id)}
        for row in rows:
            previous = self.get_run(row['id'])
            if previous['settings'].get('manual') or previous['settings'].get('dry_run') or previous['settings'].get('navigation_capture'):
                continue
            root = self.root_run(previous['id'])
            if root in seen:
                continue
            seen.add(root)
            state = self.goal_state(previous['id'])
            progress = (state or {}).get('progress', {})
            compacted = self.latest_context_summary(previous['id'])
            recent = self.goal_context(previous['id'], 4)
            steps = [{key: item[key] for key in ('screen', 'outcome', 'action')} |
                     {'observation': item['observation'][:350], 'note': item['note'][:350]} for item in recent]
            context.append(dict(goal=previous['goal'][:600], status=previous['status'],
                reason=(previous['reason'] or '')[:400], completed=progress.get('completed', [])[:8],
                remaining=progress.get('remaining', [])[:8], summary=progress.get('summary', '')[:600], steps=steps,
                context_summary=compacted['summary'][:2000] if compacted else '',
                user_updates=[message['content'][:600] for message in self.applied_messages(previous['id'],6)]))
            if len(context) >= limit:
                break
        return list(reversed(context))

    def clear_history(self):
        """Delete chat history, keeping only source records needed by learned knowledge."""
        self.db.execute('BEGIN IMMEDIATE')
        try:
            if self.unresolved():
                raise TaskError('存在未确认的设备操作，请先核实后清空历史记录')
            cutoff = time.time()
            self.set_profile({'history_cleared_at': cutoff})
            self.db.execute('DELETE FROM context_summaries')
            self.db.execute('DELETE FROM model_outputs')
            self.db.execute('DELETE FROM model_inputs')
            self.db.execute('DELETE FROM user_screenshots')
            self.db.execute('DELETE FROM progress_reports')
            self.db.execute('DELETE FROM task_operations')
            self.db.execute('DELETE FROM assistant_tasks')
            # Scripts retain their original operation evidence even if navigation
            # entries were removed separately. Disabled scripts retain provenance too.
            script_steps = {sid for row in self.db.execute('SELECT steps FROM experience_scripts')
                            for sid in json.loads(row['steps']).get('original_step_ids', [])}
            script_steps.update(row['step_id'] for row in self.db.execute('SELECT step_id FROM menu_edges'))
            self.db.execute('CREATE TEMP TABLE IF NOT EXISTS retained_script_steps(id INTEGER PRIMARY KEY)')
            self.db.execute('DELETE FROM retained_script_steps')
            self.db.executemany('INSERT INTO retained_script_steps(id) VALUES(?)', [(sid,) for sid in script_steps])
            self.db.execute('''DELETE FROM step_resolutions WHERE step_id NOT IN (
                SELECT source_step FROM candidates UNION SELECT step_id FROM knowledge_evidence
                UNION SELECT step_id FROM navigation_memory UNION SELECT id FROM retained_script_steps)''')
            deleted = self.db.execute('''DELETE FROM steps WHERE id NOT IN (
                SELECT source_step FROM candidates UNION SELECT step_id FROM knowledge_evidence
                UNION SELECT step_id FROM navigation_memory UNION SELECT id FROM retained_script_steps)''').rowcount
            self.db.execute('DELETE FROM exploration_legacy_tasks')
            self.db.execute('DELETE FROM exploration_attempts')
            self.db.execute('DELETE FROM goals')
            self.db.execute('DELETE FROM user_messages')
            self.db.execute('DELETE FROM subtasks')
            self.db.execute('DELETE FROM runs WHERE id NOT IN (SELECT run_id FROM steps)')
            self.db.execute('COMMIT')
        except Exception:
            self.db.execute('ROLLBACK')
            raise
        retained = set()
        for row in self.db.execute('SELECT id,run_id,before_path,after_path FROM steps'):
            retained.update((self.directory/row[key]).resolve() for key in ('before_path', 'after_path') if row[key])
            retained.add((self.directory/'evidence'/row['run_id']/f"{row['id']:04d}-before-action.jpg").resolve())
        for row in self.db.execute('SELECT before_path,after_path FROM navigation_memory'):
            retained.update((self.directory/row[key]).resolve() for key in ('before_path', 'after_path') if row[key])
        evidence_root = (self.directory/'evidence').resolve()
        cleanup_warning = False
        safe_root = evidence_root.is_relative_to(self.directory.resolve())
        if not safe_root:
            cleanup_warning = True
        for path in (evidence_root.rglob('*.jpg') if safe_root else []):
            if path.resolve().is_relative_to(evidence_root) and path.resolve() not in retained:
                try:
                    path.unlink()
                except OSError:
                    cleanup_warning = True
        return {'deleted_steps': deleted, 'stats': self.stats(),
                'cleanup_warning': '部分历史截图未能删除' if cleanup_warning else ''}

    def save_model_input(self, request_id, started, prompt, png):
        self.db.execute('INSERT OR IGNORE INTO model_inputs VALUES(?,?,?,?)',
                        (request_id, started, prompt, png))

    def model_input(self, request_id, *, image=False):
        column = 'png' if image else 'prompt, png IS NOT NULL AS has_image'
        try:
            row = self.db.execute(f'SELECT {column} FROM model_inputs WHERE id=? AND started>?',
                                  (request_id, self.profile().get('history_cleared_at', 0))).fetchone()
        except sqlite3.OperationalError as exc:
            if 'no such table: model_inputs' not in str(exc):
                raise
            row = None
        if not row or (image and row['png'] is None):
            raise ConfigError('该请求没有保存此模型输入')
        return row['png'] if image else dict(prompt=row['prompt'], has_image=bool(row['has_image']))

    def save_model_output(self, run_id, output):
        """Save one terminal response, independently of steps and prompt context."""
        if output.get('status') not in {'completed', 'failed', 'cancelled'}:
            return
        value = dict(output)
        for field in ('reasoning', 'content'):
            value[field] = value.pop('full_'+field, value.get(field, ''))
            value[field+'_chars'] = len(value[field])
            value[field+'_truncated'] = False
        value.update(kind='model_output', run_id=run_id, at=value['started_at'], persisted=True)
        # A request ID is immutable once saved, including failed retry attempts.
        self.db.execute('INSERT OR IGNORE INTO model_outputs(id,run_id,started,output) VALUES(?,?,?,?)',
                        (value['id'], run_id, value['started_at'], json.dumps(value, ensure_ascii=False)))

    def model_outputs(self, limit=28):
        try:
            rows = self.db.execute('SELECT id,output FROM model_outputs WHERE started>? ORDER BY started DESC,id DESC LIMIT ?',
                                  (self.profile().get('history_cleared_at', 0), max(1, min(int(limit), 60)))).fetchall()
        except sqlite3.OperationalError as exc:
            if 'no such table: model_outputs' not in str(exc):
                raise
            return []  # Existing databases remain readable before the next run's migration.
        results = []
        has_inputs = self.db.execute("SELECT 1 FROM sqlite_master WHERE name='model_inputs'").fetchone()
        inputs = {}
        if rows and has_inputs:
            ids = [row['id'] for row in rows]
            placeholders = ','.join('?' * len(ids))
            inputs = {row['id']: bool(row['has_image']) for row in self.db.execute(
                f'SELECT id, png IS NOT NULL AS has_image FROM model_inputs WHERE id IN ({placeholders})', ids)}
        for row in reversed(rows):
            value = json.loads(row['output'])
            if value['id'] in inputs:
                value['has_input'] = True
                value['has_input_image'] = inputs[value['id']]
            for field in ('reasoning', 'content'):
                text = value[field]
                value[field] = text[-16000:] if field == 'reasoning' else text[:16000]
                value[field+'_truncated'] = len(text) > 16000
            results.append(value)
        return results

    def model_output(self, request_id):
        try:
            row = self.db.execute('SELECT output FROM model_outputs WHERE id=? AND started>?',
                                  (request_id, self.profile().get('history_cleared_at', 0))).fetchone()
        except sqlite3.OperationalError as exc:
            if 'no such table: model_outputs' not in str(exc):
                raise
            row = None
        if not row:
            raise ConfigError('模型响应记录不存在')
        return json.loads(row['output'])

    def conversation(self, limit=28):
        """Chronological run/step timeline for the dashboard chat surface.

        Run boundaries, observations, actions and knowledge references share the
        durable operation memory. Model responses are display-only records and
        are not added to the prompt context or operation steps. Reads stay
        side-effect free.
        """
        limit = max(1, min(int(limit), 60))
        rows = [dict(r) for r in self.db.execute('SELECT * FROM steps WHERE ts>? ORDER BY id DESC LIMIT ?',
                (self.profile().get('history_cleared_at', 0), limit))]
        rows.reverse()
        runs, totals, proposals, documents = {}, {}, {}, {}
        if rows:
            run_ids = list(dict.fromkeys(r['run_id'] for r in rows))
            step_ids = [r['id'] for r in rows]
            placeholders = ','.join('?' * len(run_ids))
            runs = {r['id']: dict(r) for r in self.db.execute(f'SELECT * FROM runs WHERE id IN ({placeholders})', run_ids)}
            totals = {r['run_id']: r['count'] for r in self.db.execute(
                f'SELECT run_id,COUNT(*) AS count FROM steps WHERE run_id IN ({placeholders}) GROUP BY run_id', run_ids)}
            placeholders = ','.join('?' * len(step_ids))
            for r in self.db.execute(
                    f'SELECT id,title,status,source_step FROM candidates WHERE source_step IN ({placeholders}) ORDER BY created', step_ids):
                proposals.setdefault(r['source_step'], []).append(dict(id=r['id'], title=r['title'], status=r['status']))
            doc_ids = [i for r in rows for i in json.loads(r['retrieved_ids'] or '[]')]
            if doc_ids:
                placeholders = ','.join('?' * len(doc_ids))
                documents = {r['id']: r['title'] for r in self.db.execute(
                    f'SELECT id,title FROM documents WHERE id IN ({placeholders})', doc_ids)}
        # Runs paused during context preparation have no steps, but remain part of
        # the conversation after a subsequent resume or a page reload.
        for row in self.db.execute('SELECT * FROM runs WHERE started>? ORDER BY started DESC LIMIT ?',
                                   (self.profile().get('history_cleared_at', 0), limit)):
            if row['id'] not in runs:
                runs[row['id']] = dict(row)
                totals[row['id']] = self.db.execute('SELECT COUNT(*) FROM steps WHERE run_id=?', (row['id'],)).fetchone()[0]
        for run in list(runs.values()):
            if run['parent_id']:
                root = self.get_run(self.root_run(run['id']))
                if root and root['started'] > self.profile().get('history_cleared_at', 0) and root['id'] not in runs:
                    runs[root['id']] = root
                    totals[root['id']] = self.db.execute('SELECT COUNT(*) FROM steps WHERE run_id=?', (root['id'],)).fetchone()[0]
        messages, seen = [], set()
        run_settings = {key: (json.loads(value['settings']) if isinstance(value['settings'], str) else value['settings'])
                        for key, value in runs.items()}
        active_runs = {}
        for key, value in runs.items():
            active = value['status'] == 'running'
            if active and run_settings[key].get('is_subagent'):
                parent = runs.get(value['parent_id']) or self.get_run(value['parent_id'])
                active = bool(parent and parent['status'] == 'running')
            active_runs[key] = active
        for row in rows:
            run = runs.get(row['run_id'])
            if run and row['run_id'] not in seen:
                seen.add(row['run_id'])
                messages.append(dict(kind='subtask' if run_settings[run['id']].get('is_subagent') else 'resume' if run['parent_id'] else 'run', at=run['started'], run_id=run['id'], goal=run['goal'],
                                     status=run['status'], parent_id=run['parent_id'],
                                     steps=totals.get(run['id'], 0)))
            before = bool(row['before_path']) and (self.directory / row['before_path']).is_file()
            after = bool(row['after_path']) and (self.directory / row['after_path']).is_file()
            messages.append(dict(kind='step', at=row['ts'], step_id=row['id'], run_id=row['run_id'],
                                 actor='subagent' if run_settings[row['run_id']].get('is_subagent') else 'main',
                                 active=active_runs[row['run_id']],
                                 subtask_id=run_settings[row['run_id']].get('subtask_id'),
                                 screen=row['screen'], observation=row['observation'],
                                 action=json.loads(row['action'] or '{}'), outcome=row['outcome'],
                                 note=row['note'], has_evidence=before and after,
                                 has_before_evidence=before, has_after_evidence=after,
                                 has_action_evidence=(self.directory/'evidence'/runs[row['run_id']]['id']/f"{row['id']:04d}-before-action.jpg").is_file(),
                                 retrieved=[dict(id=i, title=documents.get(i, '已撤销的知识'))
                                            for i in json.loads(row['retrieved_ids'] or '[]')],
                                 proposals=proposals.get(row['id'], [])))
        for run_id, run in runs.items():
            if run_id not in seen:
                seen.add(run_id)
                messages.append(dict(kind='subtask' if run_settings[run_id].get('is_subagent') else 'resume' if run['parent_id'] else 'run', at=run['started'], run_id=run_id, goal=run['goal'],
                                     status=run['status'], parent_id=run['parent_id'], steps=totals.get(run_id, 0)))
        for run_id, run in runs.items():
            if run['finished']:
                messages.append(dict(kind='subtask_end' if run_settings[run_id].get('is_subagent') else 'run_end', at=run['finished'], run_id=run_id, status=run['status'],
                                     reason=run['reason'] or '', error=run['error'] or ''))
        try:
            queued = self.db.execute('SELECT * FROM user_messages WHERE created>? ORDER BY seq DESC LIMIT ?',
                                     (self.profile().get('history_cleared_at', 0), limit)).fetchall()
        except sqlite3.OperationalError as exc:
            if 'no such table: user_messages' not in str(exc):
                raise
            queued = []
        messages.extend(dict(kind='user_message', at=row['created'], message_id=row['id'], run_id=row['run_id'],
                             content=row['content'], status=row['status']) for row in reversed(queued))
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='user_screenshots'").fetchone():
            for message in messages:
                if message['kind'] in {'run', 'user_message'}:
                    kind = 'run' if message['kind'] == 'run' else 'message'
                    item_id = message.get('message_id') or message['run_id']
                    message['has_screenshot'] = self.db.execute(
                        'SELECT 1 FROM user_screenshots WHERE kind=? AND item_id=?', (kind, item_id)).fetchone() is not None
        messages.extend(self.model_outputs(limit))
        for index, message in enumerate(messages):
            message['_order'] = index
        ordered = sorted(messages, key=lambda m: (m['at'], m['_order']))
        for message in ordered:
            message.pop('_order', None)
        return [redact_question(message, sms_only=True) for message in ordered]

    def recall(self, query, limit=5):
        wanted = set(search_tokens(query))
        if not wanted:
            return []
        recent_ids = {r['id'] for r in self.recent(10)}
        ranked = []
        for r in self.db.execute('SELECT id,screen,observation,action,outcome,note FROM steps WHERE ts>? ORDER BY id DESC LIMIT 500',
                                 (self.profile().get('history_cleared_at', 0),)):
            if r['id'] in recent_ids:
                continue
            score = len(wanted & set(search_tokens(r['screen']+' '+r['observation']+' '+r['action'])))
            if score:
                ranked.append((score, r['id'], dict(r)))
        return [{**r, 'action': json.loads(r['action'])} for _, _, r in sorted(ranked, key=lambda x:(x[0],x[1]), reverse=True)[:limit]]

    def propose(self, title, body, step, category='operation_guide', *, fact=None, require_fact=False):
        if not isinstance(category, str) or category not in MEMORY_CATEGORIES:
            raise ConfigError('经验分类无效')
        title, body = title.strip()[:160], body.strip()[:4000]
        if not title or not body:
            return None
        if not self.db.execute('SELECT 1 FROM steps WHERE id=?', (step,)).fetchone():
            raise ConfigError('知识候选缺少操作证据')
        fields = ('subject', 'relation', 'value', 'scope')
        valid_fact = (isinstance(fact, dict) and all(isinstance(fact.get(key), str)
                      and 0 < len(fact[key]) <= 500 and fact[key].strip() for key in fields))
        if require_fact and not valid_fact:
            return None
        fact_json = (json.dumps({key: normalized_label(fact[key]) for key in fields}, ensure_ascii=False)
                     if valid_fact else '')
        digest = hashlib.sha256((category+'\n'+title+'\n'+body).encode()).hexdigest()
        fact_key = hashlib.sha256(fact_json.encode()).hexdigest() if fact_json else None
        self.db.execute('BEGIN IMMEDIATE')
        try:
            if self.db.execute('SELECT 1 FROM deleted_knowledge WHERE fingerprint IN (?,?)',
                               (digest, fact_key)).fetchone():
                self.db.execute('ROLLBACK')
                return None
            existing = self.db.execute('SELECT candidate_id FROM knowledge_facts WHERE fact_key=?',
                                       (fact_key,)).fetchone() if fact_key else None
            if existing:
                cid = existing['candidate_id']
            else:
                existing = self.db.execute('''SELECT id FROM candidates
                    WHERE fingerprint=? OR (category=? AND title=? AND body=?)
                    ORDER BY fingerprint=? DESC LIMIT 1''',
                    (digest, category, title, body, digest)).fetchone()
                cid = existing['id'] if existing else uuid.uuid4().hex
                if not existing:
                    self.db.execute('''INSERT INTO candidates(id,fingerprint,title,body,source_step,created,category)
                        VALUES(?,?,?,?,?,?,?)''', (cid, digest, title, body, step, time.time(), category))
                elif fact_key and self.db.execute('SELECT 1 FROM knowledge_facts WHERE candidate_id=?', (cid,)).fetchone():
                    # Distinct structured facts may have identical display text.
                    cid = uuid.uuid4().hex
                    self.db.execute('''INSERT INTO candidates(id,fingerprint,title,body,source_step,created,category)
                        VALUES(?,?,?,?,?,?,?)''', (cid, fact_key, title, body, step, time.time(), category))
                if fact_key:
                    self.db.execute('INSERT INTO knowledge_facts VALUES(?,?,?)', (fact_key, cid, fact_json))
            row = self.db.execute('SELECT * FROM candidates WHERE id=?', (cid,)).fetchone()
            if row['status'] == 'rejected':
                self.db.execute('ROLLBACK')
                return None
            if row['status'] == 'pending':
                self._index_knowledge(row)
            self.db.execute('INSERT OR IGNORE INTO knowledge_evidence VALUES(?,?)', (cid, step))
            self.db.execute('COMMIT')
        except Exception:
            self.db.execute('ROLLBACK')
            raise
        return cid

    def _index_knowledge(self, row):
        cid = row['id']
        self.db.execute("UPDATE candidates SET status='approved' WHERE id=?", (cid,))
        self.db.execute('''INSERT INTO documents(id,title,body,source_candidate,approved,reviewer,category)
            VALUES(?,?,?,?,?,?,?)''', (cid, row['title'], row['body'], cid, time.time(), 'automatic', row['category']))
        self.db.execute('INSERT INTO knowledge_fts(id,tokens) VALUES(?,?)',
                        (cid, ' '.join(search_tokens(row['title']+' '+row['body']))))

    def known_facts(self, limit=30):
        rows = self.db.execute('''SELECT f.fact,c.status FROM knowledge_facts f
            JOIN candidates c ON c.id=f.candidate_id WHERE c.status='approved'
            ORDER BY c.created DESC LIMIT ?''', (limit,)).fetchall()
        return [dict(status=row['status'], **json.loads(row['fact'])) for row in rows]

    def candidates(self, status='approved', limit=50):
        if status not in {'pending', 'approved', 'rejected', 'all'}:
            raise ConfigError('无效的知识候选状态')
        clause = '' if status == 'all' else 'WHERE c.status=?'
        args = (limit,) if status == 'all' else (status, limit)
        rows = self.db.execute(f'''SELECT c.*,s.screen,s.observation,s.action,s.outcome,s.before_path,s.after_path,s.run_id
                                  FROM candidates c JOIN steps s ON s.id=c.source_step {clause}
                                  ORDER BY c.created DESC LIMIT ?''', args).fetchall()
        result = []
        has_evidence = self.db.execute("SELECT 1 FROM sqlite_master WHERE name='knowledge_evidence'").fetchone()
        for row in rows:
            item = dict(row)
            evidence = self.db.execute('SELECT step_id FROM knowledge_evidence WHERE candidate_id=? ORDER BY step_id',
                                       (row['id'],)).fetchall() if has_evidence else []
            item['source_step_ids'] = sorted({row['source_step'], *(entry['step_id'] for entry in evidence)})
            result.append(item)
        return result

    def delete_knowledge(self, cid):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            row = self.db.execute('SELECT * FROM candidates WHERE id=?', (cid,)).fetchone()
            if not row:
                raise ConfigError('知识记录不存在')
            text_key = hashlib.sha256('\n'.join((row['category'], row['title'], row['body'])).encode()).hexdigest()
            self.db.executemany('INSERT OR IGNORE INTO deleted_knowledge VALUES(?)',
                                [(row['fingerprint'],), (text_key,)])
            self.db.execute('''INSERT OR IGNORE INTO deleted_knowledge
                SELECT fact_key FROM knowledge_facts WHERE candidate_id=?''', (cid,))
            self.db.execute('DELETE FROM knowledge_fts WHERE id=?', (cid,))
            self.db.execute('DELETE FROM documents WHERE id=?', (cid,))
            self.db.execute('DELETE FROM knowledge_facts WHERE candidate_id=?', (cid,))
            self.db.execute('DELETE FROM knowledge_evidence WHERE candidate_id=?', (cid,))
            self.db.execute('DELETE FROM reviews WHERE candidate_id=?', (cid,))
            self.db.execute('DELETE FROM candidates WHERE id=?', (cid,))
            self.db.execute('COMMIT')
        except Exception:
            self.db.execute('ROLLBACK')
            raise

    def retrieve(self, query, limit=5):
        tokens = search_tokens(query)[:60]
        if not tokens:
            return []
        expression = ' OR '.join('"'+t.replace('"', '""')+'"' for t in tokens)
        rows = self.db.execute('''SELECT d.id,d.title,d.body,d.source_candidate,d.reviewer,d.category,c.source_step
          FROM knowledge_fts f JOIN documents d ON d.id=f.id
          JOIN candidates c ON c.id=d.source_candidate AND c.status='approved'
          WHERE knowledge_fts MATCH ? ORDER BY bm25(knowledge_fts) LIMIT ?''', (expression, limit)).fetchall()
        return [dict(r) for r in rows]

    def review_log(self, limit=50):
        return [dict(r) for r in self.db.execute('SELECT * FROM reviews ORDER BY id DESC LIMIT ?', (limit,))]

    def stats(self):
        return {k: self.db.execute(f'SELECT COUNT(*) FROM {k}').fetchone()[0]
                for k in ('candidates', 'documents', 'reviews')} | {
                    'steps': self.db.execute('SELECT COUNT(*) FROM steps WHERE ts>?',
                        (self.profile().get('history_cleared_at', 0),)).fetchone()[0],
                    'runs': self.db.execute('SELECT COUNT(*) FROM runs WHERE started>?',
                        (self.profile().get('history_cleared_at', 0),)).fetchone()[0],
                    'pending': self.db.execute("SELECT COUNT(*) FROM candidates WHERE status='pending'").fetchone()[0]}

    def evidence(self, step, kind):
        if kind == 'before-action':
            row = self.db.execute('SELECT run_id FROM steps WHERE id=?', (step,)).fetchone()
            if not row:
                raise ConfigError('操作记录不存在')
            path = (self.directory/'evidence'/row['run_id']/f'{step:04d}-before-action.jpg').resolve()
            if not path.is_relative_to(self.directory.resolve()) or not path.is_file():
                raise ConfigError('动作轨迹截图不存在')
            return path
        if kind not in {'before', 'after'}:
            raise ConfigError('无效的证据类型')
        row = self.db.execute('SELECT before_path,after_path FROM steps WHERE id=?', (step,)).fetchone()
        if not row:
            raise ConfigError('操作记录不存在')
        path = (self.directory / row[kind+'_path']).resolve()
        if not path.is_relative_to(self.directory.resolve()) or not path.is_file():
            raise ConfigError('截图证据不存在')
        return path
