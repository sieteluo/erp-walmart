from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

from app.models.db import (
    ensure_orders_recipient_schema,
    ensure_return_reason_schema,
    get_connection,
    get_readonly_connection,
    serialized_write,
)
from app.services.order_store_conflict_service import OrderStoreConflictService
from app.services.order_sync_log_service import OrderSyncLogService
from app.services.walmart_order_api_service import WalmartOrderApiService
from app.utils.db_backup import create_db_backup
from app.utils.logger import get_logger
from app.utils.time_utils import now_EST
from app.utils.sku_helper import normalize_sku_token


class OrderSyncService:
    def __init__(self) -> None:
        self.logger = get_logger("order_sync_service")
        self.api_service = WalmartOrderApiService()
        self.log_service = OrderSyncLogService()
        self.conflict_service = OrderStoreConflictService()

    @staticmethod
    def _safe_str(value) -> str:
        if value is None:
            return ""
        return str(value).strip()

    @staticmethod
    def _safe_float(value) -> float:
        try:
            if value in ("", None):
                return 0.0
            return float(str(value).strip().replace(",", ""))
        except Exception:
            return 0.0

    @staticmethod
    def _safe_int(value) -> int:
        try:
            if value in ("", None):
                return 0
            return int(float(str(value).strip().replace(",", "")))
        except Exception:
            return 0

    @classmethod
    def _has_value(cls, value) -> bool:
        return cls._safe_str(value) != ""

    @classmethod
    def _merge_text(cls, new_value, old_value):
        return new_value if cls._has_value(new_value) else cls._safe_str(old_value)

    @classmethod
    def _merge_status_values(cls, new_value, old_value):
        merged: list[str] = []
        seen: set[str] = set()
        for source in (old_value, new_value):
            for token in str(source or "").split(","):
                normalized = str(token or "").strip()
                if not normalized:
                    continue
                key = normalized.lower()
                if key in seen:
                    continue
                seen.add(key)
                merged.append(normalized)
        return ",".join(merged)

    def _extract_charge_total(self, charge_totals: list[dict], target_names: tuple[str, ...]) -> float:
        for item in charge_totals:
            if not isinstance(item, dict):
                continue
            name = self._safe_str(item.get("name")).lower()
            if name not in target_names:
                continue
            value = item.get("value", {}) or {}
            amount = value.get("currencyAmount")
            if amount in ("", None):
                continue
            return self._safe_float(amount)
        return 0.0

    @classmethod
    def _merge_float(cls, raw_value, parsed_value, old_value):
        return parsed_value if cls._has_value(raw_value) else cls._safe_float(old_value)

    @classmethod
    def _merge_int(cls, raw_value, parsed_value, old_value):
        return parsed_value if cls._has_value(raw_value) else cls._safe_int(old_value)

    def get_store_api_config(self, store_code: str) -> dict:
        return self.api_service.get_store_config(store_code)

    @serialized_write(lambda self, store_code, config: f"save_store_api_config:{store_code}")
    def save_store_api_config(self, store_code: str, config: dict) -> None:
        self.api_service.save_store_config(store_code, config)

    def _check_sync_cooldown(self, store_code: str) -> None:
        return

    @staticmethod
    def _notify_progress(
        progress_callback: Callable[[dict], None] | None,
        stage: str,
        message: str,
        current: int | None = None,
        total: int | None = None,
    ) -> None:
        if progress_callback is None:
            return
        progress_callback(
            {
                "stage": stage,
                "message": message,
                "current": current,
                "total": total,
            }
        )

    def _get_recent_local_purchase_orders_for_detail_refresh(
        self,
        cursor,
        store_code: str,
        days: int,
        force_refresh_all: bool = False,
    ) -> list[str]:
        start_text = (now_EST() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute(
            """
            SELECT *
            FROM orders
            WHERE store_code = ?
              AND TRIM(COALESCE(purchase_order_id, '')) <> ''
              AND LOWER(COALESCE(order_status, '')) NOT LIKE '%cancelled%'
              AND LOWER(COALESCE(order_status, '')) NOT LIKE '%canceled%'
              AND (
                    datetime(COALESCE(payment_time, '')) >= datetime(?)
                 OR date(COALESCE(payment_time, '')) >= date(?)
              )
            ORDER BY payment_time DESC, purchase_order_id DESC
            LIMIT 500
            """,
            (store_code, start_text, start_text),
        )
        purchase_order_ids: list[str] = []
        seen_ids: set[str] = set()
        for row in cursor.fetchall():
            row_dict = dict(row)
            purchase_order_id = self._safe_str(row_dict.get("purchase_order_id"))
            if not purchase_order_id or purchase_order_id in seen_ids:
                continue
            if not force_refresh_all and not self._should_refresh_order_detail(row_dict):
                continue
            seen_ids.add(purchase_order_id)
            purchase_order_ids.append(purchase_order_id)
        return purchase_order_ids

    def _load_existing_orders_for_summaries(
        self,
        cursor,
        store_code: str,
        purchase_order_ids: list[str],
        platform_order_ids: list[str],
    ) -> tuple[dict[str, dict], dict[str, dict]]:
        existing_by_purchase: dict[str, dict] = {}
        existing_by_platform: dict[str, dict] = {}

        unique_purchase_ids = [value for value in dict.fromkeys(purchase_order_ids) if value]
        unique_platform_ids = [value for value in dict.fromkeys(platform_order_ids) if value]

        if unique_purchase_ids:
            placeholders = ",".join("?" for _ in unique_purchase_ids)
            cursor.execute(
                f"""
                SELECT *
                FROM orders
                WHERE store_code = ?
                  AND purchase_order_id IN ({placeholders})
                """,
                (store_code, *unique_purchase_ids),
            )
            for row in cursor.fetchall():
                row_dict = dict(row)
                purchase_order_id = self._safe_str(row_dict.get("purchase_order_id"))
                if purchase_order_id:
                    existing_by_purchase[purchase_order_id] = row_dict
                platform_order_id = self._safe_str(row_dict.get("platform_order_id"))
                if platform_order_id:
                    existing_by_platform[platform_order_id] = row_dict

        if unique_platform_ids:
            placeholders = ",".join("?" for _ in unique_platform_ids)
            cursor.execute(
                f"""
                SELECT *
                FROM orders
                WHERE store_code = ?
                  AND platform_order_id IN ({placeholders})
                """,
                (store_code, *unique_platform_ids),
            )
            for row in cursor.fetchall():
                row_dict = dict(row)
                purchase_order_id = self._safe_str(row_dict.get("purchase_order_id"))
                if purchase_order_id and purchase_order_id not in existing_by_purchase:
                    existing_by_purchase[purchase_order_id] = row_dict
                platform_order_id = self._safe_str(row_dict.get("platform_order_id"))
                if platform_order_id:
                    existing_by_platform[platform_order_id] = row_dict

        return existing_by_purchase, existing_by_platform

    def _should_refresh_order_detail(self, existing_order: dict | None) -> bool:
        if existing_order is None:
            return True

        tracking_number = self._safe_str(existing_order.get("tracking_number"))
        order_status = self._safe_str(existing_order.get("order_status")).lower()
        order_type = self._safe_str(existing_order.get("order_type")).lower()

        if not order_type:
            return True
        if not tracking_number:
            return True
        if not order_status:
            return True
        if "acknowledged" in order_status or "created" in order_status:
            return True
        if "wfs" in order_type and "delivered" not in order_status and "shipped" not in order_status:
            return True
        return False

    def _build_summary_order(self, summary: dict, store_code: str, store_name: str) -> dict:
        order_type = self._safe_str(summary.get("orderType"))
        ship_node_type = self._safe_str(summary.get("shipNodeType"))
        return {
            "store_code": store_code,
            "store_name": store_name,
            "platform_order_id": self._safe_str(summary.get("customerOrderId") or summary.get("purchaseOrderId")),
            "purchase_order_id": self._safe_str(summary.get("purchaseOrderId")),
            "order_type": order_type or ship_node_type,
            "payment_time": self._safe_str(summary.get("orderDateText")),
            "ship_deadline": "",
            "ship_time": "",
            "delivery_date": "",
            "customer_name": "",
            "recipient_phone": "",
            "address1": "",
            "address2": "",
            "city": "",
            "state": "",
            "postal_code": "",
            "country": "",
            "shipping_method": "",
            "tracking_number": "",
            "order_status": "",
            # Summary rows do not contain a trustworthy header total. Keep this empty
            # so an existing order header is not overwritten with 0 before details refresh.
            "order_total_amount": None,
            "items": [],
        }

    def _resolve_order_header_values(self, existing: dict, order: dict, store_name: str) -> dict:
        platform_order_id = self._merge_text(order.get("platform_order_id", ""), existing.get("platform_order_id", ""))
        return {
            "store_name": self._merge_text(store_name, existing.get("store_name", "")),
            "platform_order_id": platform_order_id,
            "purchase_order_id": self._merge_text(order.get("purchase_order_id", ""), existing.get("purchase_order_id", "")),
            "order_type": self._merge_text(order.get("order_type", ""), existing.get("order_type", "")),
            "payment_time": self._merge_text(order.get("payment_time", ""), existing.get("payment_time", "")),
            "ship_deadline": self._merge_text(order.get("ship_deadline", ""), existing.get("ship_deadline", "")),
            "ship_time": self._merge_text(order.get("ship_time", ""), existing.get("ship_time", "")),
            "delivery_date": self._merge_text(order.get("delivery_date", ""), existing.get("delivery_date", "")),
            "customer_name": self._merge_text(order.get("customer_name", ""), existing.get("customer_name", "")),
            "recipient_phone": self._merge_text(order.get("recipient_phone", ""), existing.get("recipient_phone", "")),
            "address1": self._merge_text(order.get("address1", ""), existing.get("address1", "")),
            "address2": self._merge_text(order.get("address2", ""), existing.get("address2", "")),
            "city": self._merge_text(order.get("city", ""), existing.get("city", "")),
            "state": self._merge_text(order.get("state", ""), existing.get("state", "")),
            "postal_code": self._merge_text(order.get("postal_code", ""), existing.get("postal_code", "")),
            "country": self._merge_text(order.get("country", ""), existing.get("country", "")),
            "shipping_method": self._merge_text(order.get("shipping_method", ""), existing.get("shipping_method", "")),
            "tracking_number": self._merge_text(order.get("tracking_number", ""), existing.get("tracking_number", "")),
            "order_status": self._merge_status_values(order.get("order_status", ""), existing.get("order_status", "")),
            "order_total_amount": self._merge_float(
                order.get("order_total_amount"),
                self._safe_float(order.get("order_total_amount")),
                existing.get("order_total_amount", 0),
            ),
        }

    def _extract_return_statuses(self, return_order: dict) -> tuple[set[str], set[str], set[str]]:
        purchase_order_ids: set[str] = set()
        customer_order_ids: set[str] = set()
        status_tokens: set[str] = set()

        top_level_values = [
            return_order.get("refundMode"),
            return_order.get("returnType"),
            (return_order.get("returnChannel", {}) or {}).get("channelName"),
        ]
        for value in top_level_values:
            text = self._safe_str(value)
            if text:
                status_tokens.add(text)

        customer_order_id = self._safe_str(return_order.get("customerOrderId"))
        if customer_order_id:
            customer_order_ids.add(customer_order_id)

        return_lines = self.api_service._to_list(return_order.get("returnOrderLines"))
        for line in return_lines:
            if not isinstance(line, dict):
                continue
            purchase_order_id = self._safe_str(line.get("purchaseOrderId"))
            if purchase_order_id:
                purchase_order_ids.add(purchase_order_id)
            seller_order_id = self._safe_str(line.get("sellerOrderId"))
            if seller_order_id:
                customer_order_ids.add(seller_order_id)

            for key in ("currentRefundStatus", "status", "refundChannel", "returnReason"):
                text = self._safe_str(line.get(key))
                if text:
                    status_tokens.add(text)

            for item in self.api_service._to_list(line.get("currentTrackingStatuses")):
                if not isinstance(item, dict):
                    continue
                for key in ("currentRefundStatus", "status"):
                    text = self._safe_str(item.get(key))
                    if text:
                        status_tokens.add(text)

            for item in self.api_service._to_list(line.get("returnTrackingDetail")):
                if not isinstance(item, dict):
                    continue
                for key in ("eventTag", "eventDescription"):
                    text = self._safe_str(item.get(key))
                    if text:
                        status_tokens.add(text)

        return purchase_order_ids, customer_order_ids, status_tokens

    def _upsert_return_reason_rows(
        self,
        cursor,
        store_code: str,
        store_name: str,
        return_order: dict,
        now_str: str,
    ) -> int:
        return_order_id = self._safe_str(return_order.get("returnOrderId"))
        customer_order_id = self._safe_str(return_order.get("customerOrderId"))
        refund_mode = self._safe_str(return_order.get("refundMode"))
        return_type = self._safe_str(return_order.get("returnType"))
        return_channel = self._safe_str((return_order.get("returnChannel", {}) or {}).get("channelName"))
        return_order_date = self._safe_str(return_order.get("returnOrderDate"))
        total_refund_amount = self._safe_float((return_order.get("totalRefundAmount", {}) or {}).get("currencyAmount"))

        written_count = 0
        for line in self.api_service._to_list(return_order.get("returnOrderLines")):
            if not isinstance(line, dict):
                continue
            line_number = self._safe_str(line.get("returnOrderLineNumber"))
            if not return_order_id or not line_number:
                continue

            item = line.get("item", {}) or {}
            charge_totals = self.api_service._to_list(line.get("chargeTotals"))
            current_tracking_statuses = self.api_service._to_list(line.get("currentTrackingStatuses"))
            return_tracking_detail = self.api_service._to_list(line.get("returnTrackingDetail"))

            current_refund_status = self._safe_str(line.get("currentRefundStatus"))
            if not current_refund_status:
                current_refund_status = ",".join(
                    self._safe_str(status.get("currentRefundStatus"))
                    for status in current_tracking_statuses
                    if self._safe_str(status.get("currentRefundStatus"))
                )

            line_status = self._safe_str(line.get("status"))
            if not line_status:
                line_status = ",".join(
                    self._safe_str(status.get("status"))
                    for status in current_tracking_statuses
                    if self._safe_str(status.get("status"))
                )

            event_tags = ",".join(
                self._safe_str(event.get("eventTag"))
                for event in return_tracking_detail
                if self._safe_str(event.get("eventTag"))
            )
            event_descriptions = ",".join(
                self._safe_str(event.get("eventDescription"))
                for event in return_tracking_detail
                if self._safe_str(event.get("eventDescription"))
            )
            status_time = self._safe_str(line.get("statusTime"))
            if not status_time:
                status_time = ",".join(
                    self._safe_str(status.get("statusTime"))
                    for status in current_tracking_statuses
                    if self._safe_str(status.get("statusTime"))
                )

            unit_price = self._safe_float((line.get("unitPrice", {}) or {}).get("currencyAmount"))
            line_total = self._extract_charge_total(charge_totals, ("linetotal", "linesubtotal"))
            quantity = self._safe_float((line.get("quantity", {}) or {}).get("measurementValue"))

            values = (
                store_code,
                store_name,
                return_order_id,
                line_number,
                customer_order_id,
                self._safe_str(line.get("purchaseOrderId")),
                self._safe_str(line.get("sellerOrderId")),
                normalize_sku_token(item.get("sku", "")),
                self._safe_str(item.get("productName")),
                refund_mode,
                return_type,
                self._safe_str(line.get("refundChannel")),
                return_channel,
                self._safe_str(line.get("returnReason")),
                self._safe_str(line.get("returnDescription")),
                current_refund_status,
                line_status,
                event_tags,
                event_descriptions,
                total_refund_amount,
                unit_price,
                line_total,
                quantity,
                return_order_date,
                status_time,
                now_str,
                now_str,
            )
            cursor.execute(
                """
                INSERT INTO return_order_reasons (
                    store_code,
                    store_name,
                    return_order_id,
                    return_order_line_number,
                    customer_order_id,
                    purchase_order_id,
                    seller_order_id,
                    sku,
                    product_name,
                    refund_mode,
                    return_type,
                    refund_channel,
                    return_channel,
                    return_reason,
                    return_description,
                    current_refund_status,
                    line_status,
                    event_tags,
                    event_descriptions,
                    total_refund_amount,
                    unit_price,
                    line_total,
                    quantity,
                    return_order_date,
                    status_time,
                    created_at,
                    updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(store_code, return_order_id, return_order_line_number) DO UPDATE SET
                    store_name = excluded.store_name,
                    customer_order_id = excluded.customer_order_id,
                    purchase_order_id = excluded.purchase_order_id,
                    seller_order_id = excluded.seller_order_id,
                    sku = excluded.sku,
                    product_name = excluded.product_name,
                    refund_mode = excluded.refund_mode,
                    return_type = excluded.return_type,
                    refund_channel = excluded.refund_channel,
                    return_channel = excluded.return_channel,
                    return_reason = excluded.return_reason,
                    return_description = excluded.return_description,
                    current_refund_status = excluded.current_refund_status,
                    line_status = excluded.line_status,
                    event_tags = excluded.event_tags,
                    event_descriptions = excluded.event_descriptions,
                    total_refund_amount = excluded.total_refund_amount,
                    unit_price = excluded.unit_price,
                    line_total = excluded.line_total,
                    quantity = excluded.quantity,
                    return_order_date = excluded.return_order_date,
                    status_time = excluded.status_time,
                    updated_at = excluded.updated_at
                """,
                values,
            )
            written_count += 1

        return written_count

    @serialized_write(lambda self, store_code, store_name, days=7, progress_callback=None: f"sync_recent_returns:{store_code}")
    def sync_recent_returns(
        self,
        store_code: str,
        store_name: str,
        days: int = 90,
        progress_callback: Callable[[dict], None] | None = None,
    ) -> dict:
        if not store_code or not store_name:
            raise ValueError("Store information cannot be empty.")
        if days <= 0:
            raise ValueError("Sync days must be greater than 0.")

        ensure_return_reason_schema()
        config = self.api_service.get_store_config(store_code)
        conn = get_connection()
        try:
            cursor = conn.cursor()
            self._notify_progress(progress_callback, "fetch_returns", "Fetching recent return orders...")
            return_orders, range_start, range_end = self.api_service.fetch_recent_return_orders(
                config,
                days=days,
                progress_callback=progress_callback,
            )

            updated_order_count = 0
            unmatched_return_count = 0
            reason_row_count = 0
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            for idx, return_order in enumerate(return_orders, start=1):
                self._notify_progress(
                    progress_callback,
                    "apply_returns",
                    f"Applying return status {idx}/{len(return_orders)}",
                    idx,
                    len(return_orders),
                )
                purchase_order_ids, customer_order_ids, status_tokens = self._extract_return_statuses(return_order)
                reason_row_count += self._upsert_return_reason_rows(
                    cursor,
                    store_code,
                    store_name,
                    return_order,
                    now_str,
                )
                if not status_tokens:
                    continue
                merged_status = ",".join(sorted(status_tokens))
                touched = False

                for purchase_order_id in purchase_order_ids:
                    cursor.execute(
                        """
                        SELECT id, order_status
                        FROM orders
                        WHERE store_code = ? AND purchase_order_id = ?
                        """,
                        (store_code, purchase_order_id),
                    )
                    for row in cursor.fetchall():
                        existing = dict(row)
                        next_status = self._merge_status_values(merged_status, existing.get("order_status", ""))
                        if next_status == self._safe_str(existing.get("order_status")):
                            continue
                        cursor.execute(
                            """
                            UPDATE orders
                            SET order_status = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (next_status, now_str, existing["id"]),
                        )
                        updated_order_count += 1
                        touched = True

                if not touched:
                    for platform_order_id in customer_order_ids:
                        cursor.execute(
                            """
                            SELECT id, order_status
                            FROM orders
                            WHERE store_code = ? AND platform_order_id = ?
                            """,
                            (store_code, platform_order_id),
                        )
                        for row in cursor.fetchall():
                            existing = dict(row)
                            next_status = self._merge_status_values(merged_status, existing.get("order_status", ""))
                            if next_status == self._safe_str(existing.get("order_status")):
                                continue
                            cursor.execute(
                                """
                                UPDATE orders
                                SET order_status = ?, updated_at = ?
                                WHERE id = ?
                                """,
                                (next_status, now_str, existing["id"]),
                            )
                            updated_order_count += 1
                            touched = True

                if not touched:
                    unmatched_return_count += 1

            conn.commit()
            return {
                "success": True,
                "range_start": range_start,
                "range_end": range_end,
                "return_order_count": len(return_orders),
                "reason_row_count": reason_row_count,
                "updated_order_count": updated_order_count,
                "unmatched_return_count": unmatched_return_count,
                "message": (
                    f"Return sync completed: last {days} days, "
                    f"return orders {len(return_orders)}, reason rows {reason_row_count}, "
                    f"updated {updated_order_count}, unmatched {unmatched_return_count}"
                ),
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _upsert_order_header(
        self,
        cursor,
        store_code: str,
        store_name: str,
        order: dict,
        now_str: str,
        batch_id: str = "",
        source_module: str = "order_sync",
    ) -> tuple[str, str]:
        platform_order_id = self._safe_str(order.get("platform_order_id"))
        if not platform_order_id:
            return "", "failed"

        purchase_order_id = self._safe_str(order.get("purchase_order_id"))
        conflicting_order = self.conflict_service.find_cross_store_conflict(cursor, platform_order_id, store_code)
        if conflicting_order is not None:
            self.conflict_service.record_conflict(
                cursor=cursor,
                platform_order_id=platform_order_id,
                purchase_order_id=purchase_order_id,
                existing_order=conflicting_order,
                incoming_store_code=store_code,
                incoming_store_name=store_name,
                source_module=source_module,
                source_batch_id=batch_id,
                resolution="blocked",
                detail={
                    "incoming_order": order,
                    "existing_order_id": conflicting_order.get("id"),
                    "existing_purchase_order_id": conflicting_order.get("purchase_order_id"),
                },
            )
            self.logger.warning(
                "Blocked cross-store order write: platform_order_id=%s incoming_store=%s existing_store=%s",
                platform_order_id,
                store_code,
                self._safe_str(conflicting_order.get("store_code")),
            )
            return platform_order_id, "conflict"

        existing_order = None
        if purchase_order_id:
            cursor.execute(
                """
                SELECT *
                FROM orders
                WHERE store_code = ? AND purchase_order_id = ?
                LIMIT 1
                """,
                (store_code, purchase_order_id),
            )
            existing_order = cursor.fetchone()
        if existing_order is None:
            cursor.execute(
                """
                SELECT *
                FROM orders
                WHERE store_code = ? AND platform_order_id = ?
                LIMIT 1
                """,
                (store_code, platform_order_id),
            )
            existing_order = cursor.fetchone()

        if existing_order:
            existing = dict(existing_order)
            resolved = self._resolve_order_header_values(existing, order, store_name)
            current_values = {
                "store_name": self._safe_str(existing.get("store_name")),
                "platform_order_id": self._safe_str(existing.get("platform_order_id")),
                "purchase_order_id": self._safe_str(existing.get("purchase_order_id")),
                "order_type": self._safe_str(existing.get("order_type")),
                "payment_time": self._safe_str(existing.get("payment_time")),
                "ship_deadline": self._safe_str(existing.get("ship_deadline")),
                "ship_time": self._safe_str(existing.get("ship_time")),
                "delivery_date": self._safe_str(existing.get("delivery_date")),
                "customer_name": self._safe_str(existing.get("customer_name")),
                "recipient_phone": self._safe_str(existing.get("recipient_phone")),
                "address1": self._safe_str(existing.get("address1")),
                "address2": self._safe_str(existing.get("address2")),
                "city": self._safe_str(existing.get("city")),
                "state": self._safe_str(existing.get("state")),
                "postal_code": self._safe_str(existing.get("postal_code")),
                "country": self._safe_str(existing.get("country")),
                "shipping_method": self._safe_str(existing.get("shipping_method")),
                "tracking_number": self._safe_str(existing.get("tracking_number")),
                "order_status": self._safe_str(existing.get("order_status")),
                "order_total_amount": round(self._safe_float(existing.get("order_total_amount")), 4),
            }
            next_values = {
                **resolved,
                "order_total_amount": round(self._safe_float(resolved.get("order_total_amount")), 4),
            }
            if current_values == next_values:
                return self._safe_str(resolved.get("platform_order_id")), "unchanged"

            cursor.execute(
                """
                UPDATE orders
                SET store_name = ?,
                    platform_order_id = ?,
                    purchase_order_id = ?,
                    order_type = ?,
                    payment_time = ?,
                    ship_deadline = ?,
                    ship_time = ?,
                    delivery_date = ?,
                    customer_name = ?,
                    recipient_phone = ?,
                    address1 = ?,
                    address2 = ?,
                    city = ?,
                    state = ?,
                    postal_code = ?,
                    country = ?,
                    shipping_method = ?,
                    tracking_number = ?,
                    order_status = ?,
                    order_total_amount = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    resolved["store_name"],
                    resolved["platform_order_id"],
                    resolved["purchase_order_id"],
                    resolved["order_type"],
                    resolved["payment_time"],
                    resolved["ship_deadline"],
                    resolved["ship_time"],
                    resolved["delivery_date"],
                    resolved["customer_name"],
                    resolved["recipient_phone"],
                    resolved["address1"],
                    resolved["address2"],
                    resolved["city"],
                    resolved["state"],
                    resolved["postal_code"],
                    resolved["country"],
                    resolved["shipping_method"],
                    resolved["tracking_number"],
                    resolved["order_status"],
                    resolved["order_total_amount"],
                    now_str,
                    existing["id"],
                ),
            )
            return self._safe_str(resolved.get("platform_order_id")), "updated"

        cursor.execute(
            """
            INSERT INTO orders (
                store_code,
                store_name,
                platform_order_id,
                purchase_order_id,
                order_type,
                payment_time,
                ship_deadline,
                ship_time,
                delivery_date,
                customer_name,
                recipient_phone,
                address1,
                address2,
                city,
                state,
                postal_code,
                country,
                shipping_method,
                tracking_number,
                order_status,
                order_total_amount,
                created_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                store_code,
                store_name,
                platform_order_id,
                purchase_order_id,
                self._safe_str(order.get("order_type")),
                self._safe_str(order.get("payment_time")),
                self._safe_str(order.get("ship_deadline")),
                self._safe_str(order.get("ship_time")),
                self._safe_str(order.get("delivery_date")),
                self._safe_str(order.get("customer_name")),
                self._safe_str(order.get("recipient_phone")),
                self._safe_str(order.get("address1")),
                self._safe_str(order.get("address2")),
                self._safe_str(order.get("city")),
                self._safe_str(order.get("state")),
                self._safe_str(order.get("postal_code")),
                self._safe_str(order.get("country")),
                self._safe_str(order.get("shipping_method")),
                self._safe_str(order.get("tracking_number")),
                self._safe_str(order.get("order_status")),
                self._safe_float(order.get("order_total_amount")),
                now_str,
                now_str,
            ),
        )
        return platform_order_id, "new"

    @serialized_write(lambda self, store_code, store_name, days=3, detail_refresh_days=None, force_refresh_recent_details=False, progress_callback=None: f"sync_recent_orders:{store_code}")
    def sync_recent_orders(
        self,
        store_code: str,
        store_name: str,
        days: int = 3,
        detail_refresh_days: int | None = None,
        force_refresh_recent_details: bool = False,
        progress_callback: Callable[[dict], None] | None = None,
    ) -> dict:
        if not store_code or not store_name:
            raise ValueError("Store information cannot be empty.")
        if days <= 0:
            raise ValueError("Sync days must be greater than 0.")

        try:
            ensure_orders_recipient_schema()
        except Exception as exc:
            raise ValueError(f"Failed to prepare order recipient fields: {exc}") from exc
        self._check_sync_cooldown(store_code)
        config = self.api_service.get_store_config(store_code)
        batch_id = datetime.now().strftime("%Y%m%d_%H%M%S")

        new_order_count = 0
        updated_order_count = 0
        conflict_order_count = 0
        failed_order_count = 0
        range_start = ""
        range_end = ""
        api_order_count = 0
        api_latest_order_time = ""
        api_order_ids: list[str] = []
        api_detail_refresh_count = 0

        self._notify_progress(progress_callback, "backup", "Preparing database backup...")
        if days >= 90:
            create_db_backup(f"sync_orders_{store_code}_{days}d")

        read_conn = get_readonly_connection()
        try:
            cursor = read_conn.cursor()
            self._notify_progress(progress_callback, "fetch_list", "Fetching platform order summaries...")
            summaries, range_start, range_end = self.api_service.fetch_recent_order_summaries(config, days=days)

            refresh_days = max(int(detail_refresh_days or days), days)
            self._notify_progress(progress_callback, "scan_local", f"Scanning local orders from the last {refresh_days} days for detail refresh...")
            recent_local_purchase_orders = self._get_recent_local_purchase_orders_for_detail_refresh(
                cursor,
                store_code,
                refresh_days,
                force_refresh_all=force_refresh_recent_details,
            )

            summary_purchase_ids = [
                self._safe_str(item.get("purchaseOrderId"))
                for item in summaries
                if self._safe_str(item.get("purchaseOrderId"))
            ]
            summary_platform_ids = [
                self._safe_str(item.get("customerOrderId"))
                for item in summaries
                if self._safe_str(item.get("customerOrderId"))
            ]
            existing_by_purchase, existing_by_platform = self._load_existing_orders_for_summaries(
                cursor,
                store_code,
                summary_purchase_ids,
                summary_platform_ids,
            )

            api_order_count = len(summaries)
            api_order_ids = [
                self._safe_str(item.get("customerOrderId") or item.get("purchaseOrderId"))
                for item in summaries
                if self._safe_str(item.get("customerOrderId") or item.get("purchaseOrderId"))
            ]
            api_order_times = [
                self._safe_str(item.get("orderDateText"))
                for item in summaries
                if self._safe_str(item.get("orderDateText"))
            ]
            if api_order_times:
                api_latest_order_time = max(api_order_times)
        finally:
            read_conn.close()

        summary_detail_purchase_ids: list[str] = []
        summary_detail_purchase_set: set[str] = set()
        for summary in summaries:
            purchase_order_id = self._safe_str(summary.get("purchaseOrderId"))
            customer_order_id = self._safe_str(summary.get("customerOrderId"))
            existing_order = (
                existing_by_purchase.get(purchase_order_id)
                or existing_by_platform.get(customer_order_id)
            )
            if (
                purchase_order_id
                and purchase_order_id not in summary_detail_purchase_set
                and (existing_order is None or self._should_refresh_order_detail(existing_order))
            ):
                summary_detail_purchase_set.add(purchase_order_id)
                summary_detail_purchase_ids.append(purchase_order_id)

        detail_purchase_ids: list[str] = []
        detail_purchase_set: set[str] = set()

        for purchase_order_id in summary_detail_purchase_ids:
            if purchase_order_id and purchase_order_id not in detail_purchase_set:
                detail_purchase_set.add(purchase_order_id)
                detail_purchase_ids.append(purchase_order_id)

        for purchase_order_id in recent_local_purchase_orders:
            existing_order = existing_by_purchase.get(purchase_order_id)
            if purchase_order_id and purchase_order_id not in detail_purchase_set and (
                force_refresh_recent_details or self._should_refresh_order_detail(existing_order)
            ):
                detail_purchase_set.add(purchase_order_id)
                detail_purchase_ids.append(purchase_order_id)

        orders = []
        refresh_total = len(detail_purchase_ids)
        detail_access_token = self.api_service._get_access_token(config) if detail_purchase_ids else ""
        for idx, purchase_order_id in enumerate(detail_purchase_ids, start=1):
            self._notify_progress(
                progress_callback,
                "refresh_detail",
                f"Refreshing order details: {purchase_order_id}",
                idx,
                refresh_total,
            )
            try:
                detail_order = self.api_service.fetch_order_detail_by_purchase_order_id(
                    config,
                    purchase_order_id,
                    access_token=detail_access_token,
                )
                orders.append(detail_order)
                api_detail_refresh_count += 1
            except Exception:
                failed_order_count += 1
                self.logger.exception("Failed to refresh order details by purchase_order_id: %s", purchase_order_id)

        conn = get_connection()
        try:
            cursor = conn.cursor()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            order_outcomes: dict[str, str] = {}

            summary_total = len(summaries)
            for idx, summary in enumerate(summaries, start=1):
                purchase_order_id = self._safe_str(summary.get("purchaseOrderId"))
                customer_order_id = self._safe_str(summary.get("customerOrderId"))
                order_hint = customer_order_id or purchase_order_id
                existing_order = (
                    existing_by_purchase.get(purchase_order_id)
                    or existing_by_platform.get(customer_order_id)
                )
                self._notify_progress(
                    progress_callback,
                    "upsert_summary",
                    f"Writing order header from summary: {order_hint}",
                    idx,
                    summary_total,
                )
                try:
                    summary_order = self._build_summary_order(summary, store_code, store_name)
                    platform_order_id, outcome = self._upsert_order_header(
                        cursor,
                        store_code,
                        store_name,
                        summary_order,
                        now_str,
                        batch_id=batch_id,
                        source_module="order_sync_summary",
                    )
                    if outcome == "conflict":
                        conflict_order_count += 1
                        continue
                    if platform_order_id and outcome in {"new", "updated"} and order_outcomes.get(platform_order_id) != "new":
                        order_outcomes[platform_order_id] = outcome
                except Exception:
                    failed_order_count += 1
                    self.logger.exception("Failed to write order header from summary: %s", order_hint)

            touched_orders = set()
            write_total = len(orders)

            for idx, source_order in enumerate(orders, start=1):
                try:
                    order_hint = self._safe_str(
                        source_order.get("customerOrderId")
                        or source_order.get("purchaseOrderId")
                        or source_order.get("platform_order_id")
                    )
                    self._notify_progress(
                        progress_callback,
                        "write_local",
                    f"Writing local order: {order_hint}",
                        idx,
                        write_total,
                    )
                    order = self.api_service.normalize_order(source_order, store_code, store_name)
                    platform_order_id, outcome = self._upsert_order_header(
                        cursor,
                        store_code,
                        store_name,
                        order,
                        now_str,
                        batch_id=batch_id,
                        source_module="order_sync_detail",
                    )
                    if not platform_order_id:
                        failed_order_count += 1
                        continue
                    if outcome == "conflict":
                        conflict_order_count += 1
                        continue
                    if outcome in {"new", "updated"} and order_outcomes.get(platform_order_id) != "new":
                        order_outcomes[platform_order_id] = outcome

                    for item in order.get("items", []):
                        line_no = self._safe_str(item.get("line_no"))
                        sku = normalize_sku_token(item.get("sku"))

                        cursor.execute(
                            """
                            SELECT *
                            FROM order_items
                            WHERE store_code = ?
                              AND platform_order_id = ?
                              AND line_no = ?
                              AND sku = ?
                            LIMIT 1
                            """,
                            (store_code, platform_order_id, line_no, sku),
                        )
                        existing_item = cursor.fetchone()

                        if existing_item:
                            existing_line = dict(existing_item)
                            unit_price = self._merge_float(
                                item.get("unit_price"),
                                self._safe_float(item.get("unit_price")),
                                existing_line.get("unit_price", 0),
                            )
                            quantity = self._merge_int(
                                item.get("quantity"),
                                self._safe_int(item.get("quantity")),
                                existing_line.get("quantity", 0),
                            )
                            item_amount = round(unit_price * quantity, 2)
                            cursor.execute(
                                """
                                UPDATE order_items
                                SET store_name = ?,
                                    product_name = ?,
                                    unit_price = ?,
                                    quantity = ?,
                                    item_amount = ?,
                                    carrier = ?,
                                    tracking_number = ?
                                WHERE store_code = ?
                                  AND platform_order_id = ?
                                  AND line_no = ?
                                  AND sku = ?
                                """,
                                (
                                    self._merge_text(store_name, existing_line.get("store_name", "")),
                                    self._merge_text(item.get("product_name", ""), existing_line.get("product_name", "")),
                                    unit_price,
                                    quantity,
                                    item_amount,
                                    self._merge_text(item.get("carrier", ""), existing_line.get("carrier", "")),
                                    self._merge_text(item.get("tracking_number", ""), existing_line.get("tracking_number", "")),
                                    store_code,
                                    platform_order_id,
                                    line_no,
                                    sku,
                                ),
                            )
                        else:
                            cursor.execute(
                                """
                                INSERT INTO order_items (
                                    store_code,
                                    store_name,
                                    platform_order_id,
                                    line_no,
                                    sku,
                                    product_name,
                                    unit_price,
                                    quantity,
                                    item_amount,
                                    carrier,
                                    tracking_number
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    store_code,
                                    store_name,
                                    platform_order_id,
                                    line_no,
                                    sku,
                                    self._safe_str(item.get("product_name")),
                                    self._safe_float(item.get("unit_price")),
                                    self._safe_int(item.get("quantity")),
                                    round(self._safe_float(item.get("unit_price")) * self._safe_int(item.get("quantity")), 2),
                                    self._safe_str(item.get("carrier")),
                                    self._safe_str(item.get("tracking_number")),
                                ),
                            )

                    touched_orders.add(platform_order_id)
                except Exception:
                    failed_order_count += 1
                    self.logger.exception("Failed to sync single order")

            new_order_count = sum(1 for outcome in order_outcomes.values() if outcome == "new")
            updated_order_count = sum(1 for outcome in order_outcomes.values() if outcome == "updated")

            for platform_order_id in touched_orders:
                cursor.execute(
                    """
                    SELECT COALESCE(SUM(item_amount), 0)
                    FROM order_items
                    WHERE store_code = ? AND platform_order_id = ?
                    """,
                    (store_code, platform_order_id),
                )
                total_amount = cursor.fetchone()[0] or 0
                cursor.execute(
                    """
                    UPDATE orders
                    SET order_total_amount = ?,
                        updated_at = ?
                    WHERE store_code = ? AND platform_order_id = ?
                    """,
                    (round(total_amount, 2), now_str, store_code, platform_order_id),
                )

            self._notify_progress(progress_callback, "commit", "Committing sync results...")
            conn.commit()
            self._notify_progress(progress_callback, "done", "Order sync completed")

            status = "success" if failed_order_count == 0 else "partial_success"
            self.log_service.create_log(
                batch_id=batch_id,
                store_code=store_code,
                store_name=store_name,
                requested_range_start=range_start,
                requested_range_end=range_end,
                new_order_count=new_order_count,
                updated_order_count=updated_order_count,
                conflict_order_count=conflict_order_count,
                failed_order_count=failed_order_count,
                status=status,
            )

            return {
                "success": True,
                "batch_id": batch_id,
                "range_start": range_start,
                "range_end": range_end,
                "api_order_count": api_order_count,
                "api_latest_order_time": api_latest_order_time,
                "api_order_ids": api_order_ids[:10],
                "api_detail_refresh_count": api_detail_refresh_count,
                "new_order_count": new_order_count,
                "updated_order_count": updated_order_count,
                "conflict_order_count": conflict_order_count,
                "failed_order_count": failed_order_count,
                "status": status,
                "message": (
                    f"Order sync completed: last {days} days, range {range_start} to {range_end}; "
                    f"API returned {api_order_count}, detail refresh {api_detail_refresh_count}; "
                    f"new {new_order_count}, updated {updated_order_count}, failed {failed_order_count}"
                ),
            }
        except Exception as exc:
            conn.rollback()
            self.log_service.create_log(
                batch_id=batch_id,
                store_code=store_code,
                store_name=store_name,
                requested_range_start=range_start,
                requested_range_end=range_end,
                new_order_count=new_order_count,
                updated_order_count=updated_order_count,
                conflict_order_count=conflict_order_count,
                failed_order_count=failed_order_count,
                status="failed",
                error_message=str(exc),
            )
            raise
        finally:
            conn.close()

    @serialized_write(lambda self, store_code, store_name, days=7, force_refresh_recent_details=False, progress_callback=None: f"refresh_recent_order_details:{store_code}")
    def refresh_recent_order_details(
        self,
        store_code: str,
        store_name: str,
        days: int = 7,
        force_refresh_recent_details: bool = False,
        progress_callback: Callable[[dict], None] | None = None,
    ) -> dict:
        if not store_code or not store_name:
            raise ValueError("Store information cannot be empty.")
        if days <= 0:
            raise ValueError("Refresh days must be greater than 0.")

        self._check_sync_cooldown(store_code)
        config = self.api_service.get_store_config(store_code)
        batch_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        range_start = (now_EST() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        range_end = now_EST().strftime("%Y-%m-%d %H:%M:%S")

        updated_order_count = 0
        conflict_order_count = 0
        failed_order_count = 0
        api_detail_refresh_count = 0

        read_conn = get_readonly_connection()
        try:
            cursor = read_conn.cursor()
            self._notify_progress(progress_callback, "scan_local", f"Scanning local orders from the last {days} days for missing details...")
            detail_purchase_ids = self._get_recent_local_purchase_orders_for_detail_refresh(
                cursor,
                store_code,
                days,
                force_refresh_all=force_refresh_recent_details,
            )
        finally:
            read_conn.close()

        orders = []
        refresh_total = len(detail_purchase_ids)
        detail_access_token = self.api_service._get_access_token(config) if detail_purchase_ids else ""
        for idx, purchase_order_id in enumerate(detail_purchase_ids, start=1):
            self._notify_progress(
                progress_callback,
                "refresh_detail",
                f"Refreshing order details: {purchase_order_id}",
                idx,
                refresh_total,
            )
            try:
                detail_order = self.api_service.fetch_order_detail_by_purchase_order_id(
                    config,
                    purchase_order_id,
                    access_token=detail_access_token,
                )
                orders.append(detail_order)
                api_detail_refresh_count += 1
            except Exception:
                failed_order_count += 1
                self.logger.exception("Failed to refresh order details by purchase_order_id: %s", purchase_order_id)

        conn = get_connection()
        try:
            cursor = conn.cursor()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            order_outcomes: dict[str, str] = {}
            touched_orders = set()
            write_total = len(orders)

            for idx, source_order in enumerate(orders, start=1):
                try:
                    order_hint = self._safe_str(
                        source_order.get("customerOrderId")
                        or source_order.get("purchaseOrderId")
                        or source_order.get("platform_order_id")
                    )
                    self._notify_progress(
                        progress_callback,
                        "write_local",
                        f"Writing refreshed order: {order_hint}",
                        idx,
                        write_total,
                    )
                    order = self.api_service.normalize_order(source_order, store_code, store_name)
                    platform_order_id, outcome = self._upsert_order_header(
                        cursor,
                        store_code,
                        store_name,
                        order,
                        now_str,
                        batch_id=batch_id,
                        source_module="order_sync_refresh",
                    )
                    if not platform_order_id:
                        failed_order_count += 1
                        continue
                    if outcome == "conflict":
                        conflict_order_count += 1
                        continue
                    if outcome == "updated":
                        order_outcomes[platform_order_id] = outcome

                    for item in order.get("items", []):
                        line_no = self._safe_str(item.get("line_no"))
                        sku = normalize_sku_token(item.get("sku"))

                        cursor.execute(
                            """
                            SELECT *
                            FROM order_items
                            WHERE store_code = ?
                              AND platform_order_id = ?
                              AND line_no = ?
                              AND sku = ?
                            LIMIT 1
                            """,
                            (store_code, platform_order_id, line_no, sku),
                        )
                        existing_item = cursor.fetchone()

                        if existing_item:
                            existing_line = dict(existing_item)
                            unit_price = self._merge_float(
                                item.get("unit_price"),
                                self._safe_float(item.get("unit_price")),
                                existing_line.get("unit_price", 0),
                            )
                            quantity = self._merge_int(
                                item.get("quantity"),
                                self._safe_int(item.get("quantity")),
                                existing_line.get("quantity", 0),
                            )
                            item_amount = round(unit_price * quantity, 2)
                            cursor.execute(
                                """
                                UPDATE order_items
                                SET store_name = ?,
                                    product_name = ?,
                                    unit_price = ?,
                                    quantity = ?,
                                    item_amount = ?,
                                    carrier = ?,
                                    tracking_number = ?
                                WHERE store_code = ?
                                  AND platform_order_id = ?
                                  AND line_no = ?
                                  AND sku = ?
                                """,
                                (
                                    self._merge_text(store_name, existing_line.get("store_name", "")),
                                    self._merge_text(item.get("product_name", ""), existing_line.get("product_name", "")),
                                    unit_price,
                                    quantity,
                                    item_amount,
                                    self._merge_text(item.get("carrier", ""), existing_line.get("carrier", "")),
                                    self._merge_text(item.get("tracking_number", ""), existing_line.get("tracking_number", "")),
                                    store_code,
                                    platform_order_id,
                                    line_no,
                                    sku,
                                ),
                            )
                        else:
                            cursor.execute(
                                """
                                INSERT INTO order_items (
                                    store_code,
                                    store_name,
                                    platform_order_id,
                                    line_no,
                                    sku,
                                    product_name,
                                    unit_price,
                                    quantity,
                                    item_amount,
                                    carrier,
                                    tracking_number
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    store_code,
                                    store_name,
                                    platform_order_id,
                                    line_no,
                                    sku,
                                    self._safe_str(item.get("product_name")),
                                    self._safe_float(item.get("unit_price")),
                                    self._safe_int(item.get("quantity")),
                                    round(self._safe_float(item.get("unit_price")) * self._safe_int(item.get("quantity")), 2),
                                    self._safe_str(item.get("carrier")),
                                    self._safe_str(item.get("tracking_number")),
                                ),
                            )

                    touched_orders.add(platform_order_id)
                except Exception:
                    failed_order_count += 1
                    self.logger.exception("Failed to refresh single order")

            updated_order_count = len(order_outcomes)

            for platform_order_id in touched_orders:
                cursor.execute(
                    """
                    SELECT COALESCE(SUM(item_amount), 0)
                    FROM order_items
                    WHERE store_code = ? AND platform_order_id = ?
                    """,
                    (store_code, platform_order_id),
                )
                total_amount = cursor.fetchone()[0] or 0
                cursor.execute(
                    """
                    UPDATE orders
                    SET order_total_amount = ?,
                        updated_at = ?
                    WHERE store_code = ? AND platform_order_id = ?
                    """,
                    (round(total_amount, 2), now_str, store_code, platform_order_id),
                )

            self._notify_progress(progress_callback, "commit", "Committing refreshed order details...")
            conn.commit()
            self._notify_progress(progress_callback, "done", "Order detail refresh completed")

            status = "success" if failed_order_count == 0 else "partial_success"
            self.log_service.create_log(
                batch_id=batch_id,
                store_code=store_code,
                store_name=store_name,
                requested_range_start=range_start,
                requested_range_end=range_end,
                new_order_count=0,
                updated_order_count=updated_order_count,
                conflict_order_count=conflict_order_count,
                failed_order_count=failed_order_count,
                status=status,
            )

            return {
                "success": True,
                "batch_id": batch_id,
                "range_start": range_start,
                "range_end": range_end,
                "api_order_count": 0,
                "api_latest_order_time": "",
                "api_order_ids": [],
                "api_detail_refresh_count": api_detail_refresh_count,
                "new_order_count": 0,
                "updated_order_count": updated_order_count,
                "conflict_order_count": conflict_order_count,
                "failed_order_count": failed_order_count,
                "status": status,
                "message": (
                    f"Order detail refresh completed: last {days} days;"
                    f" refreshed {api_detail_refresh_count}, updated {updated_order_count}, failed {failed_order_count}"
                ),
            }
        except Exception as exc:
            conn.rollback()
            self.log_service.create_log(
                batch_id=batch_id,
                store_code=store_code,
                store_name=store_name,
                requested_range_start=range_start,
                requested_range_end=range_end,
                new_order_count=0,
                updated_order_count=updated_order_count,
                conflict_order_count=conflict_order_count,
                failed_order_count=failed_order_count,
                status="failed",
                error_message=str(exc),
            )
            raise
        finally:
            conn.close()
