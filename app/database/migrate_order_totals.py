from __future__ import annotations

from app.models.db import get_connection
from app.utils.db_backup import create_db_backup
from app.utils.logger import get_logger

logger = get_logger("migrate_order_totals")


def migrate_order_totals() -> int:
    create_db_backup("migrate_order_totals", once_key="migrate_order_totals")
    conn = get_connection()
    try:
        cursor = conn.cursor()
        existing_tables = {
            str(row[0])
            for row in cursor.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        if "orders" not in existing_tables or "order_items" not in existing_tables:
            return 0

        cursor.execute(
            """
            SELECT COUNT(1)
            FROM orders o
            WHERE ROUND(COALESCE(o.order_total_amount, 0), 2) <> ROUND(COALESCE((
                SELECT SUM(COALESCE(i.item_amount, 0))
                FROM order_items i
                WHERE i.store_code = o.store_code
                  AND i.platform_order_id = o.platform_order_id
            ), 0), 2)
            """
        )
        mismatch_count = int(cursor.fetchone()[0] or 0)
        if mismatch_count <= 0:
            conn.commit()
            return 0

        cursor.execute(
            """
            UPDATE orders
            SET order_total_amount = ROUND(COALESCE((
                    SELECT SUM(COALESCE(i.item_amount, 0))
                    FROM order_items i
                    WHERE i.store_code = orders.store_code
                      AND i.platform_order_id = orders.platform_order_id
                ), 0), 2),
                updated_at = COALESCE(NULLIF(updated_at, ''), datetime('now', 'localtime'))
            WHERE ROUND(COALESCE(order_total_amount, 0), 2) <> ROUND(COALESCE((
                SELECT SUM(COALESCE(i.item_amount, 0))
                FROM order_items i
                WHERE i.store_code = orders.store_code
                  AND i.platform_order_id = orders.platform_order_id
            ), 0), 2)
            """
        )
        conn.commit()
        logger.warning("Backfilled order_total_amount for %s orders.", mismatch_count)
        return mismatch_count
    finally:
        conn.close()


if __name__ == "__main__":
    migrate_order_totals()
