from __future__ import annotations

import json
import hmac
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Iterator


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    phone TEXT UNIQUE,
    email_verified INTEGER NOT NULL DEFAULT 0,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expiry ON sessions(expires_at);

CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    is_personal INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspace_members (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('owner', 'admin', 'editor', 'viewer')),
    created_at TEXT NOT NULL,
    PRIMARY KEY (workspace_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_members_user ON workspace_members(user_id);

CREATE TABLE IF NOT EXISTS workspace_invitations (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin', 'editor', 'viewer')),
    invited_by TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TEXT NOT NULL,
    accepted_at TEXT,
    revoked_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_workspace_invitations_workspace
    ON workspace_invitations(workspace_id, created_at);
CREATE INDEX IF NOT EXISTS idx_workspace_invitations_email
    ON workspace_invitations(email, accepted_at);

CREATE TABLE IF NOT EXISTS knowledge_bases (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    access_mode TEXT NOT NULL DEFAULT 'workspace' CHECK(access_mode IN ('workspace', 'restricted')),
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kbs_workspace ON knowledge_bases(workspace_id);

CREATE TABLE IF NOT EXISTS knowledge_base_members (
    kb_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('editor', 'viewer')),
    created_at TEXT NOT NULL,
    PRIMARY KEY (kb_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_kb_members_user ON knowledge_base_members(user_id);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    kb_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    ext TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    storage_path TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT NOT NULL DEFAULT '',
    unit_count INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    version_number INTEGER NOT NULL DEFAULT 1,
    previous_version_id TEXT,
    is_current INTEGER NOT NULL DEFAULT 0,
    logical_key TEXT NOT NULL DEFAULT '',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    category TEXT NOT NULL DEFAULT '未分类',
    tags_json TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    topic_key TEXT NOT NULL DEFAULT '',
    topic_id TEXT,
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_documents_kb ON documents(kb_id);
CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents(kb_id, sha256);

CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    kb_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    location TEXT NOT NULL,
    page_number INTEGER,
    slide_number INTEGER,
    sheet_name TEXT,
    heading_path TEXT NOT NULL DEFAULT '',
    chunk_kind TEXT NOT NULL DEFAULT 'text',
    chunk_strategy TEXT NOT NULL DEFAULT 'legacy',
    chunk_config_hash TEXT NOT NULL DEFAULT '',
    parent_text TEXT NOT NULL DEFAULT '',
    search_tokens TEXT NOT NULL,
    embedding TEXT NOT NULL DEFAULT '[]',
    embedding_source TEXT NOT NULL DEFAULT 'local_hash_v1',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_kb ON chunks(kb_id);
CREATE INDEX IF NOT EXISTS idx_chunks_document ON chunks(document_id);

CREATE TABLE IF NOT EXISTS audit_events (
    id TEXT PRIMARY KEY,
    user_id TEXT,
    workspace_id TEXT,
    action TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_events(user_id, created_at);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued', 'running', 'succeeded', 'failed')),
    payload_json TEXT NOT NULL,
    result_json TEXT NOT NULL DEFAULT '{}',
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, created_at);
CREATE INDEX IF NOT EXISTS idx_jobs_user ON jobs(user_id, created_at);

CREATE TABLE IF NOT EXISTS topics (
    id TEXT PRIMARY KEY,
    kb_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    topic_key TEXT NOT NULL,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    conflicts_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(kb_id, topic_key)
);
CREATE INDEX IF NOT EXISTS idx_topics_kb ON topics(kb_id, updated_at);

CREATE TABLE IF NOT EXISTS topic_documents (
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (topic_id, document_id)
);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    kb_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'strict',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conversations_user_kb
    ON conversations(user_id, kb_id, updated_at);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    generated_by TEXT,
    model TEXT,
    warning TEXT NOT NULL DEFAULT '',
    citations_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conversation
    ON messages(conversation_id, created_at);

CREATE TABLE IF NOT EXISTS auth_tokens (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose TEXT NOT NULL CHECK(purpose IN ('verify_email', 'reset_password')),
    token_hash TEXT NOT NULL UNIQUE,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_auth_tokens_user
    ON auth_tokens(user_id, purpose, created_at);

CREATE TABLE IF NOT EXISTS phone_codes (
    id TEXT PRIMARY KEY,
    phone TEXT NOT NULL,
    code_hash TEXT NOT NULL,
    purpose TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_phone_codes_phone
    ON phone_codes(phone, created_at);

CREATE TABLE IF NOT EXISTS collab_pages (
    id TEXT PRIMARY KEY,
    kb_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    created_by TEXT NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_collab_pages_kb ON collab_pages(kb_id, updated_at);

CREATE TABLE IF NOT EXISTS collab_updates (
    id TEXT PRIMARY KEY,
    page_id TEXT NOT NULL REFERENCES collab_pages(id) ON DELETE CASCADE,
    user_id TEXT,
    update_data TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_collab_updates_page
    ON collab_updates(page_id, created_at);

CREATE TABLE IF NOT EXISTS collab_comments (
    id TEXT PRIMARY KEY,
    page_id TEXT NOT NULL REFERENCES collab_pages(id) ON DELETE CASCADE,
    parent_id TEXT,
    user_id TEXT,
    author_email TEXT NOT NULL,
    body TEXT NOT NULL,
    resolved_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_collab_comments_page
    ON collab_comments(page_id, created_at);

CREATE TABLE IF NOT EXISTS notes (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    source_message_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notes_user ON notes(user_id, created_at);

CREATE TABLE IF NOT EXISTS collab_versions (
    id TEXT PRIMARY KEY,
    page_id TEXT NOT NULL REFERENCES collab_pages(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    content TEXT NOT NULL,
    created_by TEXT,
    author_email TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_collab_versions_page
    ON collab_versions(page_id, created_at);

CREATE TABLE IF NOT EXISTS collab_knowledge_items (
    id TEXT PRIMARY KEY,
    page_id TEXT NOT NULL REFERENCES collab_pages(id) ON DELETE CASCADE,
    source_kb_id TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type IN ('document', 'topic')),
    source_id TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_by TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(page_id, source_type, source_id)
);
CREATE INDEX IF NOT EXISTS idx_collab_knowledge_page
    ON collab_knowledge_items(page_id, created_at);

CREATE TABLE IF NOT EXISTS workspace_model_configs (
    workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    llm_base_url TEXT NOT NULL DEFAULT '',
    llm_model TEXT NOT NULL DEFAULT '',
    llm_api_key_encrypted TEXT NOT NULL DEFAULT '',
    embedding_base_url TEXT NOT NULL DEFAULT '',
    embedding_model TEXT NOT NULL DEFAULT '',
    embedding_api_key_encrypted TEXT NOT NULL DEFAULT '',
    updated_by TEXT REFERENCES users(id),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspace_quotas (
    workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
    monthly_questions INTEGER NOT NULL DEFAULT 0,
    storage_bytes INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

-- V1.2 数据飞轮：反馈、埋点、badcase、prompt 版本
CREATE TABLE IF NOT EXISTS message_feedback (
    id TEXT PRIMARY KEY,
    message_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    kb_id TEXT NOT NULL,
    rating TEXT NOT NULL CHECK(rating IN ('up', 'down')),
    reasons_json TEXT NOT NULL DEFAULT '[]',
    comment TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(message_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_feedback_message ON message_feedback(message_id);
CREATE INDEX IF NOT EXISTS idx_feedback_user ON message_feedback(user_id, created_at);

CREATE TABLE IF NOT EXISTS qa_queries (
    id TEXT PRIMARY KEY,
    message_id TEXT,
    user_id TEXT NOT NULL,
    kb_id TEXT NOT NULL,
    workspace_id TEXT NOT NULL,
    question_hash TEXT NOT NULL DEFAULT '',
    generated_by TEXT NOT NULL DEFAULT '',
    model TEXT,
    prompt_version TEXT NOT NULL DEFAULT '',
    citation_count INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    finish_reason TEXT NOT NULL DEFAULT '',
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    error_type TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_qa_queries_user ON qa_queries(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_qa_queries_kb ON qa_queries(kb_id, created_at);

CREATE TABLE IF NOT EXISTS qa_events (
    id TEXT PRIMARY KEY,
    query_id TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK(event_type IN ('citation_open', 'save_note', 'regenerate')),
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_qa_events_query ON qa_events(query_id, event_type);

CREATE TABLE IF NOT EXISTS badcase_queue (
    id TEXT PRIMARY KEY,
    feedback_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    error_type TEXT NOT NULL DEFAULT '',
    severity TEXT NOT NULL DEFAULT 'P2' CHECK(severity IN ('P0', 'P1', 'P2')),
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'triaged', 'fixed', 'regressed')),
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_badcase_status ON badcase_queue(status, created_at);

CREATE TABLE IF NOT EXISTS prompt_registry (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    content TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'archived' CHECK(status IN ('active', 'canary', 'archived')),
    created_by TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(name, version)
);
CREATE INDEX IF NOT EXISTS idx_prompt_status ON prompt_registry(status);
"""


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def new_id() -> str:
    return str(uuid.uuid4())


class AccountDeletionBlocked(Exception):
    pass


def translate_postgres_sql(sql: str) -> str:
    translated = sql.replace("?", "%s")
    translated = translated.replace("BEGIN IMMEDIATE", "BEGIN")
    translated = translated.replace(
        "GROUP_CONCAT(c.text, '\n')",
        "string_agg(c.text, E'\\n')",
    )
    translated = translated.replace(
        "CASE WHEN %s THEN",
        "CASE WHEN %s::boolean THEN",
    )
    if translated.lstrip().upper().startswith("INSERT OR IGNORE INTO"):
        translated = translated.replace("INSERT OR IGNORE INTO", "INSERT INTO", 1)
        translated = translated.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
    return translated


class PostgresConnection:
    def __init__(self, connection):
        self.raw = connection

    def execute(self, sql: str, params=()):
        return self.raw.execute(translate_postgres_sql(sql), params)

    def executemany(self, sql: str, params_seq):
        cursor = self.raw.cursor()
        cursor.executemany(translate_postgres_sql(sql), params_seq)
        return cursor

    def executescript(self, script: str):
        cursor = self.raw.cursor()
        cursor.execute(script, prepare=False)
        cursor.close()

    def commit(self):
        self.raw.commit()

    def close(self):
        self.raw.close()


class Database:
    def __init__(self, path: Path | str):
        self.database_url = str(path)
        self.is_postgres = self.database_url.startswith(
            ("postgresql://", "postgres://")
        )
        self.path = None if self.is_postgres else Path(path)
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connect(self) -> Iterator[Any]:
        if self.is_postgres:
            import psycopg
            from psycopg.rows import dict_row

            raw = psycopg.connect(self.database_url, row_factory=dict_row)
            connection = PostgresConnection(raw)
            try:
                yield connection
            finally:
                connection.close()
        else:
            connection = sqlite3.connect(self.path, timeout=20)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA journal_mode = WAL")
            try:
                yield connection
            finally:
                connection.close()

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            if not self.is_postgres:
                self._migrate_documents(conn)
                self._migrate_chunks(conn)
                self._migrate_knowledge_bases(conn)
                self._migrate_audit_events(conn)
                self._migrate_users(conn)
                self._migrate_collab_comments(conn)
            else:
                conn.execute(
                    "ALTER TABLE collab_comments "
                    "ADD COLUMN IF NOT EXISTS parent_id TEXT"
                )
                conn.execute(
                    "ALTER TABLE chunks ADD COLUMN IF NOT EXISTS "
                    "heading_path TEXT NOT NULL DEFAULT ''"
                )
                conn.execute(
                    "ALTER TABLE chunks ADD COLUMN IF NOT EXISTS "
                    "chunk_kind TEXT NOT NULL DEFAULT 'text'"
                )
                conn.execute(
                    "ALTER TABLE chunks ADD COLUMN IF NOT EXISTS "
                    "chunk_strategy TEXT NOT NULL DEFAULT 'legacy'"
                )
                conn.execute(
                    "ALTER TABLE chunks ADD COLUMN IF NOT EXISTS "
                    "chunk_config_hash TEXT NOT NULL DEFAULT ''"
                )
                conn.execute(
                    "ALTER TABLE chunks ADD COLUMN IF NOT EXISTS "
                    "parent_text TEXT NOT NULL DEFAULT ''"
                )
            conn.commit()

    def ping(self) -> bool:
        try:
            with self.connect() as conn:
                row = conn.execute("SELECT 1 AS value").fetchone()
            return bool(row and row["value"] == 1)
        except Exception:
            return False

    @staticmethod
    def _migrate_documents(conn: sqlite3.Connection) -> None:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(documents)").fetchall()}
        migrations = {
            "version_number": "ALTER TABLE documents ADD COLUMN version_number INTEGER NOT NULL DEFAULT 1",
            "previous_version_id": "ALTER TABLE documents ADD COLUMN previous_version_id TEXT",
            "is_current": "ALTER TABLE documents ADD COLUMN is_current INTEGER NOT NULL DEFAULT 0",
            "logical_key": "ALTER TABLE documents ADD COLUMN logical_key TEXT NOT NULL DEFAULT ''",
            "warnings_json": "ALTER TABLE documents ADD COLUMN warnings_json TEXT NOT NULL DEFAULT '[]'",
            "category": "ALTER TABLE documents ADD COLUMN category TEXT NOT NULL DEFAULT '未分类'",
            "tags_json": "ALTER TABLE documents ADD COLUMN tags_json TEXT NOT NULL DEFAULT '[]'",
            "summary": "ALTER TABLE documents ADD COLUMN summary TEXT NOT NULL DEFAULT ''",
            "topic_key": "ALTER TABLE documents ADD COLUMN topic_key TEXT NOT NULL DEFAULT ''",
            "topic_id": "ALTER TABLE documents ADD COLUMN topic_id TEXT",
        }
        for column, statement in migrations.items():
            if column not in columns:
                conn.execute(statement)
        conn.execute(
            "UPDATE documents SET logical_key = lower(trim(name)) WHERE logical_key = ''"
        )
        conn.execute(
            "UPDATE documents SET is_current = 1 "
            "WHERE status = 'ready' AND id IN ("
            "  SELECT id FROM ("
            "    SELECT id, ROW_NUMBER() OVER ("
            "      PARTITION BY kb_id, lower(trim(name)) ORDER BY created_at DESC"
            "    ) AS row_number FROM documents WHERE status = 'ready'"
            "  ) WHERE row_number = 1"
            ")"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_current "
            "ON documents(kb_id, logical_key, is_current)"
        )

    @staticmethod
    def _migrate_chunks(conn: sqlite3.Connection) -> None:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(chunks)").fetchall()}
        if "heading_path" not in columns:
            conn.execute(
                "ALTER TABLE chunks ADD COLUMN heading_path TEXT NOT NULL DEFAULT ''"
            )
        if "chunk_kind" not in columns:
            conn.execute(
                "ALTER TABLE chunks ADD COLUMN chunk_kind TEXT NOT NULL DEFAULT 'text'"
            )
        if "chunk_strategy" not in columns:
            conn.execute(
                "ALTER TABLE chunks ADD COLUMN chunk_strategy TEXT NOT NULL DEFAULT 'legacy'"
            )
        if "chunk_config_hash" not in columns:
            conn.execute(
                "ALTER TABLE chunks ADD COLUMN chunk_config_hash TEXT NOT NULL DEFAULT ''"
            )
        if "parent_text" not in columns:
            conn.execute(
                "ALTER TABLE chunks ADD COLUMN parent_text TEXT NOT NULL DEFAULT ''"
            )
        if "embedding" not in columns:
            conn.execute("ALTER TABLE chunks ADD COLUMN embedding TEXT NOT NULL DEFAULT '[]'")
        if "embedding_source" not in columns:
            conn.execute(
                "ALTER TABLE chunks ADD COLUMN embedding_source TEXT NOT NULL DEFAULT 'local_hash_v1'"
            )

    @staticmethod
    def _migrate_knowledge_bases(conn: sqlite3.Connection) -> None:
        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(knowledge_bases)").fetchall()
        }
        if "access_mode" not in columns:
            conn.execute(
                "ALTER TABLE knowledge_bases ADD COLUMN access_mode TEXT NOT NULL DEFAULT 'workspace'"
            )
        topic_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(topics)").fetchall()
        }
        if "conflicts_json" not in topic_columns:
            conn.execute(
                "ALTER TABLE topics ADD COLUMN conflicts_json TEXT NOT NULL DEFAULT '[]'"
            )

    @staticmethod
    def _migrate_audit_events(conn: sqlite3.Connection) -> None:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(audit_events)").fetchall()}
        if "workspace_id" not in columns:
            conn.execute("ALTER TABLE audit_events ADD COLUMN workspace_id TEXT")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_audit_workspace "
            "ON audit_events(workspace_id, created_at)"
        )

    @staticmethod
    def _migrate_users(conn: sqlite3.Connection) -> None:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "email_verified" not in columns:
            conn.execute(
                "ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0"
            )
            conn.execute("UPDATE users SET email_verified = 1")

    @staticmethod
    def _migrate_collab_comments(conn: sqlite3.Connection) -> None:
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(collab_comments)").fetchall()
        }
        if "parent_id" not in columns:
            conn.execute("ALTER TABLE collab_comments ADD COLUMN parent_id TEXT")

    def create_user_with_defaults(
        self,
        *,
        email: str,
        password_hash: str,
    ) -> dict[str, Any]:
        user_id = new_id()
        workspace_id = new_id()
        kb_id = new_id()
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO users(id, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                (user_id, email, password_hash, timestamp),
            )
            conn.execute(
                "INSERT INTO workspaces(id, name, owner_id, is_personal, created_at) VALUES (?, ?, ?, 1, ?)",
                (workspace_id, "个人工作区", user_id, timestamp),
            )
            conn.execute(
                "INSERT INTO workspace_members(workspace_id, user_id, role, created_at) VALUES (?, ?, 'owner', ?)",
                (workspace_id, user_id, timestamp),
            )
            conn.execute(
                "INSERT INTO knowledge_bases(id, workspace_id, name, description, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (kb_id, workspace_id, "我的知识库", "上传资料后即可检索和提问", user_id, timestamp),
            )
            conn.commit()
        return {
            "id": user_id,
            "email": email,
            "workspace_id": workspace_id,
            "kb_id": kb_id,
        }

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        return dict(row) if row else None

    def get_user_by_phone(self, phone: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE phone = ?", (phone,)).fetchone()
        return dict(row) if row else None

    def create_phone_user(self, *, phone: str, email_placeholder: str) -> dict[str, Any]:
        user = self.create_user_with_defaults(
            email=email_placeholder,
            password_hash="phone-only-account",
        )
        with self.connect() as conn:
            conn.execute(
                "UPDATE users SET phone = ?, email_verified = 1 WHERE id = ?",
                (phone, user["id"]),
            )
            conn.commit()
        return self.get_user_by_phone(phone) or {}

    def mark_email_verified(self, user_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE users SET email_verified = 1 WHERE id = ?",
                (user_id,),
            )
            conn.execute(
                "UPDATE auth_tokens SET used_at = ? "
                "WHERE user_id = ? AND purpose = 'verify_email' AND used_at IS NULL",
                (now_iso(), user_id),
            )
            conn.commit()

    def update_password(self, user_id: str, password_hash: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (password_hash, user_id),
            )
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            conn.commit()

    def create_auth_token(
        self,
        *,
        user_id: str,
        purpose: str,
        token_hash: str,
        expires_at: str,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE auth_tokens SET used_at = ? "
                "WHERE user_id = ? AND purpose = ? AND used_at IS NULL",
                (now_iso(), user_id, purpose),
            )
            conn.execute(
                "INSERT INTO auth_tokens(id, user_id, purpose, token_hash, expires_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (new_id(), user_id, purpose, token_hash, expires_at, now_iso()),
            )
            conn.commit()

    def consume_auth_token(self, token_hash: str, purpose: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM auth_tokens WHERE token_hash = ? AND purpose = ? "
                "AND used_at IS NULL AND expires_at > ?",
                (token_hash, purpose, now_iso()),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE auth_tokens SET used_at = ? WHERE id = ?",
                (now_iso(), row["id"]),
            )
            conn.commit()
        return dict(row)

    def create_phone_code(
        self,
        *,
        phone: str,
        code_hash: str,
        purpose: str,
        expires_at: str,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE phone_codes SET used_at = ? "
                "WHERE phone = ? AND purpose = ? AND used_at IS NULL",
                (now_iso(), phone, purpose),
            )
            conn.execute(
                "INSERT INTO phone_codes(id, phone, code_hash, purpose, expires_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (new_id(), phone, code_hash, purpose, expires_at, now_iso()),
            )
            conn.commit()

    def consume_phone_code(self, *, phone: str, code_hash: str, purpose: str) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM phone_codes WHERE phone = ? AND purpose = ? "
                "AND used_at IS NULL AND expires_at > ? ORDER BY created_at DESC LIMIT 1",
                (phone, purpose, now_iso()),
            ).fetchone()
            if not row or row["attempts"] >= 5:
                return False
            conn.execute(
                "UPDATE phone_codes SET attempts = attempts + 1 WHERE id = ?",
                (row["id"],),
            )
            if not hmac.compare_digest(row["code_hash"], code_hash):
                conn.commit()
                return False
            conn.execute(
                "UPDATE phone_codes SET used_at = ? WHERE id = ?",
                (now_iso(), row["id"]),
            )
            conn.commit()
            return True

    def create_session(self, *, token_hash: str, user_id: str, expires_at: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO sessions(token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                (token_hash, user_id, now_iso(), expires_at),
            )
            conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now_iso(),))
            conn.commit()

    def get_user_for_session(self, token_hash: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.token_hash = ? AND s.expires_at > ?",
                (token_hash, now_iso()),
            ).fetchone()
        return dict(row) if row else None

    def delete_session(self, token_hash: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
            conn.commit()

    def list_workspaces(self, user_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT w.*, m.role FROM workspaces w "
                "JOIN workspace_members m ON m.workspace_id = w.id "
                "WHERE m.user_id = ? ORDER BY w.is_personal DESC, w.created_at ASC",
                (user_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def create_workspace(self, *, owner_id: str, name: str) -> dict[str, Any]:
        workspace_id = new_id()
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO workspaces(id, name, owner_id, is_personal, created_at) "
                "VALUES (?, ?, ?, 0, ?)",
                (workspace_id, name, owner_id, timestamp),
            )
            conn.execute(
                "INSERT INTO workspace_members(workspace_id, user_id, role, created_at) "
                "VALUES (?, ?, 'owner', ?)",
                (workspace_id, owner_id, timestamp),
            )
            conn.commit()
        return {
            "id": workspace_id,
            "name": name,
            "owner_id": owner_id,
            "is_personal": 0,
            "role": "owner",
            "created_at": timestamp,
        }

    def get_workspace_membership(self, workspace_id: str, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT w.*, m.role FROM workspaces w "
                "JOIN workspace_members m ON m.workspace_id = w.id "
                "WHERE w.id = ? AND m.user_id = ?",
                (workspace_id, user_id),
            ).fetchone()
        return dict(row) if row else None

    def list_workspace_members(self, workspace_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT m.user_id, m.role, m.created_at, u.email, u.phone "
                "FROM workspace_members m JOIN users u ON u.id = m.user_id "
                "WHERE m.workspace_id = ? "
                "ORDER BY CASE m.role "
                "WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 "
                "WHEN 'editor' THEN 2 ELSE 3 END, m.created_at",
                (workspace_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def add_workspace_member(
        self,
        *,
        workspace_id: str,
        user_id: str,
        role: str,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO workspace_members(workspace_id, user_id, role, created_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(workspace_id, user_id) DO UPDATE SET role = excluded.role",
                (workspace_id, user_id, role, now_iso()),
            )
            conn.commit()

    def create_workspace_invitation(
        self,
        *,
        workspace_id: str,
        email: str,
        role: str,
        invited_by: str,
        token_hash: str,
        expires_at: str,
    ) -> dict[str, Any]:
        invitation_id = new_id()
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute(
                "UPDATE workspace_invitations SET revoked_at = ? "
                "WHERE workspace_id = ? AND email = ? "
                "AND accepted_at IS NULL AND revoked_at IS NULL",
                (timestamp, workspace_id, email),
            )
            conn.execute(
                "INSERT INTO workspace_invitations("
                "id, workspace_id, email, role, invited_by, token_hash, "
                "expires_at, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    invitation_id,
                    workspace_id,
                    email,
                    role,
                    invited_by,
                    token_hash,
                    expires_at,
                    timestamp,
                ),
            )
            conn.commit()
        return self.get_workspace_invitation(invitation_id) or {}

    def get_workspace_invitation(self, invitation_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT i.*, w.name AS workspace_name "
                "FROM workspace_invitations i "
                "JOIN workspaces w ON w.id = i.workspace_id "
                "WHERE i.id = ?",
                (invitation_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_workspace_invitations(self, workspace_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, workspace_id, email, role, invited_by, expires_at, "
                "created_at FROM workspace_invitations "
                "WHERE workspace_id = ? AND accepted_at IS NULL "
                "AND revoked_at IS NULL AND expires_at > ? "
                "ORDER BY created_at DESC",
                (workspace_id, now_iso()),
            ).fetchall()
        return [dict(row) for row in rows]

    def revoke_workspace_invitation(
        self,
        workspace_id: str,
        invitation_id: str,
    ) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                "UPDATE workspace_invitations SET revoked_at = ? "
                "WHERE id = ? AND workspace_id = ? AND accepted_at IS NULL",
                (now_iso(), invitation_id, workspace_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def accept_workspace_invitation(
        self,
        *,
        token_hash: str,
        user_id: str,
        email: str,
    ) -> str | None:
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM workspace_invitations "
                "WHERE token_hash = ? AND email = ? "
                "AND revoked_at IS NULL",
                (token_hash, email),
            ).fetchone()
            if not row or row["expires_at"] <= timestamp:
                return None
            if row["accepted_at"]:
                membership = conn.execute(
                    "SELECT 1 FROM workspace_members "
                    "WHERE workspace_id = ? AND user_id = ?",
                    (row["workspace_id"], user_id),
                ).fetchone()
                return row["workspace_id"] if membership else None
            conn.execute(
                "INSERT INTO workspace_members(workspace_id, user_id, role, created_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(workspace_id, user_id) DO UPDATE SET role = excluded.role",
                (row["workspace_id"], user_id, row["role"], timestamp),
            )
            conn.execute(
                "UPDATE workspace_invitations SET accepted_at = ? WHERE id = ?",
                (timestamp, row["id"]),
            )
            conn.commit()
            return row["workspace_id"]

    def accept_pending_invitations(self, *, user_id: str, email: str) -> list[str]:
        timestamp = now_iso()
        workspace_ids = []
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT * FROM workspace_invitations "
                "WHERE email = ? AND accepted_at IS NULL AND revoked_at IS NULL "
                "AND expires_at > ?",
                (email, timestamp),
            ).fetchall()
            for row in rows:
                conn.execute(
                    "INSERT INTO workspace_members(workspace_id, user_id, role, created_at) "
                    "VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(workspace_id, user_id) DO UPDATE SET role = excluded.role",
                    (row["workspace_id"], user_id, row["role"], timestamp),
                )
                conn.execute(
                    "UPDATE workspace_invitations SET accepted_at = ? WHERE id = ?",
                    (timestamp, row["id"]),
                )
                workspace_ids.append(row["workspace_id"])
            conn.commit()
        return workspace_ids

    def list_incoming_invitations(self, email: str) -> list[dict[str, Any]]:
        """当前用户收到的、仍待接受的团队邀请（收件箱）。"""
        timestamp = now_iso()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT i.id, i.workspace_id, i.email, i.role, i.created_at, i.expires_at, "
                "w.name AS workspace_name, u.email AS invited_by_email "
                "FROM workspace_invitations i "
                "JOIN workspaces w ON w.id = i.workspace_id "
                "LEFT JOIN users u ON u.id = i.invited_by "
                "WHERE i.email = ? AND i.accepted_at IS NULL AND i.revoked_at IS NULL "
                "AND i.expires_at > ? ORDER BY i.created_at DESC",
                (email, timestamp),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_sent_invitations(self, user_id: str) -> list[dict[str, Any]]:
        """当前用户发出的邀请（发件箱），含已接受/已撤销/已过期的历史记录。"""
        timestamp = now_iso()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT i.id, i.workspace_id, i.email, i.role, i.created_at, i.expires_at, "
                "i.accepted_at, i.revoked_at, w.name AS workspace_name "
                "FROM workspace_invitations i "
                "JOIN workspaces w ON w.id = i.workspace_id "
                "WHERE i.invited_by = ? ORDER BY i.created_at DESC LIMIT 100",
                (user_id,),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            if item["accepted_at"]:
                item["status"] = "accepted"
            elif item["revoked_at"]:
                item["status"] = "revoked"
            elif item["expires_at"] <= timestamp:
                item["status"] = "expired"
            else:
                item["status"] = "pending"
            result.append(item)
        return result

    def accept_invitation_by_id(
        self,
        *,
        invitation_id: str,
        user_id: str,
        email: str,
    ) -> str | None:
        """按邀请 id 接受邀请（用于已登录用户的收件箱，无需 token）。"""
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM workspace_invitations "
                "WHERE id = ? AND email = ? AND revoked_at IS NULL",
                (invitation_id, email),
            ).fetchone()
            if not row or row["expires_at"] <= timestamp:
                return None
            conn.execute(
                "INSERT INTO workspace_members(workspace_id, user_id, role, created_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(workspace_id, user_id) DO UPDATE SET role = excluded.role",
                (row["workspace_id"], user_id, row["role"], timestamp),
            )
            conn.execute(
                "UPDATE workspace_invitations SET accepted_at = ? WHERE id = ?",
                (timestamp, row["id"]),
            )
            conn.commit()
            return row["workspace_id"]

    def decline_invitation_by_id(self, *, invitation_id: str, email: str) -> bool:
        """被邀请人拒绝邀请：标记为撤销。"""
        with self.connect() as conn:
            cursor = conn.execute(
                "UPDATE workspace_invitations SET revoked_at = ? "
                "WHERE id = ? AND email = ? AND accepted_at IS NULL "
                "AND revoked_at IS NULL",
                (now_iso(), invitation_id, email),
            )
            conn.commit()
            return cursor.rowcount > 0

    def revoke_invitation_by_id(self, *, invitation_id: str, user_id: str) -> bool:
        """邀请人全局撤销自己发出的邀请（不依赖当前选中的工作区）。"""
        with self.connect() as conn:
            cursor = conn.execute(
                "UPDATE workspace_invitations SET revoked_at = ? "
                "WHERE id = ? AND invited_by = ? AND accepted_at IS NULL "
                "AND revoked_at IS NULL",
                (now_iso(), invitation_id, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def update_workspace_member_role(self, workspace_id: str, user_id: str, role: str) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                "UPDATE workspace_members SET role = ? WHERE workspace_id = ? AND user_id = ?",
                (role, workspace_id, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def remove_workspace_member(self, workspace_id: str, user_id: str) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                "DELETE FROM workspace_members WHERE workspace_id = ? AND user_id = ?",
                (workspace_id, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def list_knowledge_bases(self, user_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT kb.*, w.name AS workspace_name, "
                "CASE "
                "  WHEN m.role IN ('owner','admin') THEN m.role "
                "  WHEN kb.access_mode = 'workspace' THEN m.role "
                "  ELSE km.role "
                "END AS role, "
                "(SELECT COUNT(*) FROM documents d WHERE d.kb_id = kb.id) AS document_count, "
                "(SELECT COALESCE(SUM(d.size_bytes), 0) FROM documents d WHERE d.kb_id = kb.id) AS size_bytes "
                "FROM knowledge_bases kb "
                "JOIN workspaces w ON w.id = kb.workspace_id "
                "JOIN workspace_members m ON m.workspace_id = kb.workspace_id "
                "LEFT JOIN knowledge_base_members km ON km.kb_id = kb.id AND km.user_id = m.user_id "
                "WHERE m.user_id = ? "
                "AND (kb.access_mode = 'workspace' OR m.role IN ('owner','admin') "
                "     OR km.user_id IS NOT NULL) "
                "ORDER BY kb.created_at ASC",
                (user_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def create_knowledge_base(
        self,
        *,
        workspace_id: str,
        user_id: str,
        name: str,
        description: str,
    ) -> dict[str, Any]:
        kb_id = new_id()
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO knowledge_bases(id, workspace_id, name, description, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (kb_id, workspace_id, name, description, user_id, timestamp),
            )
            conn.commit()
        return {
            "id": kb_id,
            "workspace_id": workspace_id,
            "name": name,
            "description": description,
            "created_at": timestamp,
        }

    def rename_knowledge_base(self, kb_id: str, name: str) -> dict[str, Any] | None:
        """重命名知识库；返回更新后的行，kb 不存在时返回 None。"""
        with self.connect() as conn:
            conn.execute(
                "UPDATE knowledge_bases SET name = ? WHERE id = ?",
                (name, kb_id),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM knowledge_bases WHERE id = ?", (kb_id,)
            ).fetchone()
        return dict(row) if row else None

    def get_accessible_kb(self, kb_id: str, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT kb.*, "
                "CASE "
                "  WHEN m.role IN ('owner','admin') THEN m.role "
                "  WHEN kb.access_mode = 'workspace' THEN m.role "
                "  ELSE km.role "
                "END AS role "
                "FROM knowledge_bases kb "
                "JOIN workspace_members m ON m.workspace_id = kb.workspace_id "
                "LEFT JOIN knowledge_base_members km ON km.kb_id = kb.id AND km.user_id = m.user_id "
                "WHERE kb.id = ? AND m.user_id = ? "
                "AND (kb.access_mode = 'workspace' OR m.role IN ('owner','admin') "
                "     OR km.user_id IS NOT NULL)",
                (kb_id, user_id),
            ).fetchone()
        return dict(row) if row else None

    def get_knowledge_base(self, kb_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM knowledge_bases WHERE id = ?",
                (kb_id,),
            ).fetchone()
        return dict(row) if row else None

    def set_knowledge_base_access(
        self,
        *,
        kb_id: str,
        access_mode: str,
        members: list[dict[str, str]],
    ) -> None:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE knowledge_bases SET access_mode = ? WHERE id = ?",
                (access_mode, kb_id),
            )
            conn.execute("DELETE FROM knowledge_base_members WHERE kb_id = ?", (kb_id,))
            conn.executemany(
                "INSERT INTO knowledge_base_members(kb_id, user_id, role, created_at) "
                "VALUES (?, ?, ?, ?)",
                [
                    (kb_id, member["user_id"], member["role"], now_iso())
                    for member in members
                ],
            )
            conn.commit()

    def get_knowledge_base_access_members(self, kb_id: str) -> list[dict[str, str]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT user_id, role FROM knowledge_base_members WHERE kb_id = ? "
                "ORDER BY created_at",
                (kb_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def find_duplicate_document(self, kb_id: str, sha256: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE kb_id = ? AND sha256 = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (kb_id, sha256),
            ).fetchone()
        return dict(row) if row else None

    def find_latest_document_by_name(self, kb_id: str, name: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE kb_id = ? AND logical_key = lower(trim(?)) "
                "ORDER BY version_number DESC, created_at DESC LIMIT 1",
                (kb_id, name),
            ).fetchone()
        return dict(row) if row else None

    def create_document(
        self,
        *,
        document_id: str,
        kb_id: str,
        user_id: str,
        name: str,
        ext: str,
        size_bytes: int,
        sha256: str,
        storage_path: str,
        version_number: int = 1,
        previous_version_id: str | None = None,
        status: str = "processing",
    ) -> dict[str, Any]:
        timestamp = now_iso()
        logical_key = name.strip().lower()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO documents(id, kb_id, name, ext, size_bytes, sha256, storage_path, "
                "status, version_number, previous_version_id, is_current, logical_key, "
                "created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)",
                (
                    document_id,
                    kb_id,
                    name,
                    ext,
                    size_bytes,
                    sha256,
                    storage_path,
                    status,
                    version_number,
                    previous_version_id,
                    logical_key,
                    user_id,
                    timestamp,
                ),
            )
            conn.commit()
        return self.get_document(document_id, kb_id) or {}

    def enqueue_job(
        self,
        *,
        user_id: str,
        kind: str,
        payload: dict[str, Any],
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        job_id = new_id()
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO jobs(id, user_id, kind, status, payload_json, max_attempts, created_at) "
                "VALUES (?, ?, ?, 'queued', ?, ?, ?)",
                (
                    job_id,
                    user_id,
                    kind,
                    json.dumps(payload, ensure_ascii=False),
                    max_attempts,
                    timestamp,
                ),
            )
            conn.commit()
        return self.get_job(job_id) or {}

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    def claim_next_job(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM jobs WHERE status = 'queued' AND attempts < max_attempts "
                "ORDER BY created_at ASC LIMIT 1"
            ).fetchone()
            if not row:
                conn.commit()
                return None
            conn.execute(
                "UPDATE jobs SET status = 'running', attempts = attempts + 1, "
                "started_at = ?, error = '' WHERE id = ?",
                (now_iso(), row["id"]),
            )
            conn.commit()
        claimed = dict(row)
        claimed["attempts"] = int(claimed["attempts"]) + 1
        claimed["status"] = "running"
        return claimed

    def complete_job(self, job_id: str, result: dict[str, Any] | None = None) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status = 'succeeded', result_json = ?, finished_at = ? "
                "WHERE id = ?",
                (
                    json.dumps(result or {}, ensure_ascii=False),
                    now_iso(),
                    job_id,
                ),
            )
            conn.commit()

    def fail_job(self, job_id: str, error: str, *, retry: bool = True) -> None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT attempts, max_attempts FROM jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            if not row:
                return
            final_status = (
                "failed"
                if not retry or row["attempts"] >= row["max_attempts"]
                else "queued"
            )
            conn.execute(
                "UPDATE jobs SET status = ?, error = ?, finished_at = ? WHERE id = ?",
                (
                    final_status,
                    error[:1000],
                    now_iso() if final_status == "failed" else None,
                    job_id,
                ),
            )
            conn.commit()

    def recover_interrupted_jobs(self) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status = 'queued', started_at = NULL "
                "WHERE status = 'running'"
            )
            conn.commit()

    def get_document(self, document_id: str, kb_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE id = ? AND kb_id = ?",
                (document_id, kb_id),
            ).fetchone()
        return dict(row) if row else None

    def get_document_by_id(self, document_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE id = ?",
                (document_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_documents(self, kb_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT d.*, ("
                "  SELECT COUNT(*) FROM documents d2 "
                "  WHERE d2.kb_id = d.kb_id AND d2.logical_key = d.logical_key"
                ") AS version_count "
                "FROM documents d WHERE d.kb_id = ? ORDER BY d.created_at DESC",
                (kb_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def mark_document_failed(
        self,
        document_id: str,
        error: str,
        warnings: list[str] | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE documents SET status = 'failed', error = ?, warnings_json = ? WHERE id = ?",
                (
                    error[:1000],
                    json.dumps(warnings or [], ensure_ascii=False),
                    document_id,
                ),
            )
            conn.commit()

    def mark_document_processing(self, document_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE documents SET status = 'processing', error = '' WHERE id = ?",
                (document_id,),
            )
            conn.commit()

    def mark_document_queued(self, document_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE documents SET status = 'queued', error = '' WHERE id = ?",
                (document_id,),
            )
            conn.commit()

    def activate_document_version(self, document_id: str, kb_id: str, logical_key: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE documents SET is_current = 0 "
                "WHERE kb_id = ? AND logical_key = ? AND id <> ?",
                (kb_id, logical_key, document_id),
            )
            conn.execute(
                "UPDATE documents SET is_current = 1 WHERE id = ?",
                (document_id,),
            )
            conn.commit()

    def restore_latest_document_version(self, kb_id: str, logical_key: str) -> None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id FROM documents WHERE kb_id = ? AND logical_key = ? "
                "AND status = 'ready' ORDER BY version_number DESC, created_at DESC LIMIT 1",
                (kb_id, logical_key),
            ).fetchone()
            conn.execute(
                "UPDATE documents SET is_current = 0 WHERE kb_id = ? AND logical_key = ?",
                (kb_id, logical_key),
            )
            if row:
                conn.execute("UPDATE documents SET is_current = 1 WHERE id = ?", (row["id"],))
            conn.commit()

    def update_document_classification(
        self,
        *,
        document_id: str,
        category: str,
        tags: list[str],
        summary: str,
        topic_key: str,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE documents SET category = ?, tags_json = ?, summary = ?, topic_key = ? "
                "WHERE id = ?",
                (
                    category,
                    json.dumps(tags, ensure_ascii=False),
                    summary,
                    topic_key,
                    document_id,
                ),
            )
            conn.commit()

    def assign_document_topic(self, document_id: str) -> str:
        from .classification import detect_topic_conflicts

        with self.connect() as conn:
            document = conn.execute(
                "SELECT * FROM documents WHERE id = ?",
                (document_id,),
            ).fetchone()
            if not document or not document["topic_key"]:
                raise ValueError("文件缺少主题信息")
            topic = conn.execute(
                "SELECT * FROM topics WHERE kb_id = ? AND topic_key = ?",
                (document["kb_id"], document["topic_key"]),
            ).fetchone()
            timestamp = now_iso()
            if topic:
                topic_id = topic["id"]
                conn.execute(
                    "UPDATE topics SET title = ?, category = ?, summary = ?, tags_json = ?, "
                    "updated_at = ? WHERE id = ?",
                    (
                        Path(document["name"]).stem,
                        document["category"],
                        document["summary"],
                        document["tags_json"],
                        timestamp,
                        topic_id,
                    ),
                )
            else:
                topic_id = new_id()
                conn.execute(
                    "INSERT INTO topics(id, kb_id, topic_key, title, category, summary, "
                    "tags_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        topic_id,
                        document["kb_id"],
                        document["topic_key"],
                        Path(document["name"]).stem,
                        document["category"],
                        document["summary"],
                        document["tags_json"],
                        timestamp,
                        timestamp,
                    ),
                )
            conn.execute(
                "INSERT OR IGNORE INTO topic_documents(topic_id, document_id, created_at) "
                "VALUES (?, ?, ?)",
                (topic_id, document_id, timestamp),
            )
            conn.execute(
                "UPDATE documents SET topic_id = ? WHERE id = ?",
                (topic_id, document_id),
            )
            current_documents = conn.execute(
                "SELECT d.id, d.name, d.summary, "
                "GROUP_CONCAT(c.text, '\n') AS text "
                "FROM topic_documents td "
                "JOIN documents d ON d.id = td.document_id "
                "LEFT JOIN chunks c ON c.document_id = d.id "
                "WHERE td.topic_id = ? AND d.is_current = 1 "
                "GROUP BY d.id, d.name, d.summary "
                "ORDER BY d.created_at",
                (topic_id,),
            ).fetchall()
            summaries = []
            for row in current_documents:
                summary = (row["summary"] or "").strip()
                if summary and summary not in summaries:
                    summaries.append(summary)
            combined_summary = "；".join(summaries)[:900]
            conflicts = detect_topic_conflicts(
                [
                    {"name": row["name"], "text": row["text"] or ""}
                    for row in current_documents
                ]
            )
            conn.execute(
                "UPDATE topics SET summary = ?, conflicts_json = ? WHERE id = ?",
                (
                    combined_summary,
                    json.dumps(conflicts, ensure_ascii=False),
                    topic_id,
                ),
            )
            conn.commit()
        return topic_id

    def list_topics(self, kb_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT t.*, "
                "(SELECT COUNT(*) FROM topic_documents td "
                " JOIN documents d ON d.id = td.document_id "
                " WHERE td.topic_id = t.id AND d.is_current = 1) AS document_count "
                "FROM topics t WHERE t.kb_id = ? AND EXISTS ("
                "  SELECT 1 FROM topic_documents td "
                "  JOIN documents d ON d.id = td.document_id "
                "  WHERE td.topic_id = t.id AND d.is_current = 1"
                ") ORDER BY t.updated_at DESC",
                (kb_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_topic_with_documents(
        self,
        kb_id: str,
        topic_id: str,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            topic = conn.execute(
                "SELECT * FROM topics WHERE id = ? AND kb_id = ?",
                (topic_id, kb_id),
            ).fetchone()
            if not topic:
                return None
            documents = conn.execute(
                "SELECT d.id, d.name, d.ext, d.summary, d.category, d.tags_json, "
                "d.size_bytes, d.created_at "
                "FROM topic_documents td "
                "JOIN documents d ON d.id = td.document_id "
                "WHERE td.topic_id = ? AND d.is_current = 1 "
                "ORDER BY d.created_at",
                (topic_id,),
            ).fetchall()
        result = dict(topic)
        result["documents"] = []
        for row in documents:
            document = dict(row)
            try:
                document["tags"] = json.loads(document.pop("tags_json") or "[]")
            except json.JSONDecodeError:
                document["tags"] = []
            result["documents"].append(document)
        return result

    def delete_topic(self, kb_id: str, topic_id: str) -> bool:
        with self.connect() as conn:
            topic = conn.execute(
                "SELECT id FROM topics WHERE id = ? AND kb_id = ?",
                (topic_id, kb_id),
            ).fetchone()
            if not topic:
                return False
            conn.execute(
                "UPDATE documents SET topic_id = NULL "
                "WHERE topic_id = ? AND kb_id = ?",
                (topic_id, kb_id),
            )
            conn.execute("DELETE FROM topics WHERE id = ?", (topic_id,))
            conn.commit()
            return True

    def refresh_topic_after_document_delete(
        self,
        kb_id: str,
        topic_id: str | None,
    ) -> None:
        if not topic_id:
            return
        from .classification import detect_topic_conflicts

        with self.connect() as conn:
            topic = conn.execute(
                "SELECT id FROM topics WHERE id = ? AND kb_id = ?",
                (topic_id, kb_id),
            ).fetchone()
            if not topic:
                return
            rows = conn.execute(
                "SELECT d.id, d.name, d.summary, "
                "GROUP_CONCAT(c.text, '\n') AS text "
                "FROM topic_documents td "
                "JOIN documents d ON d.id = td.document_id "
                "LEFT JOIN chunks c ON c.document_id = d.id "
                "WHERE td.topic_id = ? AND d.is_current = 1 "
                "GROUP BY d.id, d.name, d.summary "
                "ORDER BY d.created_at",
                (topic_id,),
            ).fetchall()
            if not rows:
                conn.execute("DELETE FROM topics WHERE id = ?", (topic_id,))
                conn.commit()
                return
            summaries = []
            for row in rows:
                summary = (row["summary"] or "").strip()
                if summary and summary not in summaries:
                    summaries.append(summary)
            conflicts = detect_topic_conflicts(
                [{"name": row["name"], "text": row["text"] or ""} for row in rows]
            )
            conn.execute(
                "UPDATE topics SET summary = ?, conflicts_json = ?, updated_at = ? "
                "WHERE id = ?",
                (
                    "；".join(summaries)[:900],
                    json.dumps(conflicts, ensure_ascii=False),
                    now_iso(),
                    topic_id,
                ),
            )
            conn.commit()

    def create_conversation(self, *, kb_id: str, user_id: str, title: str) -> dict[str, Any]:
        conversation_id = new_id()
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO conversations(id, kb_id, user_id, title, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (conversation_id, kb_id, user_id, title, timestamp, timestamp),
            )
            conn.commit()
        return self.get_conversation(conversation_id, user_id) or {}

    def get_conversation(self, conversation_id: str, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM conversations WHERE id = ? AND user_id = ?",
                (conversation_id, user_id),
            ).fetchone()
        return dict(row) if row else None

    def list_conversations(self, *, kb_id: str, user_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT c.*, (SELECT COUNT(*) FROM messages m "
                " WHERE m.conversation_id = c.id AND m.role = 'user') AS question_count "
                "FROM conversations c WHERE c.kb_id = ? AND c.user_id = ? "
                "ORDER BY c.updated_at DESC LIMIT 30",
                (kb_id, user_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_recent_conversations(
        self,
        user_id: str,
        *,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT c.*, kb.name AS kb_name, kb.workspace_id, "
                "w.name AS workspace_name, "
                "(SELECT COUNT(*) FROM messages m "
                " WHERE m.conversation_id = c.id AND m.role = 'user') AS question_count "
                "FROM conversations c "
                "JOIN knowledge_bases kb ON kb.id = c.kb_id "
                "JOIN workspaces w ON w.id = kb.workspace_id "
                "JOIN workspace_members wm ON wm.workspace_id = w.id "
                "AND wm.user_id = ? "
                "WHERE c.user_id = ? "
                "ORDER BY c.updated_at DESC LIMIT ?",
                (user_id, user_id, min(max(limit, 1), 100)),
            ).fetchall()
        return [dict(row) for row in rows]

    def create_note_from_message(
        self,
        *,
        user_id: str,
        message_id: str,
        title: str,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            message = conn.execute(
                "SELECT m.* FROM messages m "
                "JOIN conversations c ON c.id = m.conversation_id "
                "WHERE m.id = ? AND c.user_id = ? AND m.role = 'assistant'",
                (message_id, user_id),
            ).fetchone()
            if not message:
                return None
            note_id = new_id()
            timestamp = now_iso()
            conn.execute(
                "INSERT INTO notes("
                "id, user_id, title, content, source_message_id, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?)",
                (
                    note_id,
                    user_id,
                    title,
                    message["content"],
                    message_id,
                    timestamp,
                ),
            )
            conn.commit()
        return self.get_note(note_id, user_id)

    def get_note(self, note_id: str, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM notes WHERE id = ? AND user_id = ?",
                (note_id, user_id),
            ).fetchone()
        return dict(row) if row else None

    def list_notes(self, user_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM notes WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_note(self, note_id: str, user_id: str) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                "DELETE FROM notes WHERE id = ? AND user_id = ?",
                (note_id, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def add_message(
        self,
        *,
        conversation_id: str,
        role: str,
        content: str,
        generated_by: str | None = None,
        model: str | None = None,
        warning: str = "",
        citations: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        message_id = new_id()
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO messages(id, conversation_id, role, content, generated_by, model, "
                "warning, citations_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    message_id,
                    conversation_id,
                    role,
                    content,
                    generated_by,
                    model,
                    warning,
                    json.dumps(citations or [], ensure_ascii=False),
                    timestamp,
                ),
            )
            conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (timestamp, conversation_id),
            )
            conn.commit()
        return self.get_message(message_id) or {}

    def get_message(self, message_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
        if not row:
            return None
        message = dict(row)
        try:
            message["citations"] = json.loads(message.pop("citations_json", "[]"))
        except json.JSONDecodeError:
            message["citations"] = []
        return message

    def list_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE conversation_id = ? ORDER BY created_at ASC",
                (conversation_id,),
            ).fetchall()
        messages = []
        for row in rows:
            message = dict(row)
            try:
                message["citations"] = json.loads(message.pop("citations_json", "[]"))
            except json.JSONDecodeError:
                message["citations"] = []
            messages.append(message)
        return messages

    def list_recent_messages(
        self,
        conversation_id: str,
        *,
        limit: int,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ("
                "SELECT * FROM messages WHERE conversation_id = ? "
                "ORDER BY created_at DESC LIMIT ?"
                ") recent ORDER BY created_at ASC",
                (conversation_id, max(0, min(limit, 20))),
            ).fetchall()
        messages = []
        for row in rows:
            message = dict(row)
            try:
                message["citations"] = json.loads(
                    message.pop("citations_json", "[]")
                )
            except json.JSONDecodeError:
                message["citations"] = []
            messages.append(message)
        return messages

    def delete_conversation(self, conversation_id: str, user_id: str) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                "DELETE FROM conversations WHERE id = ? AND user_id = ?",
                (conversation_id, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def create_collab_page(self, *, kb_id: str, user_id: str, title: str) -> dict[str, Any]:
        page_id = new_id()
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO collab_pages(id, kb_id, title, created_by, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (page_id, kb_id, title, user_id, timestamp, timestamp),
            )
            conn.commit()
        return self.get_collab_page(page_id) or {}

    def get_collab_page(self, page_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM collab_pages WHERE id = ?", (page_id,)).fetchone()
        return dict(row) if row else None

    def list_collab_pages(self, kb_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT p.*, u.email AS creator_email FROM collab_pages p "
                "JOIN users u ON u.id = p.created_by "
                "WHERE p.kb_id = ? ORDER BY p.updated_at DESC",
                (kb_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def touch_collab_page(self, page_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE collab_pages SET updated_at = ? WHERE id = ?",
                (now_iso(), page_id),
            )
            conn.commit()

    def add_collab_update(
        self,
        *,
        page_id: str,
        user_id: str,
        update_data: str,
    ) -> dict[str, Any]:
        update_id = new_id()
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO collab_updates(id, page_id, user_id, update_data, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (update_id, page_id, user_id, update_data, timestamp),
            )
            conn.execute(
                "UPDATE collab_pages SET updated_at = ? WHERE id = ?",
                (timestamp, page_id),
            )
            conn.commit()
        return {
            "id": update_id,
            "page_id": page_id,
            "created_at": timestamp,
        }

    def list_collab_updates(self, page_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, user_id, update_data, created_at "
                "FROM collab_updates WHERE page_id = ? ORDER BY created_at, id",
                (page_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def add_collab_comment(
        self,
        *,
        page_id: str,
        user_id: str,
        author_email: str,
        body: str,
        parent_id: str | None = None,
    ) -> dict[str, Any]:
        comment_id = new_id()
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO collab_comments("
                "id, page_id, parent_id, user_id, author_email, body, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    comment_id,
                    page_id,
                    parent_id,
                    user_id,
                    author_email,
                    body,
                    timestamp,
                ),
            )
            conn.commit()
        return self.get_collab_comment(comment_id) or {}

    def get_collab_comment(self, comment_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM collab_comments WHERE id = ?",
                (comment_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_collab_comments(self, page_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM collab_comments WHERE page_id = ? "
                "ORDER BY created_at",
                (page_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def set_collab_comment_resolved(
        self,
        comment_id: str,
        resolved: bool,
    ) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                "UPDATE collab_comments SET resolved_at = ? WHERE id = ?",
                (now_iso() if resolved else None, comment_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def delete_collab_comment(self, comment_id: str) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                "DELETE FROM collab_comments WHERE id = ?",
                (comment_id,),
            )
            conn.commit()
            return cursor.rowcount > 0

    def create_collab_version(
        self,
        *,
        page_id: str,
        name: str,
        content: str,
        user_id: str,
        author_email: str,
    ) -> dict[str, Any]:
        version_id = new_id()
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO collab_versions("
                "id, page_id, name, content, created_by, author_email, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    version_id,
                    page_id,
                    name,
                    content,
                    user_id,
                    author_email,
                    timestamp,
                ),
            )
            conn.commit()
        return self.get_collab_version(version_id) or {}

    def get_collab_version(self, version_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM collab_versions WHERE id = ?",
                (version_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_collab_versions(
        self,
        page_id: str,
        *,
        include_content: bool = False,
    ) -> list[dict[str, Any]]:
        columns = "*" if include_content else (
            "id, page_id, name, created_by, author_email, created_at, "
            "LENGTH(content) AS content_length"
        )
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT {columns} FROM collab_versions "
                "WHERE page_id = ? ORDER BY created_at DESC",
                (page_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def add_collab_knowledge_item(
        self,
        *,
        page_id: str,
        source_kb_id: str,
        source_type: str,
        source_id: str,
        title: str,
        content: str,
        metadata: dict[str, Any],
        user_id: str,
    ) -> dict[str, Any]:
        item_id = new_id()
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO collab_knowledge_items("
                "id, page_id, source_kb_id, source_type, source_id, title, "
                "content, metadata_json, created_by, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(page_id, source_type, source_id) DO UPDATE SET "
                "title = excluded.title, content = excluded.content, "
                "metadata_json = excluded.metadata_json, created_at = excluded.created_at",
                (
                    item_id,
                    page_id,
                    source_kb_id,
                    source_type,
                    source_id,
                    title,
                    content,
                    json.dumps(metadata, ensure_ascii=False),
                    user_id,
                    timestamp,
                ),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM collab_knowledge_items "
                "WHERE page_id = ? AND source_type = ? AND source_id = ?",
                (page_id, source_type, source_id),
            ).fetchone()
        return dict(row) if row else {}

    def list_collab_knowledge_items(self, page_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM collab_knowledge_items "
                "WHERE page_id = ? ORDER BY created_at, id",
                (page_id,),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            try:
                item["metadata"] = json.loads(item.pop("metadata_json", "{}"))
            except json.JSONDecodeError:
                item["metadata"] = {}
            items.append(item)
        return items

    def delete_collab_knowledge_item(self, page_id: str, item_id: str) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                "DELETE FROM collab_knowledge_items WHERE id = ? AND page_id = ?",
                (item_id, page_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def get_workspace_model_config(self, workspace_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM workspace_model_configs WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
        return dict(row) if row else None

    def save_workspace_model_config(
        self,
        *,
        workspace_id: str,
        user_id: str,
        llm_base_url: str,
        llm_model: str,
        llm_api_key_encrypted: str,
        embedding_base_url: str,
        embedding_model: str,
        embedding_api_key_encrypted: str,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO workspace_model_configs("
                "workspace_id, llm_base_url, llm_model, llm_api_key_encrypted, "
                "embedding_base_url, embedding_model, embedding_api_key_encrypted, "
                "updated_by, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(workspace_id) DO UPDATE SET "
                "llm_base_url = excluded.llm_base_url, "
                "llm_model = excluded.llm_model, "
                "llm_api_key_encrypted = excluded.llm_api_key_encrypted, "
                "embedding_base_url = excluded.embedding_base_url, "
                "embedding_model = excluded.embedding_model, "
                "embedding_api_key_encrypted = excluded.embedding_api_key_encrypted, "
                "updated_by = excluded.updated_by, updated_at = excluded.updated_at",
                (
                    workspace_id,
                    llm_base_url,
                    llm_model,
                    llm_api_key_encrypted,
                    embedding_base_url,
                    embedding_model,
                    embedding_api_key_encrypted,
                    user_id,
                    now_iso(),
                ),
            )
            conn.commit()

    def publish_document(
        self,
        *,
        document_id: str,
        units: Iterable[dict[str, Any]],
        chunks: Iterable[dict[str, Any]],
        unit_count: int,
        warnings: list[str] | None = None,
        logical_key: str | None = None,
    ) -> None:
        chunk_list = list(chunks)
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
            conn.executemany(
                "INSERT INTO chunks(id, document_id, kb_id, chunk_index, text, location, "
                "page_number, slide_number, sheet_name, heading_path, chunk_kind, "
                "chunk_strategy, chunk_config_hash, parent_text, search_tokens, embedding, "
                "embedding_source, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        chunk["id"],
                        document_id,
                        chunk["kb_id"],
                        chunk["chunk_index"],
                        chunk["text"],
                        chunk["location"],
                        chunk.get("page_number"),
                        chunk.get("slide_number"),
                        chunk.get("sheet_name"),
                        chunk.get("heading_path", ""),
                        chunk.get("chunk_kind", "text"),
                        chunk.get("chunk_strategy", "legacy"),
                        chunk.get("chunk_config_hash", ""),
                        chunk.get("parent_text", ""),
                        json.dumps(chunk["search_tokens"], ensure_ascii=False),
                        json.dumps(chunk.get("embedding", []), separators=(",", ":")),
                        chunk.get("embedding_source", "local_hash_v1"),
                        timestamp,
                    )
                    for chunk in chunk_list
                ],
            )
            if logical_key is not None:
                conn.execute(
                    "UPDATE documents SET is_current = 0 "
                    "WHERE kb_id = (SELECT kb_id FROM documents WHERE id = ?) "
                    "AND logical_key = ? AND id <> ?",
                    (document_id, logical_key, document_id),
                )
            conn.execute(
                "UPDATE documents SET status = 'ready', error = '', unit_count = ?, "
                "chunk_count = ?, warnings_json = ?, "
                "is_current = CASE WHEN ? THEN 1 ELSE is_current END "
                "WHERE id = ?",
                (
                    unit_count,
                    len(chunk_list),
                    json.dumps(warnings or [], ensure_ascii=False),
                    logical_key is not None,
                    document_id,
                ),
            )
            conn.commit()

    def delete_document(self, document_id: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM documents WHERE id = ?", (document_id,))
            conn.commit()

    def delete_account(self, user_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            user = conn.execute(
                "SELECT id, phone FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if not user:
                raise ValueError("用户不存在")
            workspaces = conn.execute(
                "SELECT id, is_personal FROM workspaces WHERE owner_id = ?",
                (user_id,),
            ).fetchall()
            if any(not bool(row["is_personal"]) for row in workspaces):
                raise AccountDeletionBlocked(
                    "你仍是共享团队的所有者，请先转移或移除团队资产后再注销账号"
                )
            workspace_ids = [row["id"] for row in workspaces]
            storage_paths: list[str] = []
            page_ids: list[str] = []
            if workspace_ids:
                placeholders = ",".join("?" for _ in workspace_ids)
                storage_paths = [
                    row["storage_path"]
                    for row in conn.execute(
                        "SELECT d.storage_path FROM documents d "
                        "JOIN knowledge_bases kb ON kb.id = d.kb_id "
                        f"WHERE kb.workspace_id IN ({placeholders})",
                        workspace_ids,
                    ).fetchall()
                ]
                page_ids = [
                    row["id"]
                    for row in conn.execute(
                        "SELECT p.id FROM collab_pages p "
                        "JOIN knowledge_bases kb ON kb.id = p.kb_id "
                        f"WHERE kb.workspace_id IN ({placeholders})",
                        workspace_ids,
                    ).fetchall()
                ]

            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE knowledge_bases SET created_by = ("
                "SELECT w.owner_id FROM workspaces w "
                "WHERE w.id = knowledge_bases.workspace_id"
                ") WHERE created_by = ?",
                (user_id,),
            )
            conn.execute(
                "UPDATE documents SET created_by = ("
                "SELECT w.owner_id FROM workspaces w "
                "JOIN knowledge_bases kb ON kb.workspace_id = w.id "
                "WHERE kb.id = documents.kb_id"
                ") WHERE created_by = ?",
                (user_id,),
            )
            conn.execute(
                "UPDATE collab_pages SET created_by = ("
                "SELECT w.owner_id FROM workspaces w "
                "JOIN knowledge_bases kb ON kb.workspace_id = w.id "
                "WHERE kb.id = collab_pages.kb_id"
                ") WHERE created_by = ?",
                (user_id,),
            )
            conn.execute(
                "UPDATE workspace_model_configs SET updated_by = NULL WHERE updated_by = ?",
                (user_id,),
            )
            conn.execute("DELETE FROM audit_events WHERE user_id = ?", (user_id,))
            if user["phone"]:
                conn.execute(
                    "DELETE FROM phone_codes WHERE phone = ?",
                    (user["phone"],),
                )
            if workspace_ids:
                placeholders = ",".join("?" for _ in workspace_ids)
                conn.execute(
                    f"DELETE FROM workspaces WHERE id IN ({placeholders})",
                    workspace_ids,
                )
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            conn.commit()
        return {
            "storage_paths": storage_paths,
            "page_ids": page_ids,
            "workspace_ids": workspace_ids,
        }

    def list_chunks_for_kb(self, kb_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT c.*, d.name AS document_name FROM chunks c "
                "JOIN documents d ON d.id = c.document_id "
                "WHERE c.kb_id = ? AND d.status = 'ready' AND d.is_current = 1",
                (kb_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_chunks_for_document(self, document_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM chunks WHERE document_id = ? ORDER BY chunk_index",
                (document_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def add_audit_event(
        self,
        *,
        user_id: str | None,
        action: str,
        resource_type: str,
        resource_id: str,
        metadata: dict[str, Any] | None = None,
        workspace_id: str | None = None,
    ) -> None:
        with self.connect() as conn:
            resolved_workspace = workspace_id
            if not resolved_workspace:
                if resource_type == "workspace":
                    resolved_workspace = resource_id
                elif resource_type == "knowledge_base":
                    row = conn.execute(
                        "SELECT workspace_id FROM knowledge_bases WHERE id = ?",
                        (resource_id,),
                    ).fetchone()
                    resolved_workspace = row["workspace_id"] if row else None
                elif resource_type in {"document", "collab_page"}:
                    table = "documents" if resource_type == "document" else "collab_pages"
                    row = conn.execute(
                        f"SELECT kb.workspace_id FROM {table} resource "
                        "JOIN knowledge_bases kb ON kb.id = resource.kb_id WHERE resource.id = ?",
                        (resource_id,),
                    ).fetchone()
                    resolved_workspace = row["workspace_id"] if row else None
            conn.execute(
                "INSERT INTO audit_events(id, user_id, workspace_id, action, resource_type, "
                "resource_id, metadata_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    new_id(),
                    user_id,
                    resolved_workspace,
                    action,
                    resource_type,
                    resource_id,
                    json.dumps(metadata or {}, ensure_ascii=False),
                    now_iso(),
                ),
            )
            conn.commit()

    def get_workspace_admin_overview(self, workspace_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            members = conn.execute(
                "SELECT COUNT(*) AS value FROM workspace_members WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()["value"]
            knowledge_bases = conn.execute(
                "SELECT COUNT(*) AS value FROM knowledge_bases WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()["value"]
            documents = conn.execute(
                "SELECT COUNT(*) AS value FROM documents d "
                "JOIN knowledge_bases kb ON kb.id = d.kb_id "
                "WHERE kb.workspace_id = ? AND d.is_current = 1",
                (workspace_id,),
            ).fetchone()["value"]
            storage = conn.execute(
                "SELECT COALESCE(SUM(d.size_bytes), 0) AS value FROM documents d "
                "JOIN knowledge_bases kb ON kb.id = d.kb_id WHERE kb.workspace_id = ?",
                (workspace_id,),
            ).fetchone()["value"]
            failed_jobs = conn.execute(
                "SELECT COUNT(*) AS value FROM jobs j "
                "JOIN workspace_members wm ON wm.user_id = j.user_id "
                "WHERE wm.workspace_id = ? AND j.status = 'failed'",
                (workspace_id,),
            ).fetchone()["value"]
            questions = conn.execute(
                "SELECT COUNT(*) AS value FROM messages m "
                "JOIN conversations c ON c.id = m.conversation_id "
                "JOIN knowledge_bases kb ON kb.id = c.kb_id "
                "WHERE kb.workspace_id = ? AND m.role = 'user'",
                (workspace_id,),
            ).fetchone()["value"]
        return {
            "members": members,
            "knowledge_bases": knowledge_bases,
            "documents": documents,
            "storage_bytes": storage,
            "failed_jobs": failed_jobs,
            "questions": questions,
        }

    def get_workspace_quota(self, workspace_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM workspace_quotas WHERE workspace_id = ?",
                (workspace_id,),
            ).fetchone()
        return dict(row) if row else {
            "workspace_id": workspace_id,
            "monthly_questions": 0,
            "storage_bytes": 0,
            "updated_at": None,
        }

    def save_workspace_quota(
        self,
        *,
        workspace_id: str,
        monthly_questions: int,
        storage_bytes: int,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO workspace_quotas("
                "workspace_id, monthly_questions, storage_bytes, updated_at"
                ") VALUES (?, ?, ?, ?) "
                "ON CONFLICT(workspace_id) DO UPDATE SET "
                "monthly_questions = excluded.monthly_questions, "
                "storage_bytes = excluded.storage_bytes, "
                "updated_at = excluded.updated_at",
                (workspace_id, monthly_questions, storage_bytes, now_iso()),
            )
            conn.commit()

    def get_workspace_monthly_question_count(self, workspace_id: str) -> int:
        month_start = datetime.now(UTC).replace(
            day=1,
            hour=0,
            minute=0,
            second=0,
            microsecond=0,
        ).isoformat()
        with self.connect() as conn:
            streamed = conn.execute(
                "SELECT COUNT(*) AS value FROM messages m "
                "JOIN conversations c ON c.id = m.conversation_id "
                "JOIN knowledge_bases kb ON kb.id = c.kb_id "
                "WHERE kb.workspace_id = ? AND m.role = 'user' "
                "AND m.created_at >= ?",
                (workspace_id, month_start),
            ).fetchone()["value"]
            direct = conn.execute(
                "SELECT COUNT(*) AS value FROM audit_events "
                "WHERE workspace_id = ? AND action = 'qa.ask' "
                "AND created_at >= ?",
                (workspace_id, month_start),
            ).fetchone()["value"]
        return int(streamed) + int(direct)

    def get_workspace_storage_bytes(self, workspace_id: str) -> int:
        with self.connect() as conn:
            return conn.execute(
                "SELECT COALESCE(SUM(d.size_bytes), 0) AS value "
                "FROM documents d "
                "JOIN knowledge_bases kb ON kb.id = d.kb_id "
                "WHERE kb.workspace_id = ?",
                (workspace_id,),
            ).fetchone()["value"]

    def list_workspace_audit_events(
        self,
        workspace_id: str,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT a.*, u.email AS actor_email FROM audit_events a "
                "LEFT JOIN users u ON u.id = a.user_id "
                "WHERE a.workspace_id = ? ORDER BY a.created_at DESC LIMIT ?",
                (workspace_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    # ---------------- V1.2 数据飞轮：反馈 / 埋点 / badcase / prompt ----------------

    def save_feedback(
        self,
        *,
        message_id: str,
        conversation_id: str,
        user_id: str,
        kb_id: str,
        rating: str,
        reasons: list[str] | None = None,
        comment: str = "",
    ) -> dict[str, Any]:
        """ upsert：同一用户对同一条消息只保留一条反馈。 """
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO message_feedback("
                "id, message_id, conversation_id, user_id, kb_id, rating, "
                "reasons_json, comment, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(message_id, user_id) DO UPDATE SET "
                "rating = excluded.rating, reasons_json = excluded.reasons_json, "
                "comment = excluded.comment, created_at = excluded.created_at",
                (
                    new_id(), message_id, conversation_id, user_id, kb_id, rating,
                    json.dumps(reasons or [], ensure_ascii=False), comment[:500], now_iso(),
                ),
            )
            conn.commit()
        return self.get_feedback(message_id, user_id) or {}

    def get_feedback(self, message_id: str, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM message_feedback WHERE message_id = ? AND user_id = ?",
                (message_id, user_id),
            ).fetchone()
        if not row:
            return None
        item = dict(row)
        try:
            item["reasons"] = json.loads(item.pop("reasons_json", "[]"))
        except json.JSONDecodeError:
            item["reasons"] = []
        return item

    def get_message_owner(self, message_id: str) -> dict[str, Any] | None:
        """取消息归属（含 kb/workspace/user），用于反馈与埋点的归属校验。"""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT m.id, m.conversation_id, m.role, c.user_id, c.kb_id, "
                "kb.workspace_id FROM messages m "
                "JOIN conversations c ON c.id = m.conversation_id "
                "JOIN knowledge_bases kb ON kb.id = c.kb_id "
                "WHERE m.id = ? AND m.role = 'assistant'",
                (message_id,),
            ).fetchone()
        return dict(row) if row else None

    def record_qa_query(
        self,
        *,
        user_id: str,
        kb_id: str,
        workspace_id: str,
        question_hash: str,
        generated_by: str,
        model: str | None,
        citation_count: int,
        latency_ms: int,
        finish_reason: str = "",
        prompt_version: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        error_type: str = "",
        message_id: str | None = None,
    ) -> str:
        query_id = new_id()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO qa_queries("
                "id, message_id, user_id, kb_id, workspace_id, question_hash, "
                "generated_by, model, prompt_version, citation_count, latency_ms, "
                "finish_reason, prompt_tokens, completion_tokens, error_type, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    query_id, message_id, user_id, kb_id, workspace_id, question_hash,
                    generated_by, model, prompt_version, citation_count, latency_ms,
                    finish_reason, prompt_tokens, completion_tokens, error_type, now_iso(),
                ),
            )
            conn.commit()
        return query_id

    def attach_query_to_message(self, query_id: str, message_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE qa_queries SET message_id = ? WHERE id = ?",
                (message_id, query_id),
            )
            conn.commit()

    def get_query_by_message(self, message_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM qa_queries WHERE message_id = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (message_id,),
            ).fetchone()
        return dict(row) if row else None

    def record_qa_event(
        self,
        *,
        query_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO qa_events(id, query_id, event_type, payload_json, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    new_id(), query_id, event_type,
                    json.dumps(payload or {}, ensure_ascii=False), now_iso(),
                ),
            )
            conn.commit()

    def enqueue_badcase(
        self,
        *,
        feedback_id: str,
        message_id: str,
        error_type: str = "",
        severity: str = "P2",
    ) -> bool:
        with self.connect() as conn:
            exists = conn.execute(
                "SELECT id FROM badcase_queue WHERE feedback_id = ?", (feedback_id,)
            ).fetchone()
            if exists:
                return False
            conn.execute(
                "INSERT INTO badcase_queue("
                "id, feedback_id, message_id, error_type, severity, status, created_at"
                ") VALUES (?, ?, ?, ?, ?, 'pending', ?)",
                (new_id(), feedback_id, message_id, error_type, severity, now_iso()),
            )
            conn.commit()
        return True

    def list_badcases(
        self,
        *,
        status: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT b.*, f.rating, f.reasons_json, f.comment, m.content AS answer "
                    "FROM badcase_queue b "
                    "JOIN message_feedback f ON f.id = b.feedback_id "
                    "LEFT JOIN messages m ON m.id = b.message_id "
                    "WHERE b.status = ? ORDER BY b.created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT b.*, f.rating, f.reasons_json, f.comment, m.content AS answer "
                    "FROM badcase_queue b "
                    "JOIN message_feedback f ON f.id = b.feedback_id "
                    "LEFT JOIN messages m ON m.id = b.message_id "
                    "ORDER BY b.created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["reasons"] = json.loads(item.pop("reasons_json", "[]"))
            except json.JSONDecodeError:
                item["reasons"] = []
            result.append(item)
        return result

    def set_badcase_status(self, badcase_id: str, status: str) -> bool:
        with self.connect() as conn:
            cursor = conn.execute(
                "UPDATE badcase_queue SET status = ? WHERE id = ?",
                (status, badcase_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def get_active_prompt(self, name: str, status: str = "active") -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM prompt_registry WHERE name = ? AND status = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (name, status),
            ).fetchone()
        return dict(row) if row else None

    def list_prompts(self, name: str = "SYSTEM_PROMPT") -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, name, version, content_hash, status, created_by, created_at, "
                "LENGTH(content) AS content_length FROM prompt_registry "
                "WHERE name = ? ORDER BY created_at DESC",
                (name,),
            ).fetchall()
        return [dict(row) for row in rows]

    def add_prompt(
        self,
        *,
        name: str,
        version: str,
        content: str,
        content_hash: str,
        created_by: str | None = None,
        status: str = "archived",
    ) -> dict[str, Any]:
        prompt_id = new_id()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO prompt_registry("
                "id, name, version, content_hash, content, status, created_by, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(name, version) DO UPDATE SET "
                "content_hash = excluded.content_hash, content = excluded.content, "
                "status = excluded.status",
                (prompt_id, name, version, content_hash, content, status, created_by, now_iso()),
            )
            conn.commit()
        return self.get_prompt_by_id(prompt_id) or {}

    def get_prompt_by_id(self, prompt_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM prompt_registry WHERE id = ?", (prompt_id,)
            ).fetchone()
        return dict(row) if row else None

    def set_prompt_status(self, prompt_id: str, status: str) -> bool:
        """切换状态；置 active 时先把同名其他 active 归档，保证全局唯一。"""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT name FROM prompt_registry WHERE id = ?", (prompt_id,)
            ).fetchone()
            if not row:
                return False
            if status == "active":
                conn.execute(
                    "UPDATE prompt_registry SET status = 'archived' "
                    "WHERE name = ? AND status = 'active' AND id <> ?",
                    (row["name"], prompt_id),
                )
            conn.execute(
                "UPDATE prompt_registry SET status = ? WHERE id = ?",
                (status, prompt_id),
            )
            conn.commit()
            return True

    def get_quality_metrics(self, *, since_minutes: int = 60) -> dict[str, Any]:
        """近 N 分钟质量指标：query 数、失败数、截断数、点踩率、p95 延迟。"""
        since = (datetime.now(UTC) - timedelta(minutes=since_minutes)).isoformat()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN error_type <> '' THEN 1 ELSE 0 END) AS errors, "
                "SUM(CASE WHEN finish_reason = 'length' THEN 1 ELSE 0 END) AS truncations "
                "FROM qa_queries WHERE created_at >= ?",
                (since,),
            ).fetchone()
            latencies = conn.execute(
                "SELECT latency_ms FROM qa_queries WHERE created_at >= ? "
                "ORDER BY latency_ms ASC",
                (since,),
            ).fetchall()
            fb = conn.execute(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN rating = 'down' THEN 1 ELSE 0 END) AS downs "
                "FROM message_feedback WHERE created_at >= ?",
                (since,),
            ).fetchone()
        values = sorted(int(r["latency_ms"]) for r in latencies)
        p95 = values[max(0, int(len(values) * 0.95) - 1)] if values else 0
        fb_total = int(fb["total"] or 0)
        fb_downs = int(fb["downs"] or 0)
        return {
            "window_minutes": since_minutes,
            "query_count": int(row["total"] or 0),
            "error_count": int(row["errors"] or 0),
            "truncation_count": int(row["truncations"] or 0),
            "feedback_count": fb_total,
            "downvote_count": fb_downs,
            "downvote_rate": round(fb_downs / fb_total, 4) if fb_total else 0.0,
            "p95_latency_ms": p95,
        }
