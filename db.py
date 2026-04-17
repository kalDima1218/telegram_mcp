import sqlite3
from contextlib import contextmanager
from typing import Iterator


SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    chat_id       INTEGER PRIMARY KEY,
    title         TEXT,
    type          TEXT CHECK(type IN ('private', 'group')),
    manual_prompt TEXT,
    added_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    enabled       INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS chat_notes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id    INTEGER NOT NULL REFERENCES chats(chat_id) ON DELETE CASCADE,
    note       TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id     INTEGER NOT NULL,
    message_id  INTEGER NOT NULL,
    sender_id   INTEGER,
    sender_name TEXT,
    text        TEXT,
    reply_to    INTEGER,
    timestamp   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(chat_id, message_id)
);

CREATE INDEX IF NOT EXISTS idx_messages_chat_ts ON messages(chat_id, timestamp DESC);

CREATE TABLE IF NOT EXISTS pending_replies (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id      INTEGER NOT NULL,
    message_id   INTEGER NOT NULL,
    trigger_type TEXT CHECK(trigger_type IN ('mention', 'reply')),
    status       TEXT DEFAULT 'pending' CHECK(status IN ('pending', 'processing', 'done', 'skipped')),
    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    processed_at TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_pending_status ON pending_replies(status, created_at);

CREATE TABLE IF NOT EXISTS outgoing (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id       INTEGER NOT NULL,
    text          TEXT NOT NULL,
    reply_to      INTEGER,
    pending_id    INTEGER REFERENCES pending_replies(id),
    status        TEXT DEFAULT 'queued' CHECK(status IN ('queued', 'sent', 'failed')),
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    sent_at       TIMESTAMP,
    error_message TEXT
);

CREATE INDEX IF NOT EXISTS idx_outgoing_status ON outgoing(status, created_at);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def init_db(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    conn.executescript("PRAGMA foreign_keys = ON;")
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()


@contextmanager
def connect(db_path: str) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def add_chat(
    db_path: str,
    chat_id: int,
    title: str,
    type_: str,
    manual_prompt: str | None = None,
) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO chats (chat_id, title, type, manual_prompt)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                title = excluded.title,
                type = excluded.type,
                manual_prompt = COALESCE(excluded.manual_prompt, chats.manual_prompt),
                enabled = 1
            """,
            (chat_id, title, type_, manual_prompt),
        )


def get_chat(db_path: str, chat_id: int) -> dict | None:
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM chats WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        return dict(row) if row else None


def list_chats(db_path: str, include_disabled: bool = False) -> list[dict]:
    with connect(db_path) as conn:
        if include_disabled:
            rows = conn.execute("SELECT * FROM chats ORDER BY added_at").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM chats WHERE enabled = 1 ORDER BY added_at"
            ).fetchall()
        return [dict(r) for r in rows]


def remove_chat(db_path: str, chat_id: int) -> None:
    with connect(db_path) as conn:
        conn.execute("DELETE FROM chats WHERE chat_id = ?", (chat_id,))


def set_chat_enabled(db_path: str, chat_id: int, enabled: bool) -> None:
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE chats SET enabled = ? WHERE chat_id = ?",
            (1 if enabled else 0, chat_id),
        )


def update_manual_prompt(db_path: str, chat_id: int, prompt: str) -> None:
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE chats SET manual_prompt = ? WHERE chat_id = ?",
            (prompt, chat_id),
        )


def insert_message(
    db_path: str,
    chat_id: int,
    message_id: int,
    sender_id: int | None,
    sender_name: str | None,
    text: str | None,
    reply_to: int | None,
) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO messages
                (chat_id, message_id, sender_id, sender_name, text, reply_to)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (chat_id, message_id, sender_id, sender_name, text, reply_to),
        )


def get_message(db_path: str, chat_id: int, message_id: int) -> dict | None:
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM messages WHERE chat_id = ? AND message_id = ?",
            (chat_id, message_id),
        ).fetchone()
        return dict(row) if row else None


def get_recent_messages(db_path: str, chat_id: int, limit: int = 30) -> list[dict]:
    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM messages
            WHERE chat_id = ?
            ORDER BY timestamp DESC, id DESC
            LIMIT ?
            """,
            (chat_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def update_message_text(db_path: str, chat_id: int, message_id: int, text: str) -> None:
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE messages SET text = ? WHERE chat_id = ? AND message_id = ?",
            (text, chat_id, message_id),
        )


def enqueue_pending(
    db_path: str, chat_id: int, message_id: int, trigger_type: str
) -> int:
    with connect(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO pending_replies (chat_id, message_id, trigger_type)
            VALUES (?, ?, ?)
            """,
            (chat_id, message_id, trigger_type),
        )
        return cur.lastrowid


def list_pending(db_path: str, limit: int = 10) -> list[dict]:
    with connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM pending_replies
            WHERE status = 'pending'
            ORDER BY created_at ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def mark_pending_processing(db_path: str, pending_id: int) -> None:
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE pending_replies SET status = 'processing' WHERE id = ?",
            (pending_id,),
        )


def mark_pending_done(db_path: str, pending_id: int) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """
            UPDATE pending_replies
            SET status = 'done', processed_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (pending_id,),
        )


def mark_pending_skipped(db_path: str, pending_id: int, reason: str | None = None) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """
            UPDATE pending_replies
            SET status = 'skipped', processed_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (pending_id,),
        )


def add_chat_note(db_path: str, chat_id: int, note: str) -> int:
    with connect(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO chat_notes (chat_id, note) VALUES (?, ?)",
            (chat_id, note),
        )
        return cur.lastrowid


def list_chat_notes(db_path: str, chat_id: int) -> list[dict]:
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM chat_notes WHERE chat_id = ? ORDER BY created_at",
            (chat_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def update_chat_note(db_path: str, note_id: int, new_text: str) -> None:
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE chat_notes SET note = ? WHERE id = ?",
            (new_text, note_id),
        )


def delete_chat_note(db_path: str, note_id: int) -> None:
    with connect(db_path) as conn:
        conn.execute("DELETE FROM chat_notes WHERE id = ?", (note_id,))


def enqueue_outgoing(
    db_path: str,
    chat_id: int,
    text: str,
    reply_to: int | None,
    pending_id: int | None,
) -> int:
    with connect(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO outgoing (chat_id, text, reply_to, pending_id)
            VALUES (?, ?, ?, ?)
            """,
            (chat_id, text, reply_to, pending_id),
        )
        return cur.lastrowid


def get_next_outgoing(db_path: str) -> dict | None:
    with connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT * FROM outgoing
            WHERE status = ?
            ORDER BY created_at ASC, id ASC
            LIMIT 1
            """,
            ("queued",),
        ).fetchone()
        return dict(row) if row else None


def mark_outgoing_sent(db_path: str, outgoing_id: int) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """
            UPDATE outgoing
            SET status = 'sent', sent_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (outgoing_id,),
        )


def mark_outgoing_failed(db_path: str, outgoing_id: int, error: str) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """
            UPDATE outgoing
            SET status = 'failed', error_message = ?
            WHERE id = ?
            """,
            (error, outgoing_id),
        )


def set_setting(db_path: str, key: str, value: str) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )


def get_setting(db_path: str, key: str, default: str | None = None) -> str | None:
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else default
