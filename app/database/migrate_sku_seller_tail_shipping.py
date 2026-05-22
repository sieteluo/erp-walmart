from __future__ import annotations

from app.models.db import get_connection
from app.utils.db_backup import create_db_backup


def migrate_sku_seller_tail_shipping() -> None:
    create_db_backup(
        "migrate_sku_seller_tail_shipping",
        once_key="migrate_sku_seller_tail_shipping",
    )
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(sku_master)")
        columns = {str(row["name"]) for row in cursor.fetchall()}
        if "seller_tail_shipping_usd" not in columns:
            cursor.execute(
                "ALTER TABLE sku_master ADD COLUMN seller_tail_shipping_usd REAL DEFAULT 0"
            )
        conn.commit()
    finally:
        conn.close()
