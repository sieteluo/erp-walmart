from __future__ import annotations

from app.models.db import get_connection
from app.utils.db_backup import create_db_backup


def migrate_sku_packaging_fields() -> None:
    create_db_backup(
        "migrate_sku_packaging_fields",
        once_key="migrate_sku_packaging_fields",
    )
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(sku_master)")
        columns = {str(row["name"]) for row in cursor.fetchall()}
        if "package_length_in" not in columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN package_length_in REAL DEFAULT 0")
        if "package_width_in" not in columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN package_width_in REAL DEFAULT 0")
        if "package_height_in" not in columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN package_height_in REAL DEFAULT 0")
        if "product_weight_lb" not in columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN product_weight_lb REAL DEFAULT 0")
        if "chargeable_weight_lb" not in columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN chargeable_weight_lb REAL DEFAULT 0")
        conn.commit()
    finally:
        conn.close()
