from __future__ import annotations

import json

from app.models.db import get_connection
from app.utils.audit_logger import write_audit_report
from app.utils.db_backup import create_db_backup
from app.utils.logger import get_logger

logger = get_logger("migrate_orders_uniqueness")

ORDER_TEXT_FIELDS = (
    "store_name",
    "purchase_order_id",
    "order_type",
    "payment_time",
    "ship_deadline",
    "ship_time",
    "delivery_date",
    "customer_name",
    "shipping_method",
    "tracking_number",
    "order_status",
)


def _safe_str(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _safe_float(value) -> float:
    try:
        if value in ("", None):
            return 0.0
        return float(str(value).strip().replace(",", ""))
    except Exception:
        return 0.0


def _has_text(value) -> bool:
    return _safe_str(value) != ""


def _order_score(order_row: dict) -> tuple[int, str, str, int]:
    text_score = sum(1 for field in ORDER_TEXT_FIELDS if _has_text(order_row.get(field)))
    amount_score = 1 if _safe_float(order_row.get("order_total_amount")) > 0 else 0
    updated_at = _safe_str(order_row.get("updated_at"))
    created_at = _safe_str(order_row.get("created_at"))
    return (
        text_score + amount_score,
        updated_at,
        created_at,
        int(order_row.get("id") or 0),
    )


def _merge_order_rows(primary_row: dict, candidate_row: dict) -> dict:
    merged = dict(primary_row)
    for field in ORDER_TEXT_FIELDS:
        if not _has_text(merged.get(field)) and _has_text(candidate_row.get(field)):
            merged[field] = _safe_str(candidate_row.get(field))

    primary_amount = _safe_float(merged.get("order_total_amount"))
    candidate_amount = _safe_float(candidate_row.get("order_total_amount"))
    if candidate_amount > primary_amount:
        merged["order_total_amount"] = candidate_amount

    return merged


def _ensure_conflict_table(cursor) -> None:
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS order_store_conflicts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            platform_order_id TEXT NOT NULL,
            purchase_order_id TEXT,
            existing_store_code TEXT NOT NULL,
            existing_store_name TEXT,
            incoming_store_code TEXT NOT NULL,
            incoming_store_name TEXT,
            source_module TEXT NOT NULL,
            source_batch_id TEXT,
            resolution TEXT NOT NULL DEFAULT 'blocked',
            detail_json TEXT,
            created_at TEXT NOT NULL
        )
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_order_store_conflicts_platform
        ON order_store_conflicts(platform_order_id, created_at DESC)
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_order_store_conflicts_incoming_store
        ON order_store_conflicts(incoming_store_code, created_at DESC)
        """
    )


def _record_cleanup_conflict(cursor, kept_order: dict, dropped_order: dict) -> None:
    detail = {
        "kept_order": kept_order,
        "dropped_order": dropped_order,
    }
    cursor.execute(
        """
        INSERT INTO order_store_conflicts (
            platform_order_id,
            purchase_order_id,
            existing_store_code,
            existing_store_name,
            incoming_store_code,
            incoming_store_name,
            source_module,
            source_batch_id,
            resolution,
            detail_json,
            created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now', 'localtime'))
        """,
        (
            _safe_str(kept_order.get("platform_order_id")),
            _safe_str(kept_order.get("purchase_order_id") or dropped_order.get("purchase_order_id")),
            _safe_str(kept_order.get("store_code")),
            _safe_str(kept_order.get("store_name")),
            _safe_str(dropped_order.get("store_code")),
            _safe_str(dropped_order.get("store_name")),
            "migrate_orders_uniqueness",
            "",
            "cleanup_merged",
            json.dumps(detail, ensure_ascii=False, indent=2),
        ),
    )


def _move_missing_items_to_canonical(cursor, kept_order: dict, dropped_order: dict) -> None:
    cursor.execute(
        """
        SELECT *
        FROM order_items
        WHERE store_code = ? AND platform_order_id = ?
        ORDER BY id ASC
        """,
        (_safe_str(dropped_order.get("store_code")), _safe_str(dropped_order.get("platform_order_id"))),
    )
    dropped_items = [dict(row) for row in cursor.fetchall()]
    for item in dropped_items:
        line_no = _safe_str(item.get("line_no"))
        sku = _safe_str(item.get("sku"))
        cursor.execute(
            """
            SELECT id
            FROM order_items
            WHERE store_code = ?
              AND platform_order_id = ?
              AND COALESCE(line_no, '') = ?
              AND COALESCE(sku, '') = ?
            LIMIT 1
            """,
            (
                _safe_str(kept_order.get("store_code")),
                _safe_str(kept_order.get("platform_order_id")),
                line_no,
                sku,
            ),
        )
        existing_item = cursor.fetchone()
        if existing_item:
            cursor.execute("DELETE FROM order_items WHERE id = ?", (int(item["id"]),))
            continue

        cursor.execute(
            """
            UPDATE order_items
            SET store_code = ?,
                store_name = ?
            WHERE id = ?
            """,
            (
                _safe_str(kept_order.get("store_code")),
                _safe_str(kept_order.get("store_name")),
                int(item["id"]),
            ),
        )


def _cleanup_cross_store_duplicates(cursor) -> tuple[int, str | None]:
    cursor.execute(
        """
        SELECT *
        FROM orders
        WHERE COALESCE(TRIM(platform_order_id), '') <> ''
        ORDER BY platform_order_id ASC, id ASC
        """
    )
    rows = [dict(row) for row in cursor.fetchall()]
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        grouped.setdefault(_safe_str(row.get("platform_order_id")), []).append(row)

    duplicate_groups = []
    resolved_count = 0

    for platform_order_id, group_rows in grouped.items():
        distinct_stores = {(_safe_str(row.get("store_code")), _safe_str(row.get("store_name"))) for row in group_rows}
        if len(group_rows) <= 1 or len(distinct_stores) <= 1:
            continue

        duplicate_groups.append(
            {
                "platform_order_id": platform_order_id,
                "stores": sorted([store_code for store_code, _ in distinct_stores if store_code]),
                "rows": group_rows,
            }
        )

        canonical = max(group_rows, key=_order_score)
        merged_canonical = dict(canonical)
        dropped_rows = [row for row in group_rows if int(row["id"]) != int(canonical["id"])]

        for dropped_row in dropped_rows:
            merged_canonical = _merge_order_rows(merged_canonical, dropped_row)

        cursor.execute(
            """
            UPDATE orders
            SET store_name = ?,
                purchase_order_id = ?,
                order_type = ?,
                payment_time = ?,
                ship_deadline = ?,
                ship_time = ?,
                delivery_date = ?,
                customer_name = ?,
                shipping_method = ?,
                tracking_number = ?,
                order_status = ?,
                order_total_amount = ?,
                updated_at = CASE
                    WHEN COALESCE(updated_at, '') = '' THEN datetime('now', 'localtime')
                    ELSE updated_at
                END
            WHERE id = ?
            """,
            (
                _safe_str(merged_canonical.get("store_name")),
                _safe_str(merged_canonical.get("purchase_order_id")),
                _safe_str(merged_canonical.get("order_type")),
                _safe_str(merged_canonical.get("payment_time")),
                _safe_str(merged_canonical.get("ship_deadline")),
                _safe_str(merged_canonical.get("ship_time")),
                _safe_str(merged_canonical.get("delivery_date")),
                _safe_str(merged_canonical.get("customer_name")),
                _safe_str(merged_canonical.get("shipping_method")),
                _safe_str(merged_canonical.get("tracking_number")),
                _safe_str(merged_canonical.get("order_status")),
                _safe_float(merged_canonical.get("order_total_amount")),
                int(canonical["id"]),
            ),
        )

        for dropped_row in dropped_rows:
            _move_missing_items_to_canonical(cursor, merged_canonical, dropped_row)
            _record_cleanup_conflict(cursor, merged_canonical, dropped_row)
            cursor.execute("DELETE FROM orders WHERE id = ?", (int(dropped_row["id"]),))
            resolved_count += 1

    audit_path = None
    if duplicate_groups:
        audit_path = write_audit_report(
            "orders_cross_store_duplicate_cleanup",
            {
                "duplicate_group_count": len(duplicate_groups),
                "resolved_order_count": resolved_count,
                "sample_groups": duplicate_groups[:200],
            },
        )

    return resolved_count, audit_path


def migrate_orders_uniqueness() -> None:
    create_db_backup("migrate_orders_uniqueness", once_key="migrate_orders_uniqueness")
    conn = get_connection()
    try:
        cursor = conn.cursor()
        _ensure_conflict_table(cursor)

        resolved_count, audit_path = _cleanup_cross_store_duplicates(cursor)
        if resolved_count:
            logger.warning(
                "Resolved %s cross-store duplicate orders before creating the global unique index. Audit: %s",
                resolved_count,
                audit_path or "",
            )

        cursor.execute(
            """
            SELECT COUNT(1)
            FROM (
                SELECT 1
                FROM orders
                WHERE COALESCE(TRIM(platform_order_id), '') <> ''
                GROUP BY platform_order_id
                HAVING COUNT(*) > 1
            )
            """
        )
        remaining_duplicate_groups = int(cursor.fetchone()[0] or 0)
        if remaining_duplicate_groups > 0:
            cursor.execute(
                """
                SELECT platform_order_id,
                       GROUP_CONCAT(store_code, ',') AS store_codes,
                       COUNT(*) AS duplicate_count
                FROM orders
                WHERE COALESCE(TRIM(platform_order_id), '') <> ''
                GROUP BY platform_order_id
                HAVING COUNT(*) > 1
                ORDER BY duplicate_count DESC, platform_order_id ASC
                LIMIT 200
                """
            )
            remaining_audit = write_audit_report(
                "orders_global_duplicate_groups_remaining",
                {
                    "duplicate_group_count": remaining_duplicate_groups,
                    "sample_groups": [dict(row) for row in cursor.fetchall()],
                },
            )
            logger.warning(
                "Global platform_order_id duplicates still exist after cleanup. Index creation skipped. Audit: %s",
                remaining_audit,
            )
        else:
            cursor.execute("DROP INDEX IF EXISTS idx_orders_unique_platform")
            cursor.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_unique_platform
                ON orders(platform_order_id)
                """
            )

        cursor.execute(
            """
            SELECT COUNT(1)
            FROM (
                SELECT 1
                FROM order_items
                WHERE COALESCE(TRIM(store_code), '') <> ''
                  AND COALESCE(TRIM(platform_order_id), '') <> ''
                GROUP BY store_code, platform_order_id, COALESCE(line_no, ''), COALESCE(sku, '')
                HAVING COUNT(*) > 1
            )
            """
        )
        duplicate_item_groups = int(cursor.fetchone()[0] or 0)

        if duplicate_item_groups == 0:
            cursor.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_items_unique_line
                ON order_items(store_code, platform_order_id, line_no, sku)
                """
            )
        else:
            cursor.execute(
                """
                SELECT store_code,
                       platform_order_id,
                       COALESCE(line_no, '') AS line_no,
                       COALESCE(sku, '') AS sku,
                       COUNT(*) AS duplicate_count
                FROM order_items
                WHERE COALESCE(TRIM(store_code), '') <> ''
                  AND COALESCE(TRIM(platform_order_id), '') <> ''
                GROUP BY store_code, platform_order_id, COALESCE(line_no, ''), COALESCE(sku, '')
                HAVING COUNT(*) > 1
                ORDER BY duplicate_count DESC, store_code ASC, platform_order_id ASC
                LIMIT 200
                """
            )
            items_audit_path = write_audit_report(
                "order_items_duplicate_groups",
                {
                    "duplicate_group_count": duplicate_item_groups,
                    "sample_groups": [dict(row) for row in cursor.fetchall()],
                },
            )
            logger.warning(
                "order_items still contains duplicate lines. Unique index creation skipped. Audit: %s",
                items_audit_path,
            )

        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    migrate_orders_uniqueness()
