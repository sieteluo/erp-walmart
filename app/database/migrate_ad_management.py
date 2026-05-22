from app.models.db import get_connection
from app.utils.db_backup import create_db_backup


def ensure_ad_management_tables() -> None:
    create_db_backup("migrate_ad_management", once_key="migrate_ad_management")
    conn = get_connection()
    try:
        cursor = conn.cursor()

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS ad_import_batches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id TEXT NOT NULL UNIQUE,
                store_code TEXT NOT NULL,
                store_name TEXT NOT NULL,
                source_file TEXT NOT NULL,
                file_hash TEXT NOT NULL,
                row_count INTEGER DEFAULT 0,
                start_date TEXT,
                end_date TEXT,
                created_at TEXT
            )
            """
        )
        cursor.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_ad_import_batches_store_hash
            ON ad_import_batches(store_code, file_hash)
            """
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS ad_data (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id TEXT NOT NULL,
                store_code TEXT NOT NULL,
                store_name TEXT NOT NULL,
                report_date TEXT NOT NULL,
                sku TEXT,
                item_id TEXT,
                ad_spend REAL DEFAULT 0,
                ad_sales REAL DEFAULT 0,
                ad_orders REAL DEFAULT 0,
                impressions REAL DEFAULT 0,
                clicks REAL DEFAULT 0,
                campaign_name TEXT,
                campaign_id TEXT,
                ad_type TEXT,
                allocation_status TEXT DEFAULT '',
                source_file TEXT,
                created_at TEXT
            )
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ad_data_store_date
            ON ad_data(store_code, report_date)
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ad_data_store_sku
            ON ad_data(store_code, sku)
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ad_data_store_item
            ON ad_data(store_code, item_id)
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_ad_data_batch
            ON ad_data(batch_id)
            """
        )

        existing_columns = {
            row["name"]
            for row in cursor.execute("PRAGMA table_info(order_items)").fetchall()
        }
        column_defs = {
            "ad_cost": "REAL DEFAULT 0",
            # Deprecated legacy fields; retained only so old databases and rollback snapshots remain readable.
            "real_profit": "REAL DEFAULT 0",
            "real_margin": "REAL DEFAULT 0",
            "ad_batch_id": "TEXT",
        }
        for column_name, column_def in column_defs.items():
            if column_name not in existing_columns:
                cursor.execute(f"ALTER TABLE order_items ADD COLUMN {column_name} {column_def}")

        conn.commit()
    finally:
        conn.close()
