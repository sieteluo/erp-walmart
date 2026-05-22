from __future__ import annotations

from app.models.db import get_connection
from app.utils.db_backup import create_db_backup


def migrate_sku_cost_breakdown() -> None:
    create_db_backup(
        "migrate_sku_cost_breakdown",
        once_key="migrate_sku_cost_breakdown",
    )
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(sku_master)")
        columns = {str(row["name"]) for row in cursor.fetchall()}
        if "base_cost_usd" not in columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN base_cost_usd REAL DEFAULT 0")
        if "wfs_total_cost_usd" not in columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN wfs_total_cost_usd REAL DEFAULT 0")
        if "seller_total_cost_usd" not in columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN seller_total_cost_usd REAL DEFAULT 0")
        conn.commit()
    finally:
        conn.close()
