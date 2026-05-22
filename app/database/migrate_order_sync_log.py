from app.models.db import get_connection
from app.utils.db_backup import create_db_backup


def migrate_order_sync_log() -> None:
    create_db_backup("migrate_order_sync_log", once_key="migrate_order_sync_log")
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS order_sync_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id TEXT NOT NULL,
                store_code TEXT NOT NULL,
                store_name TEXT NOT NULL,
                requested_range_start TEXT,
                requested_range_end TEXT,
                new_order_count INTEGER DEFAULT 0,
                updated_order_count INTEGER DEFAULT 0,
                conflict_order_count INTEGER DEFAULT 0,
                failed_order_count INTEGER DEFAULT 0,
                status TEXT DEFAULT 'success',
                error_message TEXT,
                created_at TEXT
            )
            """
        )
        try:
            cursor.execute("ALTER TABLE order_sync_log ADD COLUMN conflict_order_count INTEGER DEFAULT 0")
        except Exception:
            pass
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_order_sync_log_store_created
            ON order_sync_log(store_code, created_at DESC)
            """
        )
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    migrate_order_sync_log()
