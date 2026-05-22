from __future__ import annotations

from collections.abc import Callable

from app.models.db import get_connection


def ensure_migration_meta_table() -> None:
    conn = get_connection()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS migration_meta (
                migration_key TEXT PRIMARY KEY,
                executed_at TEXT NOT NULL
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def has_migration_run(migration_key: str) -> bool:
    ensure_migration_meta_table()
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT 1 FROM migration_meta WHERE migration_key = ? LIMIT 1",
            (migration_key,),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def mark_migration_run(migration_key: str) -> None:
    ensure_migration_meta_table()
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO migration_meta (migration_key, executed_at)
            VALUES (?, datetime('now', 'localtime'))
            """,
            (migration_key,),
        )
        conn.commit()
    finally:
        conn.close()


def run_migration_once(migration_key: str, migrate: Callable[[], None]) -> bool:
    if has_migration_run(migration_key):
        return False

    migrate()
    mark_migration_run(migration_key)
    return True
