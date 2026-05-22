from datetime import datetime

from app.models.db import get_connection
from app.utils.logger import get_logger


class OrderEditService:
    def __init__(self):
        self.logger = get_logger("order_edit_service")

    @staticmethod
    def _safe_float(value) -> float:
        try:
            if value in ("", None):
                return 0.0
            return float(str(value).strip().replace(",", ""))
        except Exception:
            raise ValueError("Seller tail shipping cost must be a valid number.")

    def update_order_correction(
        self,
        store_code: str,
        platform_order_id: str,
        tracking_number: str,
        shipping_method: str,
        seller_tail_shipping_usd: str | float,
        is_exception: int,
        exception_remark: str,
    ) -> dict:
        if not store_code or not platform_order_id:
            raise ValueError("Store code and platform order ID cannot be empty.")

        conn = get_connection()
        try:
            cursor = conn.cursor()

            cursor.execute(
                """
                SELECT id
                FROM orders
                WHERE store_code = ? AND platform_order_id = ?
                """,
                (store_code, platform_order_id),
            )
            exists = cursor.fetchone()
            if not exists:
                raise ValueError("The order to update was not found.")

            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            cursor.execute(
                """
                UPDATE orders
                SET tracking_number = ?,
                    shipping_method = ?,
                    seller_tail_shipping_usd = ?,
                    is_exception = ?,
                    exception_remark = ?,
                    updated_at = ?
                WHERE store_code = ? AND platform_order_id = ?
                """,
                (
                    (tracking_number or "").strip(),
                    (shipping_method or "").strip(),
                    self._safe_float(seller_tail_shipping_usd),
                    int(is_exception),
                    (exception_remark or "").strip(),
                    now_str,
                    store_code,
                    platform_order_id,
                ),
            )

            cursor.execute(
                """
                UPDATE order_items
                SET tracking_number = ?
                WHERE store_code = ? AND platform_order_id = ?
                """,
                (
                    (tracking_number or "").strip(),
                    store_code,
                    platform_order_id,
                ),
            )

            conn.commit()

            msg = f"Order update saved: {platform_order_id}"
            self.logger.info(msg)

            return {
                "success": True,
                "message": msg,
            }

        except Exception:
            conn.rollback()
            self.logger.exception("Failed to save order update")
            raise
        finally:
            conn.close()
