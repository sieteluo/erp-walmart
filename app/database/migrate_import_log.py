from app.models.db import get_connection
from app.utils.db_backup import create_db_backup
from app.utils.logger import get_logger

logger = get_logger("migrate_import_log")


def migrate_import_log() -> None:
    create_db_backup("migrate_import_log", once_key="migrate_import_log")
    conn = get_connection()
    try:
        cursor = conn.cursor()

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS import_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id TEXT,
                store_code TEXT,
                store_name TEXT,
                file_name TEXT,
                file_path TEXT,
                import_type TEXT,
                inserted_orders INTEGER DEFAULT 0,
                updated_orders INTEGER DEFAULT 0,
                inserted_items INTEGER DEFAULT 0,
                skipped_items INTEGER DEFAULT 0,
                status TEXT,
                error_message TEXT,
                created_at TEXT
            )
            """
        )

        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_import_log_batch_id
            ON import_log(batch_id)
            """
        )

        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_import_log_store_code
            ON import_log(store_code)
            """
        )

        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_import_log_created_at
            ON import_log(created_at)
            """
        )

        conn.commit()
        logger.info("import_log table migration completed.")
    finally:
        conn.close()


if __name__ == "__main__":
    migrate_import_log()
