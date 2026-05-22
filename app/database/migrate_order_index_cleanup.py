from __future__ import annotations

from app.models.db import get_connection
from app.utils.db_backup import create_db_backup
from app.utils.logger import get_logger

logger = get_logger("migrate_order_index_cleanup")


def migrate_order_index_cleanup() -> None:
    create_db_backup("migrate_order_index_cleanup", once_key="migrate_order_index_cleanup")
    conn = get_connection()
    try:
        cursor = conn.cursor()
        existing_indexes = {
            str(row["name"])
            for row in cursor.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'orders'"
            ).fetchall()
        }

        if "idx_orders_unique_store_platform" in existing_indexes:
            cursor.execute("DROP INDEX IF EXISTS idx_orders_unique_store_platform")
            logger.info("Dropped redundant orders index: idx_orders_unique_store_platform")

        # sqlite_autoindex_* indexes created by historical table-level UNIQUE constraints
        # cannot be dropped safely without rebuilding the table. Leave them untouched here.
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    migrate_order_index_cleanup()
