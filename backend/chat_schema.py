"""Versioned v1.2 chat storage with explicit 1201 compatibility validation."""

VERSION = 1204

# References include session_id so a run cannot attach another session's messages.
SCHEMA = """
CREATE TABLE chat_sessions (
    id TEXT PRIMARY KEY NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('portfolio','security','temporary')),
    security_key TEXT,
    title TEXT NOT NULL,
    model_profile_id TEXT,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','archived')),
    revision INTEGER NOT NULL DEFAULT 1 CHECK(revision > 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK((kind = 'security' AND security_key IS NOT NULL AND length(security_key) > 0)
       OR (kind != 'security' AND security_key IS NULL))
);
CREATE INDEX chat_sessions_updated ON chat_sessions(status, updated_at);
CREATE TABLE chat_messages (
    id TEXT PRIMARY KEY NOT NULL,
    session_id TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('user','assistant','tool')),
    body TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','completed','failed','interrupted','cancelled')),
    actual_model TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(id, session_id)
);
CREATE INDEX chat_messages_session ON chat_messages(session_id, created_at, id);
CREATE TABLE chat_runs (
    id TEXT PRIMARY KEY NOT NULL,
    session_id TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    request_id TEXT NOT NULL,
    user_message_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','planning','executing','answering','completed','failed','interrupted','cancelled')),
    input_version TEXT NOT NULL,
    model_profile_id TEXT NOT NULL,
    model_revision TEXT NOT NULL,
    cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancel_requested IN (0,1)),
    error TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    parent_message_id TEXT,
    UNIQUE(session_id, request_id),
    UNIQUE(id, session_id),
    FOREIGN KEY(user_message_id, session_id) REFERENCES chat_messages(id, session_id) ON DELETE CASCADE,
    FOREIGN KEY(parent_message_id, session_id) REFERENCES chat_messages(id, session_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX chat_runs_serial ON chat_runs(session_id)
    WHERE status IN ('queued','planning','executing','answering');
CREATE TABLE chat_tool_calls (
    id TEXT PRIMARY KEY NOT NULL,
    session_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 1 AND 6),
    plan_round INTEGER NOT NULL CHECK(plan_round IN (1,2)),
    tool_name TEXT NOT NULL,
    tool_version INTEGER NOT NULL CHECK(tool_version > 0),
    permission TEXT NOT NULL CHECK(permission IN ('read','compute','write')),
    arguments_summary TEXT NOT NULL,
    result_summary TEXT,
    evidence_ids TEXT NOT NULL DEFAULT '[]',
    input_version TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed','interrupted','cancelled')),
    created_at TEXT NOT NULL,
    finished_at TEXT,
    UNIQUE(run_id, ordinal),
    FOREIGN KEY(run_id, session_id) REFERENCES chat_runs(id, session_id) ON DELETE CASCADE
);
CREATE TABLE chat_memories (
    id TEXT PRIMARY KEY NOT NULL,
    session_id TEXT NOT NULL,
    source_message_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('preference','decision','follow_up','summary')),
    body TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','confirmed','invalidated')),
    created_at TEXT NOT NULL,
    expires_at TEXT,
    invalidation_reason TEXT,
    FOREIGN KEY(session_id) REFERENCES chat_sessions(id) ON DELETE CASCADE,
    FOREIGN KEY(source_message_id, session_id) REFERENCES chat_messages(id, session_id) ON DELETE CASCADE
);
CREATE INDEX chat_memories_session ON chat_memories(session_id, status);
CREATE TABLE chat_confirmations (
    token TEXT PRIMARY KEY NOT NULL,
    session_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    tool_version INTEGER NOT NULL CHECK(tool_version > 0),
    target_key TEXT NOT NULL,
    old_value TEXT NOT NULL,
    new_value TEXT NOT NULL,
    input_version TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','applied','rejected','expired','invalidated')),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    resolved_at TEXT,
    result_summary TEXT,
    FOREIGN KEY(run_id, session_id) REFERENCES chat_runs(id, session_id) ON DELETE CASCADE
);
CREATE INDEX chat_confirmations_pending ON chat_confirmations(session_id, status, expires_at);
"""

SCHEMA_1201 = SCHEMA
SCHEMA = SCHEMA.replace("ordinal BETWEEN 1 AND 6", "ordinal BETWEEN 1 AND 24").replace("plan_round IN (1,2)", "plan_round BETWEEN 1 AND 5")
SCHEMA_1202 = SCHEMA
UPGRADE_1203 = """
ALTER TABLE chat_runs ADD COLUMN retry_of TEXT REFERENCES chat_runs(id) ON DELETE SET NULL;
ALTER TABLE chat_runs ADD COLUMN request_context TEXT NOT NULL DEFAULT '{}';
DROP INDEX chat_memories_session;
ALTER TABLE chat_memories RENAME TO old_chat_memories;
CREATE TABLE chat_memories (
    id TEXT PRIMARY KEY NOT NULL,
    session_id TEXT REFERENCES chat_sessions(id) ON DELETE CASCADE,
    scope TEXT NOT NULL CHECK(scope IN ('global','session')),
    source_session_id TEXT,
    source_message_id TEXT,
    kind TEXT NOT NULL CHECK(kind IN ('preference','decision','follow_up','summary')),
    body TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','confirmed','invalidated')),
    created_at TEXT NOT NULL,
    expires_at TEXT,
    invalidation_reason TEXT,
    CHECK((scope='global' AND session_id IS NULL) OR (scope='session' AND session_id IS NOT NULL)),
    CHECK(source_message_id IS NULL OR source_session_id IS NOT NULL),
    FOREIGN KEY(source_message_id,source_session_id) REFERENCES chat_messages(id,session_id) ON DELETE SET NULL
);
CREATE INDEX chat_memories_session ON chat_memories(scope,session_id,status);
INSERT INTO chat_memories(id,session_id,scope,source_session_id,source_message_id,kind,body,status,created_at,expires_at,invalidation_reason)
    SELECT id,session_id,'session',session_id,source_message_id,kind,body,status,created_at,expires_at,invalidation_reason FROM old_chat_memories;
DROP TABLE old_chat_memories;
CREATE TABLE chat_task_links (
    session_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','completed','failed','cancelled','interrupted')),
    result_summary TEXT,
    notified INTEGER NOT NULL DEFAULT 0 CHECK(notified IN (0,1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(session_id,task_id),
    FOREIGN KEY(run_id,session_id) REFERENCES chat_runs(id,session_id) ON DELETE CASCADE
);
"""
SCHEMA = SCHEMA_1202 + UPGRADE_1203
SCHEMA_1203 = SCHEMA
from chat_index import DDL as UPGRADE_1204
SCHEMA += UPGRADE_1204


def validate(connection, version=VERSION):
    """Check the entire candidate DDL, including indexes and foreign keys."""
    import sqlite3
    from contextlib import closing
    from storage_schema import validate as validate_legacy

    validate_legacy(connection, expected_version=version)
    with closing(sqlite3.connect(':memory:')) as expected:
        expected.executescript({1201:SCHEMA_1201,1202:SCHEMA_1202,1203:SCHEMA_1203,1204:SCHEMA}[version])
        objects = expected.execute(
            "SELECT type,name,sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY name"
        ).fetchall()
    for kind, name, sql in objects:
        actual = connection.execute(
            'SELECT sql FROM sqlite_master WHERE type=? AND name=?', (kind, name)
        ).fetchone()
        if not actual or actual[0] != sql:
            raise ValueError('对话存储结构不完整：' + name)
    if connection.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('对话存储引用无效')
