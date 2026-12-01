from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .errors import AttentionRequired, TaskError


class Store:
    def __init__(self, path: Path | str):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=10, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=10000")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS runs (
                account TEXT NOT NULL, game TEXT NOT NULL, task TEXT NOT NULL, window TEXT NOT NULL,
                status TEXT NOT NULL, attempts INTEGER NOT NULL, owner TEXT, lease REAL,
                updated REAL NOT NULL, error TEXT, PRIMARY KEY(account, game, task, window));
            CREATE TABLE IF NOT EXISTS locks (device TEXT PRIMARY KEY, owner TEXT NOT NULL, lease REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS actions (
                id INTEGER PRIMARY KEY, account TEXT NOT NULL, game TEXT NOT NULL, task TEXT NOT NULL,
                window TEXT NOT NULL, step TEXT NOT NULL, status TEXT NOT NULL,
                detail TEXT NOT NULL, updated REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS action_lookup ON actions(account, game, task, window, step, id);
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY, time REAL NOT NULL, account TEXT NOT NULL,
                game TEXT NOT NULL, task TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL);
        """)

    def close(self):
        self.db.close()

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def lock_device(self, device: str, owner: str, lease: int) -> bool:
        now = time.time()
        with self.transaction():
            row = self.db.execute("SELECT * FROM locks WHERE device=?", (device,)).fetchone()
            if row and row["lease"] > now and row["owner"] != owner:
                return False
            self.db.execute("INSERT OR REPLACE INTO locks VALUES(?,?,?)", (device, owner, now + lease))
        return True

    def heartbeat(self, device: str, owner: str, lease: int):
        now = time.time()
        with self.transaction():
            cur = self.db.execute("UPDATE locks SET lease=? WHERE device=? AND owner=? AND lease>?",
                                  (now + lease, device, owner, now))
            if cur.rowcount != 1:
                raise AttentionRequired("Device lease was lost; execution stopped")
            self.db.execute("UPDATE runs SET lease=? WHERE owner=? AND status='running' AND lease>?", (now + lease, owner, now))

    def unlock_device(self, device: str, owner: str):
        self.db.execute("DELETE FROM locks WHERE device=? AND owner=?", (device, owner))

    def claim(self, key: tuple[str, str, str, str], owner: str, lease: int, max_attempts: int) -> bool:
        now = time.time()
        with self.transaction():
            row = self.db.execute("SELECT * FROM runs WHERE account=? AND game=? AND task=? AND window=?", key).fetchone()
            if row:
                if row["status"] in {"complete", "attention"} or row["attempts"] >= max_attempts or (row["status"] == "running" and row["lease"] > now):
                    return False
                self.db.execute("UPDATE runs SET status='running', attempts=attempts+1, owner=?, lease=?, updated=?, error=NULL WHERE account=? AND game=? AND task=? AND window=?",
                                (owner, now + lease, now, *key))
            else:
                self.db.execute("INSERT INTO runs VALUES(?,?,?,?, 'running',1,?,?,?,NULL)", (*key, owner, now + lease, now))
        return True

    def finish(self, key, owner: str, status: str, error: str = ""):
        cur = self.db.execute("UPDATE runs SET status=?, updated=?, error=?, lease=NULL WHERE account=? AND game=? AND task=? AND window=? AND owner=? AND status='running' AND lease>?",
                              (status, time.time(), error, *key, owner, time.time()))
        if cur.rowcount != 1:
            raise AttentionRequired("Task lease was lost; status was not overwritten")

    def completed(self, key) -> bool:
        row = self.db.execute("SELECT status FROM runs WHERE account=? AND game=? AND task=? AND window=?", key).fetchone()
        return bool(row and row["status"] == "complete")

    def last_action(self, key, step: str):
        return self.db.execute("SELECT * FROM actions WHERE account=? AND game=? AND task=? AND window=? AND step=? ORDER BY id DESC LIMIT 1", (*key, step)).fetchone()

    def action_count(self, key) -> int:
        return self.db.execute("SELECT COUNT(*) FROM actions WHERE account=? AND game=? AND task=? AND window=?", key).fetchone()[0]

    def pending_actions(self, key):
        return self.db.execute("""SELECT * FROM actions WHERE account=? AND game=? AND task=? AND window=?
            AND status='pending' ORDER BY id""", key).fetchall()

    def supersede_action(self, action_id: int):
        self.db.execute("UPDATE actions SET status='superseded',updated=? WHERE id=? AND status='pending'",
                        (time.time(), action_id))

    def begin_action(self, key, step: str, detail: dict) -> int:
        # Commit intent BEFORE input. A crash after input leaves a pending record.
        cur = self.db.execute("INSERT INTO actions(account,game,task,window,step,status,detail,updated) VALUES(?,?,?,?,?,'pending',?,?)",
                              (*key, step, json.dumps(detail, ensure_ascii=False), time.time()))
        return cur.lastrowid

    def verify_action(self, action_id: int):
        self.db.execute("UPDATE actions SET status='verified',updated=? WHERE id=?", (time.time(), action_id))

    def event(self, account: str, game: str, task: str, kind: str, detail: dict):
        self.db.execute("INSERT INTO events(time,account,game,task,kind,detail) VALUES(?,?,?,?,?,?)",
                        (time.time(), account, game, task, kind, json.dumps(detail, ensure_ascii=False)))

    def status(self, account: str | None = None) -> list[dict]:
        if account:
            rows = self.db.execute("SELECT * FROM runs WHERE account=? ORDER BY updated DESC LIMIT 100", (account,))
        else:
            rows = self.db.execute("SELECT * FROM runs ORDER BY updated DESC LIMIT 100")
        return [dict(r) for r in rows]

    def retry_attention(self, key):
        # Explicit operator recovery preserves the journal. Unsafe input is still never replayed blindly.
        cur = self.db.execute("UPDATE runs SET status='failed',attempts=0,updated=? WHERE account=? AND game=? AND task=? AND window=? AND status='attention'", (time.time(), *key))
        if cur.rowcount != 1:
            raise TaskError("No matching attention task to retry")

    def unresolved(self, account: str, game: str, windows: dict[str, str]) -> list[dict]:
        rows = self.db.execute("SELECT * FROM runs WHERE account=? AND game=? AND status IN ('attention','running','failed','cancelled')", (account, game)).fetchall()
        result = []
        for row in rows:
            key = (account, game, row["task"], row["window"])
            pending = self.db.execute("SELECT 1 FROM actions WHERE account=? AND game=? AND task=? AND window=? AND status='pending' LIMIT 1", key).fetchone()
            if row["status"] == "attention" or pending and windows.get(row["task"]) != row["window"]:
                result.append(dict(row))
        return result

    def resolve(self, key, outcome: str, note: str):
        if outcome not in {"complete", "failed"} or not note.strip():
            raise TaskError("An outcome and an operator note are required")
        with self.transaction():
            row = self.db.execute("SELECT * FROM runs WHERE account=? AND game=? AND task=? AND window=?", key).fetchone()
            if not row or row["status"] == "running" and row["lease"] > time.time():
                raise TaskError("Task does not exist or has an active worker")
            self.db.execute("UPDATE runs SET status=?, attempts=0, lease=NULL, owner=NULL, updated=?, error=? WHERE account=? AND game=? AND task=? AND window=?", (outcome, time.time(), "Operator resolution: " + note, *key))
            self.db.execute("UPDATE actions SET status='resolved_by_operator',updated=? WHERE account=? AND game=? AND task=? AND window=? AND status='pending'", (time.time(), *key))
            self.event(key[0], key[1], key[2], "operator_resolution", {"window": key[3], "outcome": outcome, "note": note})
