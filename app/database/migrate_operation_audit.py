from app.models.db import get_connection
from app.utils.db_backup import create_db_backup


def migrate_operation_audit() -> None:
    create_db_backup("migrate_operation_audit", once_key="migrate_operation_audit")
    conn = get_connection()
    try:
        cursor = conn.cursor()

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS operation_rollback_snapshot (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                operation_type TEXT NOT NULL,
                module_name TEXT NOT NULL,
                target_id TEXT,
                batch_id TEXT,
                store_code TEXT,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_operation_snapshot_batch
            ON operation_rollback_snapshot(batch_id)
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_operation_snapshot_target
            ON operation_rollback_snapshot(module_name, target_id)
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS operation_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                module_name TEXT NOT NULL,
                operation_type TEXT NOT NULL,
                target_id TEXT,
                batch_id TEXT,
                store_code TEXT,
                status TEXT NOT NULL,
                summary TEXT,
                detail_json TEXT,
                rollback_snapshot_id INTEGER,
                created_at TEXT NOT NULL
            )
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_operation_audit_module_created
            ON operation_audit_log(module_name, created_at DESC)
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_operation_audit_batch
            ON operation_audit_log(batch_id)
            """
        )
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    migrate_operation_audit()
