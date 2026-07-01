"""SQLite persistence for Gmail messages already processed."""

from __future__ import annotations

import sqlite3
from pathlib import Path

DB_PATH = Path("data/seen_messages.sqlite")


def init_db(db_path: Path = DB_PATH) -> None:
    """Create the seen-messages table if it does not exist."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS seen_messages (
                message_id TEXT PRIMARY KEY,
                subject TEXT,
                sender TEXT,
                processed_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()


def has_seen(message_id: str, db_path: Path = DB_PATH) -> bool:
    """Return True if this Gmail message ID was processed in a prior run."""
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT 1 FROM seen_messages WHERE message_id = ?",
            (message_id,),
        ).fetchone()
    return row is not None


def mark_seen(
    message_id: str,
    subject: str,
    sender: str,
    db_path: Path = DB_PATH,
) -> None:
    """Record a Gmail message as processed so future runs skip it."""
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO seen_messages (message_id, subject, sender)
            VALUES (?, ?, ?)
            """,
            (message_id, subject, sender),
        )
        conn.commit()
