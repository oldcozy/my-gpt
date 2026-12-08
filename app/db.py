"""SQLite. 파일 하나(data/mygpt.db)에 다 담는다. 쓰는 사람이 둘이라 이 정도면 충분하다."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
-- 기기마다 한 줄. 한 계정으로 여러 기기에 로그인해도 서로 지우지 않는다.
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    last_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT '',
    thread_id TEXT,                          -- 코덱스 스레드 id(빠른 이어 가기용)
    memory_upto INTEGER NOT NULL DEFAULT 0,  -- 여기까지의 메시지는 기억 정리를 마쳤다
    rules_hash TEXT,                         -- 스레드를 만들 때 쓴 성격 글·안내문의 지문
    context_tokens INTEGER NOT NULL DEFAULT 0, -- 지난번에 두뇌가 이 대화에서 읽은 양(입력 토큰)
    model TEXT,                              -- 이 대화에서 고른 모델(비우면 기본값)
    effort TEXT,                             -- 이 대화에서 고른 생각 깊이(비우면 기본값)
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS conversations_user ON conversations(user_id, updated_at);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,                      -- user | assistant
    content TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'done',     -- done | streaming | error | stopped
    note TEXT NOT NULL DEFAULT '',           -- 실패했을 때 보여 줄 말
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_conversation ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS memories_user ON memories(user_id, id);
-- 대화에 붙인 사진. 파일은 data/uploads/<id>.<ext>
CREATE TABLE IF NOT EXISTS uploads (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    ext TEXT NOT NULL,
    mime TEXT NOT NULL,
    message_id INTEGER,                      -- 아직 보내지 않았으면 비어 있다
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS uploads_message ON uploads(message_id);
-- 사람마다 고르는 화면 그림(배경, 대화 상대 프로필). 파일은 data/uploads/<file>
CREATE TABLE IF NOT EXISTS personal_images (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,                      -- background | avatar
    file TEXT NOT NULL,
    mime TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, kind)
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_path: Path | None = None


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init(path: Path) -> None:
    global _path
    path.parent.mkdir(parents=True, exist_ok=True)
    _path = path
    with connect() as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
        # 나중에 더한 칸. 예전 DB에 없으면 만든다.
        if "seen_changes" not in {row["name"] for row in con.execute("PRAGMA table_info(users)")}:
            con.execute("ALTER TABLE users ADD COLUMN seen_changes TEXT")  # 어디까지 본 업데이트 소식인지(app/changes.py)
        columns = {row["name"] for row in con.execute("PRAGMA table_info(conversations)")}
        if "rules_hash" not in columns:
            con.execute("ALTER TABLE conversations ADD COLUMN rules_hash TEXT")
        if "model" not in columns:
            con.execute("ALTER TABLE conversations ADD COLUMN model TEXT")
            con.execute("ALTER TABLE conversations ADD COLUMN effort TEXT")
        if "context_tokens" not in columns:
            con.execute("ALTER TABLE conversations ADD COLUMN context_tokens INTEGER NOT NULL DEFAULT 0")
        # 켜질 때 '답하는 중'으로 남은 것은 앱이 꺼지면서 끊긴 것이다
        con.execute("UPDATE messages SET status='error', note='답하는 중에 앱이 다시 켜졌어요.' WHERE status='streaming'")


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    if _path is None:
        raise RuntimeError("db.init()을 먼저 불러야 해요")
    con = sqlite3.connect(_path, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        with con:
            yield con
    finally:
        con.close()


def rows(sql: str, params: tuple = ()) -> list[dict]:
    with connect() as con:
        return [dict(r) for r in con.execute(sql, params).fetchall()]


def row(sql: str, params: tuple = ()) -> dict | None:
    found = rows(sql, params)
    return found[0] if found else None


def run(sql: str, params: tuple = ()) -> int:
    """고치거나 넣는다. 넣었으면 새 id를, 아니면 바뀐 줄 수를 돌려준다."""
    with connect() as con:
        cursor = con.execute(sql, params)
        return cursor.lastrowid if sql.lstrip().upper().startswith("INSERT") else cursor.rowcount


def get_setting(key: str, default: str = "") -> str:
    found = row("SELECT value FROM settings WHERE key=?", (key,))
    return found["value"] if found else default


def set_setting(key: str, value: str) -> None:
    run("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
