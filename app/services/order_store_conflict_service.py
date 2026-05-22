from __future__ import annotations

import json
from datetime import datetime


class OrderStoreConflictService:
    @staticmethod
    def _safe_str(value) -> str:
        if value is None:
            return ""
        return str(value).strip()

    @classmethod
    def find_cross_store_conflict(cls, cursor, platform_order_id: str, store_code: str) -> dict | None:
        normalized_platform_order_id = cls._safe_str(platform_order_id)
        normalized_store_code = cls._safe_str(store_code)
        if not normalized_platform_order_id or not normalized_store_code:
            return None

        cursor.execute(
            """
            SELECT *
            FROM orders
            WHERE platform_order_id = ?
              AND store_code <> ?
            ORDER BY datetime(COALESCE(updated_at, '')) DESC,
                     datetime(COALESCE(created_at, '')) DESC,
                     id DESC
            LIMIT 1
            """,
            (normalized_platform_order_id, normalized_store_code),
        )
        row = cursor.fetchone()
        return dict(row) if row else None

    @classmethod
    def record_conflict(
        cls,
        cursor,
        platform_order_id: str,
        purchase_order_id: str,
        existing_order: dict,
        incoming_store_code: str,
        incoming_store_name: str,
        source_module: str,
        source_batch_id: str = "",
        resolution: str = "blocked",
        detail: dict | None = None,
    ) -> None:
        now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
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
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cls._safe_str(platform_order_id),
                cls._safe_str(purchase_order_id),
                cls._safe_str(existing_order.get("store_code")),
                cls._safe_str(existing_order.get("store_name")),
                cls._safe_str(incoming_store_code),
                cls._safe_str(incoming_store_name),
                cls._safe_str(source_module),
                cls._safe_str(source_batch_id),
                cls._safe_str(resolution) or "blocked",
                json.dumps(detail or {}, ensure_ascii=False, indent=2),
                now_text,
            ),
        )
