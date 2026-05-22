import sqlite3

import config.settings as settings
from app.database.db import get_connection
from app.utils.audit_logger import write_audit_report
from app.utils.db_backup import create_db_backup
from app.utils.logger import get_logger

logger = get_logger("migrate_inventory_wfs")
DB_PATH = settings.DB_PATH


INVENTORY_WFS_EXTRA_COLUMNS = {
    "wfs_inbound_units": "REAL DEFAULT 0",
    "manual_inbound_units": "REAL DEFAULT 0",
    "overseas_warehouse_qty": "REAL DEFAULT 0",
    "first_leg_inbound_qty": "REAL DEFAULT 0",
    "nearest_arrival_date": "TEXT",
    "final_arrival_date": "TEXT",
    "production_cycle_days": "REAL DEFAULT 0",
    "shipping_lead_days": "REAL DEFAULT 0",
}


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    cursor = conn.execute(f"PRAGMA table_info({table_name})")
    return {str(row[1]) for row in cursor.fetchall()}


def _add_missing_columns(conn: sqlite3.Connection, table_name: str, columns: dict[str, str]) -> None:
    existing_columns = _table_columns(conn, table_name)
    for column_name, column_sql in columns.items():
        if column_name not in existing_columns:
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_sql}")


def _sync_inventory_wfs_inbound_columns(conn: sqlite3.Connection) -> None:
    columns = _table_columns(conn, "inventory_wfs")
    if "wfs_inbound_units" not in columns or "manual_inbound_units" not in columns:
        return

    conn.execute(
        """
        UPDATE inventory_wfs
        SET wfs_inbound_units = COALESCE(wfs_inbound_units, inbound_units, 0),
            manual_inbound_units = COALESCE(manual_inbound_units, 0)
        """
    )
    conn.execute(
        """
        UPDATE inventory_wfs
        SET inbound_units = COALESCE(wfs_inbound_units, 0)
        """
    )


def ensure_inventory_wfs_table() -> None:
    create_db_backup("migrate_inventory_wfs", once_key="migrate_inventory_wfs")
    conn = get_connection()
    try:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS inventory_wfs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                store_code TEXT NOT NULL,
                store_name TEXT NOT NULL,
                sku TEXT NOT NULL,
                item_id TEXT,
                product_name_cn TEXT,
                daily_sales REAL DEFAULT 0,
                daily_units_sold REAL DEFAULT 0,
                available_units REAL DEFAULT 0,
                reserved_units REAL DEFAULT 0,
                inbound_units REAL DEFAULT 0,
                wfs_inbound_units REAL DEFAULT 0,
                manual_inbound_units REAL DEFAULT 0,
                unavailable_units REAL DEFAULT 0,
                days_of_supply REAL DEFAULT 0,
                out_of_stock_date TEXT,
                sell_through_rate REAL DEFAULT 0,
                local_available_qty REAL DEFAULT 0,
                total_available_qty REAL DEFAULT 0,
                sales_group TEXT,
                launch_date TEXT,
                remark TEXT,
                updated_at TEXT,
                UNIQUE(store_code, sku)
            );

            CREATE TABLE IF NOT EXISTS inventory_snapshot (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                store TEXT,
                store_code TEXT,
                sku TEXT NOT NULL,
                item_id TEXT,
                product_name_cn TEXT,
                launch_date TEXT,
                available_units REAL DEFAULT 0,
                reserved_units REAL DEFAULT 0,
                inbound_units REAL DEFAULT 0,
                local_available_qty REAL DEFAULT 0,
                overseas_warehouse_qty REAL DEFAULT 0,
                first_leg_inbound_qty REAL DEFAULT 0,
                total_inbound_qty REAL DEFAULT 0,
                nearest_arrival_date TEXT,
                final_arrival_date TEXT,
                daily_units_7d REAL DEFAULT 0,
                daily_units_30d REAL DEFAULT 0,
                tacos REAL DEFAULT 0,
                unit_profit_usd REAL DEFAULT 0,
                listing_quality REAL DEFAULT 0,
                production_cycle_days REAL DEFAULT 0,
                shipping_lead_days REAL DEFAULT 0,
                remark TEXT,
                created_at TEXT,
                updated_at TEXT,
                UNIQUE(store_code, sku)
            );

            CREATE INDEX IF NOT EXISTS idx_inventory_wfs_store_code
            ON inventory_wfs(store_code);

            CREATE INDEX IF NOT EXISTS idx_inventory_wfs_sku
            ON inventory_wfs(sku);

            CREATE INDEX IF NOT EXISTS idx_inventory_wfs_sales_group
            ON inventory_wfs(sales_group);

            CREATE INDEX IF NOT EXISTS idx_inventory_snapshot_store_sku
            ON inventory_snapshot(store_code, sku);
        """)
        _add_missing_columns(conn, "inventory_wfs", INVENTORY_WFS_EXTRA_COLUMNS)
        _sync_inventory_wfs_inbound_columns(conn)

        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT COUNT(1)
            FROM (
                SELECT 1
                FROM inventory_wfs
                WHERE COALESCE(TRIM(store_code), '') <> ''
                  AND COALESCE(TRIM(sku), '') <> ''
                GROUP BY store_code, sku
                HAVING COUNT(*) > 1
            )
            """
        )
        duplicate_groups = int(cursor.fetchone()[0] or 0)
        if duplicate_groups == 0:
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_inventory_wfs_unique_store_sku
                ON inventory_wfs(store_code, sku)
                """
            )
        else:
            cursor.execute(
                """
                SELECT store_code,
                       sku,
                       COUNT(*) AS duplicate_count,
                       MIN(updated_at) AS earliest_updated_at,
                       MAX(updated_at) AS latest_updated_at
                FROM inventory_wfs
                WHERE COALESCE(TRIM(store_code), '') <> ''
                  AND COALESCE(TRIM(sku), '') <> ''
                GROUP BY store_code, sku
                HAVING COUNT(*) > 1
                ORDER BY duplicate_count DESC, store_code ASC, sku ASC
                LIMIT 200
                """
            )
            audit_path = write_audit_report(
                "inventory_wfs_duplicate_groups",
                {
                    "duplicate_group_count": duplicate_groups,
                    "sample_groups": [dict(row) for row in cursor.fetchall()],
                },
            )
            logger.warning(
                "inventory_wfs has %s duplicate store_code+sku groups. Unique index creation skipped. Audit: %s",
                duplicate_groups,
                audit_path,
            )
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    ensure_inventory_wfs_table()
