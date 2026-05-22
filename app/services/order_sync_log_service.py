from datetime import datetime

from app.models.db import get_connection


class OrderSyncLogService:
    def __init__(self) -> None:
        pass

    def create_log(
        self,
        batch_id: str,
        store_code: str,
        store_name: str,
        requested_range_start: str,
        requested_range_end: str,
        new_order_count: int,
        updated_order_count: int,
        conflict_order_count: int,
        failed_order_count: int,
        status: str,
        error_message: str = "",
    ) -> None:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute(
                """
                INSERT INTO order_sync_log (
                    batch_id,
                    store_code,
                    store_name,
                    requested_range_start,
                    requested_range_end,
                    new_order_count,
                    updated_order_count,
                    conflict_order_count,
                    failed_order_count,
                    status,
                    error_message,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    store_code,
                    store_name,
                    requested_range_start,
                    requested_range_end,
                    int(new_order_count),
                    int(updated_order_count),
                    int(conflict_order_count),
                    int(failed_order_count),
                    status,
                    error_message,
                    created_at,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def get_latest_log(self, store_code: str) -> dict | None:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT *
                FROM order_sync_log
                WHERE store_code = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (store_code,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()
