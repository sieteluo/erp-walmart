from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from app.database.db import get_connection
from app.utils.backup_cleanup import apply_cleanup_plan, build_cleanup_plan
from app.utils.logger import get_logger
from config.settings import (
    BACKUP_DIR,
    BACKUP_RETENTION_PER_REASON,
    BACKUP_RETENTION_RECENT_DAYS,
    DB_PATH,
)


_PROCESS_BACKUP_KEYS: set[str] = set()
logger = get_logger("db_backup")


def create_db_backup(reason: str, once_key: str | None = None) -> str:
    key = str(once_key or "").strip()
    if key and key in _PROCESS_BACKUP_KEYS:
        return ""

    source_path = Path(DB_PATH)
    if not source_path.exists():
        return ""

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_reason = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in str(reason or "manual"))
    backup_path = Path(BACKUP_DIR) / f"{timestamp}_{safe_reason}.db"

    source_conn = get_connection(path=source_path)
    target_conn = get_connection(path=backup_path)
    try:
        source_conn.backup(target_conn)
    finally:
        target_conn.close()
        source_conn.close()

    try:
        plan = build_cleanup_plan(
            root=Path(BACKUP_DIR),
            keep_recent_days=BACKUP_RETENTION_RECENT_DAYS,
            keep_per_reason=BACKUP_RETENTION_PER_REASON,
        )
        result = apply_cleanup_plan(plan)
        if result["deleted_files"] > 0:
            logger.info(
                "Cleaned backup directory after backup creation: deleted=%s freed_mb=%.2f",
                result["deleted_files"],
                result["freed_bytes"] / 1024 / 1024,
            )
    except Exception:
        logger.exception("Backup cleanup failed after creating %s", backup_path.name)

    if key:
        _PROCESS_BACKUP_KEYS.add(key)
    return str(backup_path)
