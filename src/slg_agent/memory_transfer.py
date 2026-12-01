"""Transfer reusable experience and navigation between PlayOps installations."""
import hashlib
import json
import time
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .agent_memory import AgentMemory, MEMORY_CATEGORIES, agent_identity
from .agent_progress import normalized_label
from .errors import ConfigError

MAX_MEMORY_BYTES = 16 * 1024 * 1024
IMPORT_RUN = 'memory-import'
FORMAT = 'playops-game-memory'


class TransferRecord(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, strict=True)


class Game(TransferRecord):
    platform: Literal['android', 'ios', 'demo']
    package: str = Field(min_length=1, max_length=255, pattern=r'^[A-Za-z0-9_.-]+$')
    account: str = Field(min_length=1, max_length=128)
    game_name: str = Field(max_length=255)


class Fact(TransferRecord):
    subject: str = Field(min_length=1, max_length=500)
    relation: str = Field(min_length=1, max_length=500)
    value: str = Field(min_length=1, max_length=500)
    scope: str = Field(min_length=1, max_length=500)


class Experience(TransferRecord):
    category: str
    title: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=4000)
    fact: Fact | None = None


class Navigation(TransferRecord):
    source_screen: str = Field(min_length=1, max_length=120)
    target_screen: str = Field(min_length=1, max_length=120)
    source_hash: str = Field(pattern=r'^[0-9a-f]{16}$')
    width: int = Field(gt=0, le=16384)
    height: int = Field(gt=0, le=16384)
    point_x: float = Field(ge=0, le=1)
    point_y: float = Field(ge=0, le=1)
    label: str = Field(max_length=300)
    action_type: Literal['tap', 'swipe'] = 'tap'


class MemoryBundle(TransferRecord):
    format: Literal['playops-game-memory']
    version: Literal[1]
    game: Game
    experiences: list[Experience] = Field(max_length=10000)
    navigation: list[Navigation] = Field(max_length=10000)


def export_memory(memory):
    profile = memory.profile()
    try:
        game = Game(platform=profile.get('platform'), package=profile.get('package'),
                    account=profile.get('account'), game_name=profile.get('game_name') or '')
    except ValidationError as exc:
        raise ConfigError('游戏档案缺少有效的平台、包名或账号') from exc
    experiences = [dict(category=r['category'], title=r['title'], body=r['body'],
                        fact=json.loads(r['fact']) if r['fact'] else None)
                   for r in memory.db.execute('''SELECT d.category,d.title,d.body,f.fact
                       FROM documents d LEFT JOIN knowledge_facts f ON f.candidate_id=d.source_candidate
                       ORDER BY d.approved,d.id LIMIT 10001''')]
    navigation = []
    for row in memory.db.execute('''SELECT source_screen,target_screen,source_hash,width,height,
                                          point_x,point_y,action FROM navigation_memory
                                   WHERE json_extract(action,'$.type') IN ('tap','swipe') ORDER BY id LIMIT 10001'''):
        item = dict(row)
        action = json.loads(item.pop('action'))
        navigation.append(dict(item, label=str(action.get('label', ''))[:300], action_type=action['type']))
    try:
        bundle = MemoryBundle(format=FORMAT, version=1, game=game,
                              experiences=experiences, navigation=navigation)
        data = bundle.model_dump_json().encode()
    except ValidationError as exc:
        raise ConfigError('游戏记录超出记忆包格式限制') from exc
    if len(data) > MAX_MEMORY_BYTES:
        raise ConfigError('游戏记忆包超过 16 MiB')
    return data


def import_memory(agents_directory, data):
    if len(data) > MAX_MEMORY_BYTES:
        raise ConfigError('游戏记忆包超过 16 MiB')
    try:
        bundle = MemoryBundle.model_validate_json(data)
    except ValidationError as exc:
        raise ConfigError('游戏记忆包格式无效或版本不受支持') from exc
    if any(row.category not in MEMORY_CATEGORIES for row in bundle.experiences):
        raise ConfigError('游戏记忆包含无效的经验分类')

    game = bundle.game
    aid = agent_identity(game.platform, game.account, game.package)
    with AgentMemory(agents_directory / aid) as memory:
        db = memory.db
        db.execute('BEGIN IMMEDIATE')
        try:
            if not memory.profile():
                memory.set_profile(dict(id=aid, **game.model_dump()))
            experiences = sum(_import_experience(memory, row) for row in bundle.experiences)
            navigation = sum(_import_navigation(memory, row) for row in bundle.navigation)
            db.execute('COMMIT')
        except Exception:
            db.execute('ROLLBACK')
            raise
    return dict(agent=aid, game=game.model_dump(), experiences=experiences, navigation=navigation,
                skipped=len(bundle.experiences)+len(bundle.navigation)-experiences-navigation)


def _source_step(db, screen, action):
    # This reference preserves the schema without recording a locally observed action.
    return db.execute('''INSERT INTO steps(run_id,ts,screen,observation,action,outcome,before_path,after_path,retrieved_ids)
                         VALUES(?,0,?,'',?,'imported','','','[]')''',
                      (IMPORT_RUN, screen, json.dumps(action, ensure_ascii=False))).lastrowid


def _import_experience(memory, row):
    db = memory.db
    text_key = hashlib.sha256('\n'.join((row.category, row.title, row.body)).encode()).hexdigest()
    fact = json.dumps({k: normalized_label(v) for k, v in row.fact.model_dump().items()},
                      ensure_ascii=False) if row.fact else None
    fact_key = hashlib.sha256(fact.encode()).hexdigest() if fact else None
    if db.execute('SELECT 1 FROM deleted_knowledge WHERE fingerprint IN (?,?)', (text_key, fact_key)).fetchone():
        return False
    if fact_key and db.execute('SELECT 1 FROM knowledge_facts WHERE fact_key=?', (fact_key,)).fetchone():
        return False
    existing = db.execute('''SELECT c.id,f.fact_key FROM candidates c LEFT JOIN knowledge_facts f ON f.candidate_id=c.id
                             WHERE c.category=? AND c.title=? AND c.body=?''', (row.category, row.title, row.body)).fetchall()
    if any(not item['fact_key'] or not fact_key for item in existing):
        return False
    step = _source_step(db, '', {})
    cid = uuid.uuid4().hex
    db.execute('''INSERT INTO candidates(id,fingerprint,title,body,source_step,created,category)
                  VALUES(?,?,?,?,?,?,?)''', (cid, fact_key if existing else text_key, row.title, row.body,
                                             step, time.time(), row.category))
    if fact_key:
        db.execute('INSERT INTO knowledge_facts VALUES(?,?,?)', (fact_key, cid, fact))
    memory._index_knowledge(db.execute('SELECT * FROM candidates WHERE id=?', (cid,)).fetchone())
    return True


def _import_navigation(memory, row):
    identity = (row.source_screen, row.target_screen, row.source_hash, row.width, row.height, row.point_x, row.point_y)
    if memory.db.execute('''SELECT 1 FROM navigation_memory WHERE source_screen=? AND target_screen=? AND source_hash=?
                            AND width=? AND height=? AND point_x=? AND point_y=? AND json_extract(action,'$.type')=?''',
                         (*identity, row.action_type)).fetchone():
        return False
    action = dict(type=row.action_type, label=row.label)
    step = _source_step(memory.db, row.source_screen, action)
    memory.record_navigation(step, *identity[:5], action, *identity[5:], '', '')
    return True
