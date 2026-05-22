import sqlite3

import config.settings as settings
from app.database.db import (
    connect,
    current_write_task_name,
    ensure_database_runtime,
    get_connection,
    get_readonly_connection,
    read_connection,
    serialized_write,
    write_connection,
    write_task,
    WriteTaskBusyError,
)

# Backward-compatible re-export layer. Keep existing imports stable while the
# repository gradually migrates to app.database.db.
DB_PATH = settings.DB_PATH


def ensure_orders_recipient_schema() -> None:
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(orders)")
        columns = {str(row["name"]) for row in cursor.fetchall()}
        required_columns = {
            "recipient_phone": "TEXT DEFAULT ''",
            "address1": "TEXT DEFAULT ''",
            "address2": "TEXT DEFAULT ''",
            "city": "TEXT DEFAULT ''",
            "state": "TEXT DEFAULT ''",
            "postal_code": "TEXT DEFAULT ''",
            "country": "TEXT DEFAULT ''",
        }
        for column_name, column_type in required_columns.items():
            if column_name not in columns:
                cursor.execute(f"ALTER TABLE orders ADD COLUMN {column_name} {column_type}")
        conn.commit()
    finally:
        conn.close()


def ensure_return_reason_schema() -> None:
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS return_order_reasons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                store_code TEXT NOT NULL,
                store_name TEXT NOT NULL,
                return_order_id TEXT NOT NULL,
                return_order_line_number TEXT NOT NULL,
                customer_order_id TEXT DEFAULT '',
                purchase_order_id TEXT DEFAULT '',
                seller_order_id TEXT DEFAULT '',
                sku TEXT DEFAULT '',
                product_name TEXT DEFAULT '',
                refund_mode TEXT DEFAULT '',
                return_type TEXT DEFAULT '',
                refund_channel TEXT DEFAULT '',
                return_channel TEXT DEFAULT '',
                return_reason TEXT DEFAULT '',
                return_description TEXT DEFAULT '',
                current_refund_status TEXT DEFAULT '',
                line_status TEXT DEFAULT '',
                event_tags TEXT DEFAULT '',
                event_descriptions TEXT DEFAULT '',
                total_refund_amount REAL DEFAULT 0,
                unit_price REAL DEFAULT 0,
                line_total REAL DEFAULT 0,
                quantity REAL DEFAULT 0,
                return_order_date TEXT DEFAULT '',
                status_time TEXT DEFAULT '',
                created_at TEXT,
                updated_at TEXT,
                UNIQUE(store_code, return_order_id, return_order_line_number)
            )
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_return_order_reasons_lookup
            ON return_order_reasons(store_code, purchase_order_id, sku)
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_return_order_reasons_return_order
            ON return_order_reasons(return_order_id, return_order_line_number)
            """
        )
        conn.commit()
    finally:
        conn.close()
