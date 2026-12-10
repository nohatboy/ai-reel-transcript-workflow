"""Deepgram account resolution: dashboard DB first, explicit key fallback.

The dashboard owns the accounts (config page) — the worker and CLI read the
same SQLite file the download queue uses. Keys rotate round-robin by
last_used_at, and auth/quota failures disable an account with a health row.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path


class AccountError(RuntimeError):
    pass


def now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def claim_account(con: sqlite3.Connection) -> sqlite3.Row:
    """Atomically pick the enabled account used longest ago and stamp it.

    Raises AccountError when no enabled account exists (worker should surface
    this as a health row instead of crashing).
    """
    row = con.execute(
        "SELECT account_id, api_key FROM deepgram_accounts WHERE enabled = 1 "
        "ORDER BY COALESCE(last_used_at, ''), account_id LIMIT 1"
    ).fetchone()
    if row is None:
        raise AccountError("no enabled deepgram account — add one in the dashboard config page")
    con.execute(
        "UPDATE deepgram_accounts SET last_used_at = ?, request_count = request_count + 1, updated_at = ? "
        "WHERE account_id = ?",
        (now(), now(), row["account_id"]),
    )
    con.commit()
    return row


def disable_account(con: sqlite3.Connection, account_id: str, reason: str) -> None:
    con.execute(
        "UPDATE deepgram_accounts SET enabled = 0, updated_at = ? WHERE account_id = ?",
        (now(), account_id),
    )
    con.commit()
    # surface in the dashboard's health banner channel
    con.execute(
        "INSERT INTO health (key, value, updated_at) VALUES ('deepgram', ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (f"account {account_id} disabled: {reason}", now()),
    )
    con.commit()


def set_health(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute(
        "INSERT INTO health (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, value, now()),
    )
    con.commit()


def key_from_db(db_path: str | Path) -> str | None:
    """Standalone lookup for the CLI (--db instead of --key)."""
    con = sqlite3.connect(f"file:{Path(db_path)}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        row = con.execute("SELECT api_key FROM deepgram_accounts WHERE enabled = 1 ORDER BY COALESCE(last_used_at, '') LIMIT 1").fetchone()
        return row["api_key"] if row else None
    finally:
        con.close()
