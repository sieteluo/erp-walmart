from datetime import datetime

from app.models.db import get_connection
from app.utils.logger import get_logger


class ImportLogService:
    def __init__(self):
        self.logger = get_logger("import_log_service")

    def create_log(
        self,
        batch_id: str,
        store_code: str,
        store_name: str,
        file_name: str,
        file_path: str,
        import_type: str,
        inserted_orders: int = 0,
        updated_orders: int = 0,
        inserted_items: int = 0,
        skipped_items: int = 0,
        status: str = "success",
        error_message: str = ""
    ) -> None:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            cursor.execute(
                """
                INSERT INTO import_log (
                    batch_id,
                    store_code,
                    store_name,
                    file_name,
                    file_path,
                    import_type,
                    inserted_orders,
                    updated_orders,
                    inserted_items,
                    skipped_items,
                    status,
                    error_message,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    store_code,
                    store_name,
                    file_name,
                    file_path,
                    import_type,
                    inserted_orders,
                    updated_orders,
                    inserted_items,
                    skipped_items,
                    status,
                    error_message,
                    now_str,
                ),
            )

            conn.commit()
        except Exception:
            conn.rollback()
            self.logger.exception("Failed to write import_log")
            raise
        finally:
            conn.close()

    def get_recent_logs(self, limit: int = 50) -> list[dict]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT *
                FROM import_log
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            )
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()
