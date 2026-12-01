"""Shared schema and lexical normalization helpers for assistant memory and progress."""
from __future__ import annotations

import re
import unicodedata

MEMORY_CATEGORIES = {
    "device": "机型",
    "troubleshooting": "故障排除",
    "operation_guide": "操作指南",
    "walkthrough": "攻略",
    "captcha": "反作弊验证码",
}

CAPTURE_TASK_CATEGORIES = frozenset({"导航准备", "导航路线"})

PROGRESS_SCHEMA = """
CREATE TABLE IF NOT EXISTS assistant_tasks (
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL, title TEXT NOT NULL, category TEXT NOT NULL,
 summary TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, started REAL NOT NULL,
 updated REAL NOT NULL, finished REAL, completion_step INTEGER,
 lookup TEXT NOT NULL DEFAULT '{}', searched REAL);
CREATE INDEX IF NOT EXISTS assistant_tasks_run ON assistant_tasks(run_id,started);
CREATE TABLE IF NOT EXISTS exploration_attempts (
 task_id TEXT PRIMARY KEY REFERENCES assistant_tasks(id), objective_id TEXT NOT NULL,
 identity TEXT NOT NULL, selection_step INTEGER REFERENCES steps(id),
 retry_condition TEXT NOT NULL DEFAULT '', result_frame_sha TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS exploration_objective ON exploration_attempts(objective_id);
CREATE TABLE IF NOT EXISTS exploration_legacy_tasks (
 task_id TEXT PRIMARY KEY REFERENCES assistant_tasks(id), objective_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS task_operations (
 step_id INTEGER PRIMARY KEY REFERENCES steps(id), task_id TEXT NOT NULL,
 finished REAL);
CREATE INDEX IF NOT EXISTS task_operations_task ON task_operations(task_id,step_id);
CREATE TABLE IF NOT EXISTS progress_reports (
 id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, created REAL NOT NULL,
 report TEXT NOT NULL, error TEXT NOT NULL DEFAULT '', through_step INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS experience_scripts (
 id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, title TEXT NOT NULL,
 summary TEXT NOT NULL, source_run TEXT NOT NULL, source_task TEXT NOT NULL,
 steps TEXT NOT NULL, created REAL NOT NULL, uses INTEGER NOT NULL DEFAULT 0,
 successes INTEGER NOT NULL DEFAULT 0, failures INTEGER NOT NULL DEFAULT 0,
 enabled INTEGER NOT NULL DEFAULT 1);
"""


def search_tokens(text: str) -> list[str]:
    """Explicit CJK bigrams let SQLite FTS5 retrieve Chinese without an external model."""
    tokens = re.findall(r"[a-z0-9_]+", text.lower())
    for segment in re.findall(r"[\u3400-\u9fff]+", text):
        tokens.extend(segment[i : i + 2] for i in range(len(segment) - 1))
        if len(segment) == 1:
            tokens.append(segment)
    return list(dict.fromkeys(tokens))[:256]


def normalized_label(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())
