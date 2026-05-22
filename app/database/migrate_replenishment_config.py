from __future__ import annotations

import sqlite3

from app.database.db import get_connection
from app.utils.audit_logger import write_audit_report
from app.utils.db_backup import create_db_backup
from app.utils.logger import get_logger

logger = get_logger("migrate_replenishment_config")


DEFAULT_CONFIG_ROWS = [
    ("global", "replenishment_cycle_days", "60", "Default replenishment cycle days"),
    ("global", "target_coverage_stable", "75", "Stable SKU target coverage days"),
    ("global", "target_coverage_growth", "85", "Growth SKU target coverage days"),
    ("global", "target_coverage_low", "55", "Low movement SKU target coverage days"),
    ("global", "target_coverage_declining", "40", "Declining SKU target coverage days"),
    ("global", "target_coverage_new", "45", "New SKU target coverage days"),
    ("global", "target_coverage_clearance", "15", "Clearance SKU target coverage days"),
    ("global", "target_coverage_discontinued", "0", "Discontinued SKU target coverage days"),
    ("global", "allow_clearance_replenishment", "0", "Whether clearance SKUs can be replenished"),
    ("seasonality_keyword", "花园围栏", "1.20", "Garden fence seasonality"),
    ("seasonality_keyword", "garden fence", "1.20", "Garden fence seasonality"),
    ("seasonality_keyword", "户外装饰", "1.20", "Outdoor decoration seasonality"),
    ("seasonality_keyword", "马槽篮", "1.20", "Trough basket seasonality"),
    ("seasonality_keyword", "种植", "1.20", "Planting seasonality"),
    ("seasonality_keyword", "cat tree", "1.00", "Cat furniture seasonality"),
    ("seasonality_keyword", "猫爬", "1.00", "Cat furniture seasonality"),
    ("seasonality_keyword", "猫家具", "1.00", "Cat furniture seasonality"),
    ("clearance_keyword", "清库存", "1", "Clearance keyword"),
    ("refund_reason_keyword", "质量", "quality", "Quality issue keyword"),
    ("refund_reason_keyword", "尺寸", "size", "Size issue keyword"),
    ("refund_reason_keyword", "配件缺失", "missing_parts", "Missing parts keyword"),
    ("refund_reason_keyword", "颜色不符", "color", "Color issue keyword"),
    ("refund_reason_keyword", "描述不符", "mismatch", "Description mismatch keyword"),
]


def init_replenishment_config() -> None:
    create_db_backup("migrate_replenishment_config", once_key="migrate_replenishment_config")
    conn = get_connection()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS replenishment_config (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                config_type TEXT NOT NULL,
                config_key TEXT NOT NULL,
                config_value TEXT NOT NULL DEFAULT '',
                remark TEXT DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
                UNIQUE(config_type, config_key)
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_replenishment_config_type_key
            ON replenishment_config(config_type, config_key)
            """
        )
        conn.executemany(
            """
            INSERT INTO replenishment_config (config_type, config_key, config_value, remark)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(config_type, config_key) DO NOTHING
            """,
            DEFAULT_CONFIG_ROWS,
        )
        conn.commit()
    except Exception as exc:
        write_audit_report("migrate_replenishment_config_failed", {"error": str(exc)})
        logger.exception("Failed to migrate replenishment_config")
        raise
    finally:
        conn.close()


def migrate_replenishment_tables() -> None:
    init_replenishment_config()


def migrate_replenishment_config() -> None:
    init_replenishment_config()


if __name__ == "__main__":
    init_replenishment_config()
