import re
import sqlite3
from math import ceil
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from app.models.db import get_connection, serialized_write
from app.services.operation_audit_service import OperationAuditService
from app.services.walmart_order_api_service import WalmartOrderApiService
from app.utils.db_backup import create_db_backup
from app.utils.excel_helper import read_table
from app.utils.logger import get_logger
from app.utils.sku_helper import is_valid_sku_format, normalize_sku_token


class SkuService:
    DEFAULT_EXCHANGE_RATE = 6.6
    DEFAULT_AD_RATE = 0.07
    DEFAULT_PLATFORM_COMMISSION_RATE = 0.15
    HISTORY_ORDER_DAYS = 90
    CATEGORY_ALL = "全部产品"
    CATEGORY_WFS = "WFS产品"
    CATEGORY_FBM = "FBM产品"
    CATEGORY_HISTORY = "历史产品"
    REFUND_KEYWORDS = ("退款", "refund", "refunded", "return", "returned")
    CANCELLED_KEYWORDS = ("cancelled", "canceled", "取消")

    SKU_IMPORT_REQUIRED_COLUMNS = ("SKU",)
    SKU_IMPORT_OPTIONAL_COLUMNS = (
        "Store",
        "Parent SKU",
        "Product ID",
        "WFS Warehouse Code",
        "Primary Category Path",
        "English Name",
        "Localized Name",
        "Exchange Rate",
        "Sale Price ($)",
        "Volume",
        "Weight (kg)",
        "Package Length (in)",
        "Package Width (in)",
        "Package Height (in)",
        "Product Cost (RMB)",
        "Product Cost ($)",
        "First-leg Cost ($)",
        "Platform Commission Rate",
        "Monthly Storage ($)",
        "Transaction Fee ($)",
        "WFS Fulfillment Fee",
        "Seller Tail Shipping ($)",
        "Tax ($)",
        "Total Cost ($)",
        "Gross Profit ($)",
        "Offer Start Date",
        "Reviews Count",
        "Average Rating",
        "Primary Image URL",
        "Item Page URL",
        "Platform Gross Margin",
        "Gross Profit (RMB)",
        "Ad Rate",
        "Return Rate",
        "Net Margin",
        "Net Profit ($)",
    )

    def __init__(self):
        self.logger = get_logger("sku_service")
        self.audit_service = OperationAuditService()
        self.walmart_api_service = WalmartOrderApiService()
        self._last_month_return_rate_cache = None
        self._ensure_sku_master_schema()
        self._try_normalize_formula_defaults()

    @staticmethod
    def _safe_str(value) -> str:
        if value is None:
            return ""
        text = str(value).strip()
        if text.lower() in ("nan", "nat"):
            return ""
        return text

    @classmethod
    def _normalize_sku(cls, value) -> str:
        return normalize_sku_token(value)

    @staticmethod
    def _is_valid_sku(value: str) -> bool:
        return is_valid_sku_format(value)

    @staticmethod
    def _contains_chinese(value: str) -> bool:
        return bool(re.search(r"[\u4e00-\u9fff]", value or ""))

    @classmethod
    def _normalize_product_id(cls, value) -> str:
        text = cls._safe_str(value)
        if not text:
            return ""
        try:
            number = float(text.replace(",", ""))
            if number.is_integer():
                return str(abs(int(number)))
        except Exception:
            pass
        normalized = text.replace(",", "")
        if normalized.endswith(".0"):
            normalized = normalized[:-2]
        if normalized.startswith("-") and normalized[1:].isdigit():
            return normalized[1:]
        if normalized.isdigit():
            return normalized
        return text

    @staticmethod
    def _safe_float(value) -> float:
        try:
            if value in ("", None):
                return 0.0
            text = str(value).strip().replace("$", "").replace(",", "").replace("%", "")
            if text == "":
                return 0.0
            return float(text)
        except Exception:
            return 0.0

    @classmethod
    def _normalize_sku_category(cls, value: str) -> str:
        text = cls._safe_str(value)
        if text in {cls.CATEGORY_WFS, cls.CATEGORY_FBM, cls.CATEGORY_HISTORY}:
            return text
        return cls.CATEGORY_ALL

    @classmethod
    def _classify_sku_category(cls, row: dict) -> str:
        total_available_qty = cls._safe_float(row.get("total_available_qty", 0))
        total_inbound_units = cls._safe_float(row.get("total_inbound_units", 0))
        recent_order_count_90d = int(cls._safe_float(row.get("recent_order_count_90d", 0)))
        latest_order_type = cls._safe_str(row.get("latest_order_type"))

        if total_available_qty <= 0 and total_inbound_units <= 0 and recent_order_count_90d <= 0:
            return cls.CATEGORY_HISTORY
        if latest_order_type == "SellerFulfilled":
            return cls.CATEGORY_FBM
        if latest_order_type == "WFSFulfilled":
            return cls.CATEGORY_WFS
        if total_available_qty > 0 or total_inbound_units > 0 or cls._safe_str(row.get("warehouse_code")):
            return cls.CATEGORY_WFS
        return cls.CATEGORY_FBM

    @classmethod
    def _hydrate_sku_row(cls, row: dict) -> dict:
        row["product_id"] = cls._normalize_product_id(row.get("product_id"))
        row["recent_order_count_30d"] = int(cls._safe_float(row.get("recent_order_count_30d", 0)))
        row["recent_order_count_90d"] = int(cls._safe_float(row.get("recent_order_count_90d", 0)))
        row["latest_order_type"] = cls._safe_str(row.get("latest_order_type"))
        row["sku_category"] = cls._classify_sku_category(row)
        row["auto_disable"] = row["sku_category"] == cls.CATEGORY_HISTORY
        if row["auto_disable"]:
            row["is_active"] = 0
        return row

    def _ensure_sku_master_schema(self) -> None:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("PRAGMA table_info(sku_master)")
            columns = {str(row["name"]) for row in cursor.fetchall()}
            if "warehouse_code" not in columns:
                cursor.execute("ALTER TABLE sku_master ADD COLUMN warehouse_code TEXT DEFAULT ''")
            if "base_cost_usd" not in columns:
                cursor.execute("ALTER TABLE sku_master ADD COLUMN base_cost_usd REAL DEFAULT 0")
            if "package_length_in" not in columns:
                cursor.execute("ALTER TABLE sku_master ADD COLUMN package_length_in REAL DEFAULT 0")
            if "package_width_in" not in columns:
                cursor.execute("ALTER TABLE sku_master ADD COLUMN package_width_in REAL DEFAULT 0")
            if "package_height_in" not in columns:
                cursor.execute("ALTER TABLE sku_master ADD COLUMN package_height_in REAL DEFAULT 0")
            if "product_weight_lb" not in columns:
                cursor.execute("ALTER TABLE sku_master ADD COLUMN product_weight_lb REAL DEFAULT 0")
            if "chargeable_weight_lb" not in columns:
                cursor.execute("ALTER TABLE sku_master ADD COLUMN chargeable_weight_lb REAL DEFAULT 0")
            if "seller_tail_shipping_usd" not in columns:
                cursor.execute("ALTER TABLE sku_master ADD COLUMN seller_tail_shipping_usd REAL DEFAULT 0")
            if "wfs_total_cost_usd" not in columns:
                cursor.execute("ALTER TABLE sku_master ADD COLUMN wfs_total_cost_usd REAL DEFAULT 0")
            if "seller_total_cost_usd" not in columns:
                cursor.execute("ALTER TABLE sku_master ADD COLUMN seller_total_cost_usd REAL DEFAULT 0")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_sku_master_warehouse_code ON sku_master(warehouse_code)")
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _clamp_rate(value) -> float:
        return min(1.0, max(0.0, float(value or 0.0)))

    @classmethod
    def _contains_any(cls, text: str, keywords: tuple[str, ...]) -> bool:
        value = str(text or "").strip().lower()
        return any(keyword in value for keyword in keywords)

    @classmethod
    def _has_input_value(cls, value) -> bool:
        return cls._safe_str(value) != ""

    @classmethod
    def _merge_text(cls, new_value, old_value):
        return new_value if cls._has_input_value(new_value) else cls._safe_str(old_value)

    @classmethod
    def _merge_numeric(cls, raw_value, parsed_value, old_value):
        return parsed_value if cls._has_input_value(raw_value) else cls._safe_float(old_value)

    @staticmethod
    def _get_raw_sale_price(row):
        return (
            row.get("Sale Price ($)")
            or row.get("Sale Price")
            or row.get("Price ($)")
            or row.get("Price")
            or
            row.get("售价\n（$）")
            or row.get("售价（$）")
            or row.get("售价($)")
            or row.get("售价")
            or row.get("价格")
        )

    def _apply_formula_fields(self, payload: dict) -> dict:
        payload = dict(payload)
        exchange_rate = self._safe_float(payload.get("exchange_rate")) or self.DEFAULT_EXCHANGE_RATE
        sale_price_usd = self._safe_float(payload.get("sale_price_usd"))
        product_cost_rmb = self._safe_float(payload.get("product_cost_rmb"))
        product_cost_usd = self._safe_float(payload.get("product_cost_usd"))
        weight_kg = self._safe_float(payload.get("weight_kg"))
        package_length_in = self._safe_float(payload.get("package_length_in"))
        package_width_in = self._safe_float(payload.get("package_width_in"))
        package_height_in = self._safe_float(payload.get("package_height_in"))
        first_leg_usd = self._safe_float(payload.get("first_leg_usd"))
        monthly_storage_usd = self._safe_float(payload.get("monthly_storage_usd"))
        transaction_fee_usd = self._safe_float(payload.get("transaction_fee_usd"))
        wfs_fee_usd = self._safe_float(payload.get("wfs_fee_usd"))
        seller_tail_shipping_usd = self._safe_float(payload.get("seller_tail_shipping_usd"))
        tax_usd = self._safe_float(payload.get("tax_usd"))
        platform_commission_rate = self.DEFAULT_PLATFORM_COMMISSION_RATE
        ad_rate = self.DEFAULT_AD_RATE
        return_rate = self.get_last_month_return_rate()

        if product_cost_usd <= 0 and product_cost_rmb > 0 and exchange_rate > 0:
            product_cost_usd = round(product_cost_rmb / exchange_rate, 4)

        product_weight_lb = round(weight_kg * 2.2, 2) if weight_kg > 0 else 0.0
        dim_weight_lb = (
            (package_length_in * package_width_in * package_height_in) / 139
            if package_length_in > 0 and package_width_in > 0 and package_height_in > 0
            else 0.0
        )
        chargeable_weight_lb = float(ceil(max(product_weight_lb, dim_weight_lb) + 0.25)) if max(product_weight_lb, dim_weight_lb) > 0 else 0.0
        volume_m3 = (package_length_in * 2.54 * package_width_in * 2.54 * package_height_in * 2.54) / 1000000 if package_length_in > 0 and package_width_in > 0 and package_height_in > 0 else 0.0
        first_leg_usd = round(
            max(
                volume_m3 * 1150 / exchange_rate if exchange_rate > 0 else 0.0,
                5.5 * chargeable_weight_lb / 2.2 / exchange_rate if exchange_rate > 0 else 0.0,
            ),
            4,
        ) if (volume_m3 > 0 or chargeable_weight_lb > 0) else 0.0
        monthly_storage_usd = round((package_length_in * package_width_in * package_height_in) / 1728 * 0.75, 4) if package_length_in > 0 and package_width_in > 0 and package_height_in > 0 else 0.0
        platform_commission_rate = self.DEFAULT_PLATFORM_COMMISSION_RATE
        transaction_fee_usd = round(sale_price_usd * platform_commission_rate, 2) if sale_price_usd > 0 else 0.0
        wfs_fee_usd = self._calculate_wfs_fee(chargeable_weight_lb)
        base_cost_usd = round(
            product_cost_usd
            + first_leg_usd
            + monthly_storage_usd
            + transaction_fee_usd,
            4,
        )
        wfs_total_cost_usd = round(
            base_cost_usd + wfs_fee_usd,
            4,
        )
        seller_total_cost_usd = round(
            base_cost_usd
            + seller_tail_shipping_usd,
            4,
        )
        total_cost_usd = wfs_total_cost_usd
        gross_profit_usd = round(sale_price_usd - wfs_total_cost_usd - sale_price_usd * platform_commission_rate, 4)
        platform_gross_margin = round((gross_profit_usd / sale_price_usd), 4) if sale_price_usd else 0.0
        gross_profit_rmb = round(gross_profit_usd * exchange_rate, 4)
        net_margin = round(platform_gross_margin - ad_rate - return_rate, 4)
        net_profit_rmb = round(sale_price_usd * net_margin * exchange_rate, 4)

        payload["exchange_rate"] = exchange_rate
        payload["product_cost_usd"] = product_cost_usd
        payload["product_weight_lb"] = product_weight_lb
        payload["chargeable_weight_lb"] = chargeable_weight_lb
        payload["first_leg_usd"] = first_leg_usd
        payload["monthly_storage_usd"] = monthly_storage_usd
        payload["transaction_fee_usd"] = transaction_fee_usd
        payload["wfs_fee_usd"] = wfs_fee_usd
        payload["base_cost_usd"] = base_cost_usd
        payload["wfs_total_cost_usd"] = wfs_total_cost_usd
        payload["seller_total_cost_usd"] = seller_total_cost_usd
        payload["total_cost_usd"] = total_cost_usd
        payload["gross_profit_usd"] = gross_profit_usd
        payload["platform_gross_margin"] = platform_gross_margin
        payload["gross_profit_rmb"] = gross_profit_rmb
        payload["platform_commission_rate"] = platform_commission_rate
        payload["ad_rate"] = ad_rate
        payload["return_rate"] = return_rate
        payload["net_margin"] = net_margin
        payload["net_profit_rmb"] = net_profit_rmb
        return payload

    @staticmethod
    def _calculate_wfs_fee(chargeable_weight_lb: float) -> float:
        weight = float(chargeable_weight_lb or 0)
        if weight <= 0:
            return 0.0
        if weight <= 1:
            return 3.45
        if weight <= 2:
            return 4.95
        if weight <= 3:
            return 5.45
        if weight <= 20:
            return round(5.75 + (weight - 4) * 0.4, 2)
        if weight <= 30:
            return round(15.55 + (weight - 21) * 0.4, 2)
        if weight <= 50:
            return round(14.55 + (weight - 31) * 0.4, 2)
        return round(17.55 + (weight - 51) * 0.4, 2)

    def get_last_month_return_rate(self) -> float:
        if self._last_month_return_rate_cache is not None:
            return self._last_month_return_rate_cache

        today = datetime.now().date()
        first_day_this_month = today.replace(day=1)
        last_day_prev_month = first_day_this_month - timedelta(days=1)
        first_day_prev_month = last_day_prev_month.replace(day=1)

        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT order_status, order_type
                FROM orders
                WHERE DATE(COALESCE(payment_time, '')) >= ?
                  AND DATE(COALESCE(payment_time, '')) <= ?
                """,
                (
                    first_day_prev_month.strftime("%Y-%m-%d"),
                    last_day_prev_month.strftime("%Y-%m-%d"),
                ),
            )
            rows = [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

        actual_orders = [
            row for row in rows
            if not self._contains_any(row.get("order_status", ""), self.CANCELLED_KEYWORDS)
        ]
        total_count = len(actual_orders)
        if total_count <= 0:
            self._last_month_return_rate_cache = 0.0
            return self._last_month_return_rate_cache

        refund_count = sum(
            1
            for row in actual_orders
            if self._contains_any(row.get("order_status", ""), self.REFUND_KEYWORDS)
            or self._contains_any(row.get("order_type", ""), self.REFUND_KEYWORDS)
        )
        self._last_month_return_rate_cache = self._clamp_rate(refund_count / total_count)
        return self._last_month_return_rate_cache

    def _normalize_formula_defaults(self) -> None:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM sku_master")
            rows = [dict(row) for row in cursor.fetchall()]
            if not rows:
                conn.commit()
                return

            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            update_values = []
            for row in rows:
                normalized = self._apply_formula_fields(row)
                changed = any(
                    round(self._safe_float(row.get(field, 0)), 4) != round(self._safe_float(normalized.get(field, 0)), 4)
                    for field in (
                        "exchange_rate",
                        "product_cost_usd",
                        "base_cost_usd",
                        "wfs_total_cost_usd",
                        "seller_total_cost_usd",
                        "total_cost_usd",
                        "platform_commission_rate",
                        "gross_profit_usd",
                        "platform_gross_margin",
                        "gross_profit_rmb",
                        "ad_rate",
                        "return_rate",
                        "net_margin",
                        "net_profit_rmb",
                    )
                )
                if not changed:
                    continue
                update_values.append(
                    (
                        normalized["exchange_rate"],
                        normalized["product_cost_usd"],
                        normalized["base_cost_usd"],
                        normalized["wfs_total_cost_usd"],
                        normalized["seller_total_cost_usd"],
                        normalized["total_cost_usd"],
                        normalized["platform_commission_rate"],
                        normalized["gross_profit_usd"],
                        normalized["platform_gross_margin"],
                        normalized["gross_profit_rmb"],
                        normalized["ad_rate"],
                        normalized["return_rate"],
                        normalized["net_margin"],
                        normalized["net_profit_rmb"],
                        now_str if changed else row.get("updated_at"),
                        row["sku"],
                    )
                )

            if not update_values:
                conn.commit()
                return

            cursor.executemany(
                """
                UPDATE sku_master
                SET exchange_rate = ?,
                    product_cost_usd = ?,
                    base_cost_usd = ?,
                    wfs_total_cost_usd = ?,
                    seller_total_cost_usd = ?,
                    total_cost_usd = ?,
                    platform_commission_rate = ?,
                    gross_profit_usd = ?,
                    platform_gross_margin = ?,
                    gross_profit_rmb = ?,
                    ad_rate = ?,
                    return_rate = ?,
                    net_margin = ?,
                    net_profit_rmb = ?,
                    updated_at = ?
                WHERE sku = ?
                """,
                update_values,
            )
            conn.commit()
        finally:
            conn.close()

    def _try_normalize_formula_defaults(self) -> None:
        try:
            self._normalize_formula_defaults()
        except sqlite3.OperationalError as exc:
            if "database is locked" in str(exc).lower():
                self.logger.warning("Skip sku formula normalization during startup because database is locked.")
                return
            raise

    def get_listing_sync_store_options(self) -> list[dict]:
        configs = self.walmart_api_service.load_all_configs()
        if not configs:
            return []

        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT store_code, store_name
                FROM stores
                WHERE is_enabled = 1
                ORDER BY store_code
                """
            )
            store_name_map = {
                str(row["store_code"]).strip(): str(row["store_name"]).strip()
                for row in cursor.fetchall()
            }
        finally:
            conn.close()

        options = []
        for store_code in sorted(configs.keys()):
            if not isinstance(configs.get(store_code), dict):
                continue
            options.append(
                {
                    "store_code": store_code,
                    "store_name": store_name_map.get(store_code, store_code),
                }
            )
        return options

    def _listing_sync_store_label(self, cursor, store_code: str) -> str:
        cursor.execute(
            """
            SELECT store_name
            FROM stores
            WHERE store_code = ?
            LIMIT 1
            """,
            (store_code,),
        )
        row = cursor.fetchone()
        store_name = self._safe_str(row["store_name"] if row else "")
        return f"{store_name} ({store_code})" if store_name else store_code

    def _find_listing_quality_target_sku(
        self,
        cursor,
        raw_sku: str,
        raw_item_id: str,
        store_code: str,
        store_label: str,
    ) -> str:
        store_values = [store_label, store_code, ""]
        if raw_sku:
            for store_value in store_values:
                cursor.execute(
                    """
                    SELECT sku
                    FROM sku_master
                    WHERE sku = ?
                      AND COALESCE(store, '') = ?
                    LIMIT 1
                    """,
                    (raw_sku, store_value),
                )
                row = cursor.fetchone()
                if row:
                    return str(row["sku"]).strip()

        if raw_item_id:
            for store_value in store_values:
                cursor.execute(
                    """
                    SELECT sku
                    FROM sku_master
                    WHERE product_id = ?
                      AND COALESCE(store, '') = ?
                    LIMIT 1
                    """,
                    (raw_item_id, store_value),
                )
                row = cursor.fetchone()
                if row:
                    return str(row["sku"]).strip()

        return ""

    def _create_listing_quality_sku_stub(
        self,
        cursor,
        item: dict,
        raw_sku: str,
        raw_item_id: str,
        store_label: str,
        now_str: str,
    ) -> str:
        if not raw_sku:
            return ""

        cursor.execute("SELECT sku FROM sku_master WHERE sku = ? LIMIT 1", (raw_sku,))
        if cursor.fetchone():
            return ""

        product_name = self._safe_str(item.get("productName"))
        category_name = self._safe_str(item.get("categoryName"))
        cursor.execute(
            """
            INSERT INTO sku_master (
                sku,
                product_id,
                product_name,
                product_name_en,
                store,
                primary_category_path,
                exchange_rate,
                platform_commission_rate,
                ad_rate,
                return_rate,
                is_active,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                raw_sku,
                raw_item_id,
                product_name,
                product_name,
                store_label,
                category_name,
                self.DEFAULT_EXCHANGE_RATE,
                self.DEFAULT_PLATFORM_COMMISSION_RATE,
                self.DEFAULT_AD_RATE,
                self.get_last_month_return_rate(),
                now_str,
                now_str,
            ),
        )
        return raw_sku

    def _listing_quality_target_item_ids(self, cursor, store_code: str, store_label: str) -> list[str]:
        cursor.execute(
            """
            SELECT DISTINCT sm.product_id
            FROM sku_master sm
            WHERE COALESCE(sm.product_id, '') <> ''
              AND (
                  COALESCE(sm.store, '') IN (?, ?)
                  OR EXISTS (
                      SELECT 1
                      FROM inventory_wfs iw
                      WHERE iw.sku = sm.sku
                        AND iw.store_code = ?
                        AND (
                            COALESCE(iw.total_available_qty, 0) > 0
                            OR COALESCE(iw.wfs_inbound_units, iw.inbound_units, 0) > 0
                        )
                  )
              )
            ORDER BY sm.product_id
            """,
            (store_label, store_code, store_code),
        )
        item_ids = []
        for row in cursor.fetchall():
            item_id = self._normalize_product_id(row["product_id"])
            if item_id and item_id not in item_ids:
                item_ids.append(item_id)
        return item_ids

    @staticmethod
    def _extract_listing_score_value(values: list[dict], target_name: str) -> float:
        target = str(target_name or "").strip().lower()
        for value in values or []:
            score_type = str((value or {}).get("scoreType", "")).strip().lower()
            if score_type == target:
                try:
                    return float((value or {}).get("scoreValue") or 0)
                except Exception:
                    return 0.0
        return 0.0

    @staticmethod
    def _collect_issue_titles(section) -> list[str]:
        titles: list[str] = []
        if isinstance(section, dict):
            nested_issues = section.get("issues")
            if isinstance(nested_issues, list):
                for issue in nested_issues:
                    if isinstance(issue, dict):
                        title = str(issue.get("title", "")).strip()
                        if title:
                            titles.append(title)
                        nested_nested = issue.get("issues")
                        if isinstance(nested_nested, list):
                            for nested in nested_nested:
                                if isinstance(nested, dict):
                                    nested_title = str(nested.get("title", "")).strip()
                                    if nested_title:
                                        titles.append(nested_title)
        return titles

    def _build_listing_issue_summary(self, item: dict) -> tuple[int, str]:
        score_details = item.get("scoreDetails", {}) or {}
        content = score_details.get("contentAndDiscoverability", {}) or {}
        offer = score_details.get("offer", {}) or {}
        rating_reviews = score_details.get("ratingReviews", {}) or {}

        issue_count = int(content.get("issueCount", 0) or 0) + int(offer.get("issueCount", 0) or 0) + int(rating_reviews.get("issueCount", 0) or 0)
        titles = []
        titles.extend(self._collect_issue_titles(content))
        titles.extend(self._collect_issue_titles(rating_reviews))
        titles.extend(self._collect_issue_titles(offer))
        titles = [title for idx, title in enumerate(titles) if title and title not in titles[:idx]]
        summary = "；".join(titles[:6])
        return issue_count, summary

    def sync_listing_quality(self, store_code: str, progress_callback=None) -> dict:
        store_code = self._safe_str(store_code)
        if not store_code:
            raise ValueError("Select a store to sync.")

        config = self.walmart_api_service.get_store_config(store_code)
        if not config.get("client_id") or not config.get("client_secret"):
            raise ValueError("The current store does not have Walmart API credentials configured.")

        if progress_callback is not None:
            progress_callback({"message": f"Connecting to the Walmart Listing Quality API: {store_code}"})

        create_db_backup(f"sync_listing_quality_{store_code}")
        conn = get_connection()
        try:
            cursor = conn.cursor()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            store_label = self._listing_sync_store_label(cursor, store_code)
            items = []
            default_count = 0
            targeted_count = 0
            target_item_ids = self._listing_quality_target_item_ids(cursor, store_code, store_label)
            if target_item_ids:
                if progress_callback is not None:
                    progress_callback(
                        {
                            "stage": "fetch_listing_quality_query",
                            "message": f"Backfilling Listing Quality for local WFS items: {len(target_item_ids)} Item IDs",
                            "current": 0,
                            "total": len(target_item_ids),
                        }
                    )
                items = self.walmart_api_service.fetch_listing_quality_items_by_query(
                    config,
                    "itemId",
                    target_item_ids,
                    progress_callback=progress_callback,
                )
                targeted_count = len(items)

            try:
                default_items = self.walmart_api_service.fetch_listing_quality_items(config, progress_callback=progress_callback)
                default_count = len(default_items)
            except Exception as exc:
                message = str(exc)
                if "429" in message or "REQUEST_THRESHOLD_VIOLATED" in message or "rate limit" in message.lower():
                    if not items:
                        raise ValueError(
                            "The Walmart Listing Quality API rate limit is still active for this store. "
                            "Please wait 10-30 minutes before syncing this store again."
                        ) from exc
                    default_items = []
                    if progress_callback is not None:
                        progress_callback(
                            {
                                "stage": "fetch_listing_quality",
                                "message": "Default Listing Quality list was rate limited; saving targeted WFS backfill results.",
                            }
                        )
                else:
                    raise

            merged_items = {}
            for item in items + default_items:
                key = (
                    self._normalize_product_id(item.get("itemId")),
                    self._normalize_sku(item.get("sku")),
                )
                merged_items[key] = item
            items = list(merged_items.values())

            if not items:
                conn.commit()
                return {
                    "success": True,
                    "store_code": store_code,
                    "total_items": 0,
                    "default_count": default_count,
                    "targeted_count": targeted_count,
                    "matched_count": 0,
                    "updated_count": 0,
                    "created_count": 0,
                    "unmatched_count": 0,
                    "message": f"Listing quality sync completed for {store_code}: API returned no data.",
                }
            matched_count = 0
            updated_count = 0
            created_count = 0
            unmatched_count = 0

            for index, item in enumerate(items, 1):
                raw_sku = self._normalize_sku(item.get("sku"))
                raw_item_id = self._normalize_product_id(item.get("itemId"))
                if progress_callback is not None:
                    progress_callback(
                        {
                            "stage": "sync_listing_quality",
                            "message": f"Writing listing quality data ({index}/{len(items)}): {raw_sku or raw_item_id or '-'}",
                            "current": index,
                            "total": len(items),
                        }
                    )

                target_sku = self._find_listing_quality_target_sku(
                    cursor,
                    raw_sku,
                    raw_item_id,
                    store_code,
                    store_label,
                )
                if not target_sku:
                    target_sku = self._create_listing_quality_sku_stub(
                        cursor,
                        item,
                        raw_sku,
                        raw_item_id,
                        store_label,
                        now_str,
                    )
                    if target_sku:
                        created_count += 1
                if not target_sku:
                    unmatched_count += 1
                    continue

                score_data = item.get("qualityScoreData", {}) or {}
                values = score_data.get("values", []) or []
                issue_count, issue_summary = self._build_listing_issue_summary(item)

                payload = {
                    "listing_quality_score": round(float(score_data.get("score", 0) or 0), 4),
                    "content_discoverability_score": round(self._extract_listing_score_value(values, "content & discoverability"), 4),
                    "offer_score": round(self._extract_listing_score_value(values, "offer"), 4),
                    "rating_review_score": round(self._extract_listing_score_value(values, "rating & reviews"), 4),
                    "shipping_score": round(self._extract_listing_score_value(values, "shipping speed"), 4),
                    "price_score": round(self._extract_listing_score_value(values, "price competitiveness"), 4),
                    "publish_instock_score": round(self._extract_listing_score_value(values, "published and in stock"), 4),
                    "listing_issue_count": issue_count,
                    "listing_issue_summary": issue_summary,
                    "listing_quality_store_code": store_code,
                    "listing_quality_updated_at": self._safe_str(item.get("updatedTimestamp")) or now_str,
                    "updated_at": now_str,
                    "target_sku": target_sku,
                }

                cursor.execute(
                    """
                    UPDATE sku_master
                    SET listing_quality_score = ?,
                        content_discoverability_score = ?,
                        offer_score = ?,
                        rating_review_score = ?,
                        shipping_score = ?,
                        price_score = ?,
                        publish_instock_score = ?,
                        listing_issue_count = ?,
                        listing_issue_summary = ?,
                        listing_quality_store_code = ?,
                        listing_quality_updated_at = ?,
                        updated_at = ?
                    WHERE sku = ?
                    """,
                    (
                        payload["listing_quality_score"],
                        payload["content_discoverability_score"],
                        payload["offer_score"],
                        payload["rating_review_score"],
                        payload["shipping_score"],
                        payload["price_score"],
                        payload["publish_instock_score"],
                        payload["listing_issue_count"],
                        payload["listing_issue_summary"],
                        payload["listing_quality_store_code"],
                        payload["listing_quality_updated_at"],
                        payload["updated_at"],
                        payload["target_sku"],
                    ),
                )
                matched_count += 1
                updated_count += cursor.rowcount

            conn.commit()
            return {
                "success": True,
                "store_code": store_code,
                "total_items": len(items),
                "default_count": default_count,
                "targeted_count": targeted_count,
                "matched_count": matched_count,
                "updated_count": updated_count,
                "created_count": created_count,
                "unmatched_count": unmatched_count,
                "message": (
                    f"Listing quality sync completed: {store_code}; "
                    f"API returned {len(items)} rows "
                    f"(default {default_count}, WFS backfill {targeted_count}), matched {matched_count}, "
                    f"updated {updated_count}, created {created_count}, unmatched {unmatched_count}"
                ),
            }
        except Exception as exc:
            conn.rollback()
            self.logger.exception("Listing quality sync failed")
            message = str(exc)
            if "429" in message or "REQUEST_THRESHOLD_VIOLATED" in message:
                raise ValueError("The Walmart Listing Quality API is rate limited right now. Please try again later.") from exc
            raise
        finally:
            conn.close()

    def _clean_invalid_and_deduplicate_sku_master(self) -> None:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT rowid AS row_id, sku
                FROM sku_master
                ORDER BY COALESCE(updated_at, '') DESC,
                         COALESCE(created_at, '') DESC,
                         rowid DESC
                """
            )
            rows = cursor.fetchall()
            keep_skus = set()
            delete_rowids = []
            update_items = []

            for row in rows:
                rowid = row["row_id"]
                normalized_sku = self._normalize_sku(row["sku"])
                if not self._is_valid_sku(normalized_sku):
                    delete_rowids.append(rowid)
                    continue
                if normalized_sku in keep_skus:
                    delete_rowids.append(rowid)
                    continue
                keep_skus.add(normalized_sku)
                if normalized_sku != self._safe_str(row["sku"]):
                    update_items.append((normalized_sku, rowid))

            if delete_rowids:
                cursor.executemany("DELETE FROM sku_master WHERE rowid = ?", [(rowid,) for rowid in delete_rowids])
            if update_items:
                cursor.executemany("UPDATE sku_master SET sku = ? WHERE rowid = ?", update_items)
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _normalize_header_text(value) -> str:
        text = str(value or "").strip().lower()
        for old, new in (
            ("\n", ""),
            ("\r", ""),
            ("\t", ""),
            (" ", ""),
            ("	", ""),
            (" ", ""),
            ("\uff08", "("),
            ("\uff09", ")"),
            ("\u3010", "["),
            ("\u3011", "]"),
            ("\uff1a", ":"),
            ("-", ""),
            ("_", ""),
            ("/", ""),
            ("\\", ""),
        ):
            text = text.replace(old, new)
        return text

    @classmethod
    def _standardize_import_columns(cls, df):
        alias_map = {
            "SKU": ["sku", "skuid", "sku id", "seller sku", "sellersku", "seller_sku", "merchant sku", "merchantsku", "item sku", "itemsku", "primaryvariant"],
            "Store": ["store", "store name", "shop", "shop name"],
            "Parent SKU": ["parent sku", "parentsku", "parent_sku"],
            "Product ID": ["product id", "productid", "item id", "itemid", "id"],
            "WFS Warehouse Code": ["wfs warehouse code", "warehouse code", "warehouse", "warehousecode", "fulfillment center", "fulfillmentcenter", "fc", "fc code", "fccode"],
            "Primary Category Path": ["primary category path", "primarycategorypath", "category path", "categorypath"],
            "English Name": ["english name", "englishname", "productnameen", "product name", "name"],
            "Localized Name": ["localized name", "chinese name", "chinesename", "productnamecn", "namecn"],
            "Exchange Rate": ["exchange rate", "exchangerate", "rate"],
            "Sale Price ($)": ["sale price ($)", "sale price", "saleprice", "price", "price($)", "priceusd"],
            "Volume": ["volume", "size"],
            "Weight (kg)": ["weight (kg)", "weightkg", "weight"],
            "Product Cost (RMB)": ["product cost (rmb)", "product cost rmb", "productcostrmb"],
            "Product Cost ($)": ["product cost ($)", "product cost usd", "productcostusd"],
            "First-leg Cost ($)": ["first-leg cost ($)", "first leg", "firstleg", "firstlegusd"],
            "Platform Commission Rate": ["platform commission rate", "commission rate", "commissionrate"],
            "Monthly Storage ($)": ["monthly storage ($)", "monthly storage", "monthlystorage"],
            "Transaction Fee ($)": ["transaction fee ($)", "transaction fee", "transactionfee"],
            "WFS Fulfillment Fee": ["wfs fulfillment fee", "wfs fee", "wfsfee", "fulfillmentfee"],
            "Seller Tail Shipping ($)": ["seller tail shipping ($)", "seller tail shipping", "sellertailshipping", "seller shipping", "sellershipping", "self fulfilled tail shipping", "tail shipping", "tailshipping"],
            "Tax ($)": ["tax ($)", "tax", "taxusd"],
            "Total Cost ($)": ["total cost ($)", "total cost", "totalcost"],
            "Gross Profit ($)": ["gross profit ($)", "gross profit", "grossprofit"],
            "Offer Start Date": ["offer start date", "offerstartdate", "start date", "offer date"],
            "Reviews Count": ["reviews count", "reviewscount", "review count", "reviewcount"],
            "Average Rating": ["average rating", "averagerating", "rating", "avg rating", "avgrating"],
            "Primary Image URL": ["primary image url", "primaryimageurl", "image url", "imageurl", "main image url"],
            "Item Page URL": ["item page url", "itempageurl", "page url", "product url", "item url"],
            "Platform Gross Margin": ["platform gross margin", "gross margin", "grossmargin", "platformgrossmargin"],
            "Gross Profit (RMB)": ["gross profit (rmb)", "gross profit rmb", "grossprofitrmb"],
            "Ad Rate": ["ad rate", "adrate"],
            "Return Rate": ["return rate", "returnrate"],
            "Net Margin": ["net margin", "netmargin"],
            "Net Profit ($)": ["net profit ($)", "net profit usd", "net profit (usd)", "netprofitusd", "net profit (rmb)", "net profit rmb", "netprofitrmb"],
        }

        normalized_aliases = {}
        for target, aliases in alias_map.items():
            values = {cls._normalize_header_text(target)}
            values.update(cls._normalize_header_text(alias) for alias in aliases)
            normalized_aliases[target] = values

        rename_map = {}
        used_targets = set()
        for column in df.columns:
            normalized_column = cls._normalize_header_text(column)
            for target, aliases in normalized_aliases.items():
                if target in used_targets:
                    continue
                if normalized_column in aliases:
                    rename_map[column] = target
                    used_targets.add(target)
                    break

        renamed = df.rename(columns=rename_map)
        if "Product ID" not in renamed.columns and "ID" in df.columns:
            renamed["Product ID"] = df["ID"]
        if "English Name" not in renamed.columns and "Name" in df.columns:
            renamed["English Name"] = df["Name"]
        if "SKU" not in renamed.columns:
            if "ID" in df.columns:
                renamed["SKU"] = df["ID"]
            elif "Product ID" in renamed.columns:
                renamed["SKU"] = renamed["Product ID"]
        return renamed

    @classmethod
    def _load_sku_import_table(cls, file_path: str):
        path = Path(file_path)
        if path.suffix.lower() not in (".xlsx", ".xls"):
            return read_table(file_path)

        excel = pd.ExcelFile(path)
        preferred_sheets = []
        for sheet_name in excel.sheet_names:
            normalized = cls._normalize_header_text(sheet_name)
            if normalized in ("总表", "total", "all", "sheet1"):
                preferred_sheets.append(sheet_name)
        for sheet_name in excel.sheet_names:
            normalized = cls._normalize_header_text(sheet_name)
            if normalized in ("报告", "report"):
                continue
            if sheet_name not in preferred_sheets:
                preferred_sheets.append(sheet_name)

        for sheet_name in preferred_sheets:
            df = pd.read_excel(path, sheet_name=sheet_name)
            df = df.fillna("")
            standardized = cls._standardize_import_columns(df)
            if "SKU" in standardized.columns:
                return standardized

        return read_table(file_path)

    @classmethod
    def _load_report_group_import_table(cls, file_path: str):
        df = read_table(file_path).fillna("")
        rename_map = {}
        for column in df.columns:
            normalized = cls._normalize_header_text(column)
            if normalized in {
                cls._normalize_header_text("SKU"),
                cls._normalize_header_text("seller sku"),
                cls._normalize_header_text("sellersku"),
                cls._normalize_header_text("merchant sku"),
                cls._normalize_header_text("merchantsku"),
            }:
                rename_map[column] = "SKU"
            elif normalized in {
                cls._normalize_header_text("Product ID"),
                cls._normalize_header_text("产品ID"),
                cls._normalize_header_text("product id"),
                cls._normalize_header_text("productid"),
                cls._normalize_header_text("item id"),
                cls._normalize_header_text("itemid"),
                cls._normalize_header_text("id"),
            }:
                rename_map[column] = "Product ID"
            elif normalized in {
                cls._normalize_header_text("Report Group"),
                cls._normalize_header_text("汇报分组"),
                cls._normalize_header_text("报告分组"),
                cls._normalize_header_text("老板分组"),
                cls._normalize_header_text("分组"),
                cls._normalize_header_text("分类"),
                cls._normalize_header_text("report group"),
                cls._normalize_header_text("reportgroup"),
            }:
                rename_map[column] = "Report Group"
        return df.rename(columns=rename_map)

    def import_sku_master(self, file_path: str) -> dict:
        return self.import_sku_master_with_price_mode(file_path, price_conflict_mode="use_new")

    def preview_sku_import_columns(self, file_path: str) -> dict:
        df = self._load_sku_import_table(file_path)
        df = df.fillna("")
        standardized = self._standardize_import_columns(df)

        expected_columns = list(self.SKU_IMPORT_REQUIRED_COLUMNS) + list(self.SKU_IMPORT_OPTIONAL_COLUMNS)
        recognized_columns = [column for column in expected_columns if column in standardized.columns]
        missing_required = [column for column in self.SKU_IMPORT_REQUIRED_COLUMNS if column not in standardized.columns]
        missing_optional = [column for column in self.SKU_IMPORT_OPTIONAL_COLUMNS if column not in standardized.columns]

        return {
            "file_path": str(Path(file_path).resolve()),
            "file_name": Path(file_path).name,
            "total_columns": len(df.columns),
            "original_columns": [str(column) for column in df.columns],
            "recognized_columns": recognized_columns,
            "missing_required": missing_required,
            "missing_optional": missing_optional,
        }

    def preview_sku_price_changes(self, file_path: str) -> dict:
        df = self._load_sku_import_table(file_path)
        df = df.fillna("")
        df = self._standardize_import_columns(df)

        if "SKU" not in df.columns:
            raise ValueError("SKU master data is missing required field: SKU")

        conn = get_connection()
        try:
            cursor = conn.cursor()
            price_changed_items = []
            for _, row in df.iterrows():
                sku = self._normalize_sku(row.get("SKU"))
                raw_sale_price = self._get_raw_sale_price(row)
                if not sku or not self._is_valid_sku(sku) or not self._has_input_value(raw_sale_price):
                    continue

                new_sale_price = self._safe_float(raw_sale_price)
                cursor.execute("SELECT sale_price_usd FROM sku_master WHERE sku = ?", (sku,))
                exists = cursor.fetchone()
                if not exists:
                    continue

                old_sale_price = self._safe_float(exists["sale_price_usd"])
                if round(old_sale_price, 4) != round(new_sale_price, 4):
                    price_changed_items.append(
                        {
                            "sku": sku,
                            "old_price": round(old_sale_price, 4),
                            "new_price": round(new_sale_price, 4),
                        }
                    )

            return {
                "price_changed_count": len(price_changed_items),
                "price_changed_items": price_changed_items,
            }
        finally:
            conn.close()

    def import_sku_master_with_price_mode(self, file_path: str, price_conflict_mode: str = "use_new") -> dict:
        df = self._load_sku_import_table(file_path)
        df = df.fillna("")
        df = self._standardize_import_columns(df)

        required_columns = ["SKU"]
        missing = [col for col in required_columns if col not in df.columns]
        if missing:
            raise ValueError(f"SKU master data is missing required fields: {', '.join(missing)}")

        create_db_backup("import_sku_master")
        conn = get_connection()
        inserted_count = 0
        updated_count = 0
        price_changed_items = []

        try:
            cursor = conn.cursor()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            for _, row in df.iterrows():
                sku = self._normalize_sku(row.get("SKU"))
                if not sku or not self._is_valid_sku(sku):
                    continue

                incoming = {
                    "sku": sku,
                    "store": self._safe_str(row.get("Store")),
                    "parent_sku": self._normalize_sku(row.get("Parent SKU")),
                    "product_id": self._normalize_product_id(row.get("Product ID")),
                    "warehouse_code": self._safe_str(row.get("WFS Warehouse Code")),
                    "variant_group_id": "",
                    "primary_category_path": self._safe_str(row.get("Primary Category Path")),
                    "product_name_en": self._safe_str(row.get("English Name")),
                    "product_name_cn": self._safe_str(row.get("Localized Name")),
                    "product_group": "",
                    "exchange_rate": self._safe_float(row.get("Exchange Rate")),
                    "sale_price_usd": self._safe_float(self._get_raw_sale_price(row)),
                    "volume": self._safe_str(row.get("Volume")),
                    "weight_kg": self._safe_float(row.get("Weight (kg)")),
                    "product_cost_rmb": self._safe_float(row.get("Product Cost (RMB)")),
                    "product_cost_usd": self._safe_float(row.get("Product Cost ($)")),
                    "first_leg_usd": self._safe_float(row.get("First-leg Cost ($)")),
                    "platform_commission_rate": self._safe_float(row.get("Platform Commission Rate")),
                    "monthly_storage_usd": self._safe_float(row.get("Monthly Storage ($)")),
                    "transaction_fee_usd": self._safe_float(row.get("Transaction Fee ($)")),
                    "wfs_fee_usd": self._safe_float(row.get("WFS Fulfillment Fee")),
                    "seller_tail_shipping_usd": self._safe_float(row.get("Seller Tail Shipping ($)")),
                    "tax_usd": self._safe_float(row.get("Tax ($)")),
                    "total_cost_usd": self._safe_float(row.get("Total Cost ($)")),
                    "gross_profit_usd": self._safe_float(row.get("Gross Profit ($)")),
                    "offer_start_date": self._safe_str(row.get("Offer Start Date")),
                    "reviews_count": int(self._safe_float(row.get("Reviews Count"))),
                    "average_rating": self._safe_float(row.get("Average Rating")),
                    "primary_image_url": self._safe_str(row.get("Primary Image URL")),
                    "item_page_url": self._safe_str(row.get("Item Page URL")),
                    "platform_gross_margin": self._safe_float(row.get("Platform Gross Margin")),
                    "gross_profit_rmb": self._safe_float(row.get("Gross Profit (RMB)")),
                    "ad_rate": self._safe_float(row.get("Ad Rate")),
                    "return_rate": self._safe_float(row.get("Return Rate")),
                    "net_margin": self._safe_float(row.get("Net Margin")),
                    "net_profit_rmb": self._safe_float(row.get("Net Profit ($)")) * (self._safe_float(row.get("Exchange Rate")) or self.DEFAULT_EXCHANGE_RATE),
                }

                cursor.execute("SELECT * FROM sku_master WHERE sku = ?", (sku,))
                exists = cursor.fetchone()

                if exists:
                    existing = dict(exists)
                    old_sale_price_usd = self._safe_float(existing.get("sale_price_usd", 0))
                    raw_sale_price = self._get_raw_sale_price(row)
                    merged_sale_price_usd = self._merge_numeric(
                        raw_sale_price,
                        incoming["sale_price_usd"],
                        existing.get("sale_price_usd", 0),
                    )
                    if self._has_input_value(raw_sale_price) and round(old_sale_price_usd, 4) != round(self._safe_float(raw_sale_price), 4):
                        if price_conflict_mode == "keep_old":
                            merged_sale_price_usd = old_sale_price_usd
                        else:
                            merged_sale_price_usd = self._safe_float(raw_sale_price)
                    data = {
                        "sku": sku,
                        "store": self._merge_text(incoming.get("store", ""), existing.get("store", "")),
                        "parent_sku": self._merge_text(incoming.get("parent_sku", ""), existing.get("parent_sku", "")),
                        "product_id": self._merge_text(incoming["product_id"], existing.get("product_id", "")),
                        "warehouse_code": self._merge_text(incoming["warehouse_code"], existing.get("warehouse_code", "")),
                        "variant_group_id": self._merge_text(incoming["variant_group_id"], existing.get("variant_group_id", "")),
                        "primary_category_path": self._merge_text(incoming["primary_category_path"], existing.get("primary_category_path", "")),
                        "product_name_en": self._merge_text(incoming["product_name_en"], existing.get("product_name_en", "")),
                        "product_name_cn": self._merge_text(incoming["product_name_cn"], existing.get("product_name_cn", "")),
                        "product_group": self._merge_text(incoming["product_group"], existing.get("product_group", "")),
                        "exchange_rate": self._merge_numeric(row.get("Exchange Rate"), incoming["exchange_rate"], existing.get("exchange_rate", 0)),
                        "sale_price_usd": merged_sale_price_usd,
                        "volume": self._merge_text(incoming["volume"], existing.get("volume", "")),
                        "weight_kg": self._merge_numeric(row.get("Weight (kg)"), incoming["weight_kg"], existing.get("weight_kg", 0)),
                        "product_cost_rmb": self._merge_numeric(row.get("Product Cost (RMB)"), incoming["product_cost_rmb"], existing.get("product_cost_rmb", 0)),
                        "product_cost_usd": self._merge_numeric(row.get("Product Cost ($)"), incoming["product_cost_usd"], existing.get("product_cost_usd", 0)),
                        "first_leg_usd": self._merge_numeric(row.get("First-leg Cost ($)"), incoming["first_leg_usd"], existing.get("first_leg_usd", 0)),
                        "platform_commission_rate": self._merge_numeric(row.get("Platform Commission Rate"), incoming["platform_commission_rate"], existing.get("platform_commission_rate", 0)),
                        "monthly_storage_usd": self._merge_numeric(row.get("Monthly Storage ($)"), incoming["monthly_storage_usd"], existing.get("monthly_storage_usd", 0)),
                        "transaction_fee_usd": self._merge_numeric(row.get("Transaction Fee ($)"), incoming["transaction_fee_usd"], existing.get("transaction_fee_usd", 0)),
                        "wfs_fee_usd": self._merge_numeric(row.get("WFS Fulfillment Fee"), incoming["wfs_fee_usd"], existing.get("wfs_fee_usd", 0)),
                        "seller_tail_shipping_usd": self._merge_numeric(row.get("Seller Tail Shipping ($)"), incoming["seller_tail_shipping_usd"], existing.get("seller_tail_shipping_usd", 0)),
                        "tax_usd": self._merge_numeric(row.get("Tax ($)"), incoming["tax_usd"], existing.get("tax_usd", 0)),
                        "total_cost_usd": self._merge_numeric(row.get("Total Cost ($)"), incoming["total_cost_usd"], existing.get("total_cost_usd", 0)),
                        "gross_profit_usd": self._merge_numeric(row.get("Gross Profit ($)"), incoming["gross_profit_usd"], existing.get("gross_profit_usd", 0)),
                        "offer_start_date": self._merge_text(incoming["offer_start_date"], existing.get("offer_start_date", "")),
                        "reviews_count": self._merge_numeric(row.get("Reviews Count"), incoming["reviews_count"], existing.get("reviews_count", 0)),
                        "average_rating": self._merge_numeric(row.get("Average Rating"), incoming["average_rating"], existing.get("average_rating", 0)),
                        "primary_image_url": self._merge_text(incoming["primary_image_url"], existing.get("primary_image_url", "")),
                        "item_page_url": self._merge_text(incoming["item_page_url"], existing.get("item_page_url", "")),
                        "platform_gross_margin": self._merge_numeric(row.get("Platform Gross Margin"), incoming["platform_gross_margin"], existing.get("platform_gross_margin", 0)),
                        "gross_profit_rmb": self._merge_numeric(row.get("Gross Profit (RMB)"), incoming["gross_profit_rmb"], existing.get("gross_profit_rmb", 0)),
                        "ad_rate": self._merge_numeric(row.get("Ad Rate"), incoming["ad_rate"], existing.get("ad_rate", 0)),
                        "return_rate": self._merge_numeric(row.get("Return Rate"), incoming["return_rate"], existing.get("return_rate", 0)),
                        "net_margin": self._merge_numeric(row.get("Net Margin"), incoming["net_margin"], existing.get("net_margin", 0)),
                        "net_profit_rmb": self._merge_numeric(row.get("Net Profit ($)"), incoming["net_profit_rmb"], existing.get("net_profit_rmb", 0)),
                    }
                    data = self._apply_formula_fields(data)
                    cursor.execute(
                        """
                        UPDATE sku_master
                        SET store = ?,
                            parent_sku = ?,
                            product_id = ?,
                            warehouse_code = ?,
                            variant_group_id = ?,
                            primary_category_path = ?,
                            product_name = ?,
                            product_name_en = ?,
                            product_name_cn = ?,
                            product_group = ?,
                            exchange_rate = ?,
                            sale_price_usd = ?,
                            volume = ?,
                            weight_kg = ?,
                            product_cost_rmb = ?,
                            product_cost_usd = ?,
                            first_leg_usd = ?,
                            platform_commission_rate = ?,
                            monthly_storage_usd = ?,
                            transaction_fee_usd = ?,
                            base_cost_usd = ?,
                            wfs_fee_usd = ?,
                            seller_tail_shipping_usd = ?,
                            wfs_total_cost_usd = ?,
                            seller_total_cost_usd = ?,
                            tax_usd = ?,
                            total_cost_usd = ?,
                            gross_profit_usd = ?,
                            offer_start_date = ?,
                            reviews_count = ?,
                            average_rating = ?,
                            primary_image_url = ?,
                            item_page_url = ?,
                            platform_gross_margin = ?,
                            gross_profit_rmb = ?,
                            ad_rate = ?,
                            return_rate = ?,
                            net_margin = ?,
                            net_profit_rmb = ?,
                            is_active = 1,
                            updated_at = ?
                        WHERE sku = ?
                        """,
                        (
                            data["store"],
                            data["parent_sku"],
                            data["product_id"],
                            data["warehouse_code"],
                            data["variant_group_id"],
                            data["primary_category_path"],
                            data["product_name_cn"] or data["product_name_en"],
                            data["product_name_en"],
                            data["product_name_cn"],
                            data["product_group"],
                            data["exchange_rate"],
                            data["sale_price_usd"],
                            data["volume"],
                            data["weight_kg"],
                            data["product_cost_rmb"],
                            data["product_cost_usd"],
                            data["first_leg_usd"],
                            data["platform_commission_rate"],
                            data["monthly_storage_usd"],
                            data["transaction_fee_usd"],
                            data["base_cost_usd"],
                            data["wfs_fee_usd"],
                            data["seller_tail_shipping_usd"],
                            data["wfs_total_cost_usd"],
                            data["seller_total_cost_usd"],
                            data["tax_usd"],
                            data["total_cost_usd"],
                            data["gross_profit_usd"],
                            data["offer_start_date"],
                            int(data["reviews_count"]),
                            data["average_rating"],
                            data["primary_image_url"],
                            data["item_page_url"],
                            data["platform_gross_margin"],
                            data["gross_profit_rmb"],
                            data["ad_rate"],
                            data["return_rate"],
                            data["net_margin"],
                            data["net_profit_rmb"],
                            now_str,
                            sku,
                        ),
                    )
                    updated_count += 1
                    if self._has_input_value(raw_sale_price):
                        new_sale_price_usd = self._safe_float(data.get("sale_price_usd", 0))
                        if round(old_sale_price_usd, 4) != round(new_sale_price_usd, 4):
                            price_changed_items.append(
                                {
                                    "sku": sku,
                                    "old_price": round(old_sale_price_usd, 4),
                                    "new_price": round(new_sale_price_usd, 4),
                                }
                            )
                else:
                    data = self._apply_formula_fields(incoming)
                    cursor.execute(
                        """
                        INSERT INTO sku_master (
                            sku,
                            store,
                            parent_sku,
                            product_id,
                            warehouse_code,
                            variant_group_id,
                            primary_category_path,
                            product_name,
                            product_name_en,
                            product_name_cn,
                            product_group,
                            exchange_rate,
                            sale_price_usd,
                            volume,
                            weight_kg,
                            product_cost_rmb,
                            product_cost_usd,
                            first_leg_usd,
                            platform_commission_rate,
                            monthly_storage_usd,
                            transaction_fee_usd,
                            base_cost_usd,
                            wfs_fee_usd,
                            seller_tail_shipping_usd,
                            wfs_total_cost_usd,
                            seller_total_cost_usd,
                            tax_usd,
                            total_cost_usd,
                            gross_profit_usd,
                            offer_start_date,
                            reviews_count,
                            average_rating,
                            primary_image_url,
                            item_page_url,
                            platform_gross_margin,
                            gross_profit_rmb,
                            ad_rate,
                            return_rate,
                            net_margin,
                            net_profit_rmb,
                            is_active,
                            created_at,
                            updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            sku,
                            data.get("store", ""),
                            data.get("parent_sku", ""),
                            data["product_id"],
                            data["warehouse_code"],
                            data["variant_group_id"],
                            data["primary_category_path"],
                            data["product_name_cn"] or data["product_name_en"],
                            data["product_name_en"],
                            data["product_name_cn"],
                            data["product_group"],
                            data["exchange_rate"],
                            data["sale_price_usd"],
                            data["volume"],
                            data["weight_kg"],
                            data["product_cost_rmb"],
                            data["product_cost_usd"],
                            data["first_leg_usd"],
                            data["platform_commission_rate"],
                            data["monthly_storage_usd"],
                            data["transaction_fee_usd"],
                            data["base_cost_usd"],
                            data["wfs_fee_usd"],
                            data["seller_tail_shipping_usd"],
                            data["wfs_total_cost_usd"],
                            data["seller_total_cost_usd"],
                            data["tax_usd"],
                            data["total_cost_usd"],
                            data["gross_profit_usd"],
                            data["offer_start_date"],
                            int(data["reviews_count"]),
                            data["average_rating"],
                            data["primary_image_url"],
                            data["item_page_url"],
                            data["platform_gross_margin"],
                            data["gross_profit_rmb"],
                            data["ad_rate"],
                            data["return_rate"],
                            data["net_margin"],
                            data["net_profit_rmb"],
                            1,
                            now_str,
                            now_str,
                        ),
                    )
                    inserted_count += 1

            conn.commit()

            result = {
                "success": True,
                "inserted_count": inserted_count,
                "updated_count": updated_count,
                "price_changed_count": len(price_changed_items),
                "price_changed_items": price_changed_items,
                "message": f"SKU master import completed: inserted {inserted_count}, updated {updated_count}",
            }
            if price_changed_items:
                preview_items = price_changed_items[:10]
                preview_text = "；".join(
                    f"{item['sku']} {item['old_price']:.2f} -> {item['new_price']:.2f}"
                    for item in preview_items
                )
                suffix = f"；售价变动 {len(price_changed_items)} 个：{preview_text}"
                if len(price_changed_items) > len(preview_items):
                    suffix += "；其余SKU请在导入后检查"
                result["message"] += suffix
            self.logger.info(result["message"])
            return result

        except Exception:
            conn.rollback()
            self.logger.exception("SKU master import failed")
            raise
        finally:
            conn.close()

    def get_sku_list(
        self,
        keyword: str = "",
        active_only: bool = False,
        limit: int | None = None,
        category: str = CATEGORY_ALL,
    ) -> list[dict]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            recent_start_date = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
            historical_start_date = (datetime.now() - timedelta(days=self.HISTORY_ORDER_DAYS)).strftime("%Y-%m-%d")
            category = self._normalize_sku_category(category)
            sql = """
                SELECT
                    sm.sku,
                    COALESCE(sm.store, '') AS store,
                    COALESCE(sm.parent_sku, '') AS parent_sku,
                    COALESCE(sm.warehouse_code, '') AS warehouse_code,
                    sm.product_id,
                    COALESCE(sm.variant_group_id, '') AS variant_group_id,
                    COALESCE(sm.primary_category_path, '') AS primary_category_path,
                    COALESCE(sm.product_name_cn, '') AS product_name_cn,
                    COALESCE(sm.product_group, '') AS product_group,
                    COALESCE(sm.product_name_en, '') AS product_name_en,
                    COALESCE(sm.product_name_cn, sm.product_name_en, sm.product_name, '') AS product_name,
                    ROUND(COALESCE(sm.listing_quality_score, 0), 2) AS listing_quality_score,
                    COALESCE(sm.listing_issue_count, 0) AS listing_issue_count,
                    COALESCE(sm.listing_quality_updated_at, '') AS listing_quality_updated_at,
                    ROUND(COALESCE(sm.sale_price_usd, 0), 2) AS sale_price_usd,
                    ROUND(COALESCE(sm.product_cost_usd, 0), 2) AS product_cost_usd,
                    ROUND(COALESCE(sm.base_cost_usd, 0), 2) AS base_cost_usd,
                    ROUND(COALESCE(sm.seller_tail_shipping_usd, 0), 2) AS seller_tail_shipping_usd,
                    ROUND(COALESCE(sm.wfs_total_cost_usd, COALESCE(sm.total_cost_usd, 0)), 2) AS wfs_total_cost_usd,
                    ROUND(COALESCE(sm.seller_total_cost_usd, 0), 2) AS seller_total_cost_usd,
                    ROUND(COALESCE(sm.total_cost_usd, 0), 2) AS total_cost_usd,
                    ROUND(COALESCE(sm.gross_profit_usd, 0), 2) AS gross_profit_usd,
                    COALESCE(sm.offer_start_date, '') AS offer_start_date,
                    COALESCE(sm.reviews_count, 0) AS reviews_count,
                    ROUND(COALESCE(sm.average_rating, 0), 2) AS average_rating,
                    COALESCE(sm.primary_image_url, '') AS primary_image_url,
                    COALESCE(sm.item_page_url, '') AS item_page_url,
                    ROUND(COALESCE(sm.platform_gross_margin, 0), 4) AS platform_gross_margin,
                    ROUND(COALESCE(sm.net_profit_rmb, 0) / COALESCE(NULLIF(sm.exchange_rate, 0), 6.6), 2) AS net_profit_rmb,
                    COALESCE(sm.is_active, 1) AS is_active,
                    sm.updated_at,
                    COALESCE((
                        SELECT ROUND(SUM(COALESCE(iw.total_available_qty, 0)), 2)
                        FROM inventory_wfs iw
                        WHERE iw.sku = sm.sku
                          AND (
                              COALESCE(sm.store, '') = ''
                              OR iw.store_name = sm.store
                              OR iw.store_code = sm.store
                          )
                    ), 0) AS total_available_qty,
                    COALESCE((
                        SELECT ROUND(SUM(COALESCE(iw.wfs_inbound_units, iw.inbound_units, 0)), 2)
                        FROM inventory_wfs iw
                        WHERE iw.sku = sm.sku
                          AND (
                              COALESCE(sm.store, '') = ''
                              OR iw.store_name = sm.store
                              OR iw.store_code = sm.store
                          )
                    ), 0) AS total_inbound_units,
                    COALESCE((
                        SELECT COUNT(DISTINCT oi.platform_order_id)
                        FROM order_items oi
                        INNER JOIN orders o
                            ON oi.store_code = o.store_code
                           AND oi.platform_order_id = o.platform_order_id
                        WHERE oi.sku = sm.sku
                          AND DATE(COALESCE(o.payment_time, '')) >= ?
                    ), 0) AS recent_order_count_30d,
                    COALESCE((
                        SELECT COUNT(DISTINCT oi.platform_order_id)
                        FROM order_items oi
                        INNER JOIN orders o
                            ON oi.store_code = o.store_code
                           AND oi.platform_order_id = o.platform_order_id
                        WHERE oi.sku = sm.sku
                          AND DATE(COALESCE(o.payment_time, '')) >= ?
                    ), 0) AS recent_order_count_90d,
                    COALESCE((
                        SELECT o.platform_order_id
                        FROM order_items oi
                        INNER JOIN orders o
                            ON oi.store_code = o.store_code
                           AND oi.platform_order_id = o.platform_order_id
                        WHERE oi.sku = sm.sku
                        ORDER BY COALESCE(o.payment_time, '') DESC,
                                 o.platform_order_id DESC
                        LIMIT 1
                    ), '') AS latest_order_id,
                    COALESCE((
                        SELECT o.payment_time
                        FROM order_items oi
                        INNER JOIN orders o
                            ON oi.store_code = o.store_code
                           AND oi.platform_order_id = o.platform_order_id
                        WHERE oi.sku = sm.sku
                        ORDER BY COALESCE(o.payment_time, '') DESC,
                                 o.platform_order_id DESC
                        LIMIT 1
                    ), '') AS latest_order_time,
                    COALESCE((
                        SELECT o.order_type
                        FROM order_items oi
                        INNER JOIN orders o
                            ON oi.store_code = o.store_code
                           AND oi.platform_order_id = o.platform_order_id
                        WHERE oi.sku = sm.sku
                          AND COALESCE(o.order_type, '') <> ''
                        ORDER BY COALESCE(o.payment_time, '') DESC,
                                 o.platform_order_id DESC
                        LIMIT 1
                    ), '') AS latest_order_type
                FROM sku_master sm
                WHERE 1 = 1
            """
            params = [recent_start_date, historical_start_date]

            terms = [term.strip() for term in re.split(r"[\s,;，；]+", str(keyword or "")) if term.strip()]
            if terms:
                sql += " AND ("
                search_clauses = []
                for term in terms:
                    kw = f"%{term}%"
                    search_clauses.append(
                        """
                        (
                            sku LIKE ?
                            OR COALESCE(store, '') LIKE ?
                            OR COALESCE(primary_category_path, '') LIKE ?
                            OR COALESCE(parent_sku, '') LIKE ?
                            OR COALESCE(warehouse_code, '') LIKE ?
                            OR product_id LIKE ?
                            OR product_name LIKE ?
                            OR product_name_cn LIKE ?
                            OR COALESCE(product_group, '') LIKE ?
                            OR product_name_en LIKE ?
                        )
                        """
                    )
                    params.extend([kw, kw, kw, kw, kw, kw, kw, kw, kw, kw])
                sql += " OR ".join(search_clauses)
                sql += ")"

            sql += """
                ORDER BY
                    COALESCE(updated_at, '') DESC,
                    sku ASC
            """
            cursor.execute(sql, tuple(params))
            rows = [dict(row) for row in cursor.fetchall()]
            rows = [self._hydrate_sku_row(row) for row in rows]
            if category != self.CATEGORY_ALL:
                rows = [row for row in rows if row.get("sku_category") == category]
            if active_only:
                if category == self.CATEGORY_HISTORY:
                    pass
                else:
                    rows = [row for row in rows if int(row.get("is_active", 1) or 1) == 1]
            if limit is not None:
                rows = rows[:limit]
            return rows
        finally:
            conn.close()

    def import_report_groups(self, file_path: str) -> dict:
        df = self._load_report_group_import_table(file_path)

        if "Report Group" not in df.columns:
            raise ValueError("Report group import file is missing required field: Report Group")
        if "SKU" not in df.columns and "Product ID" not in df.columns:
            raise ValueError("Report group import file requires at least one of: SKU / Product ID")

        create_db_backup("import_report_groups")
        conn = get_connection()
        matched_count = 0
        updated_count = 0
        skipped_count = 0
        unmatched_rows = []

        try:
            cursor = conn.cursor()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            for row_no, row in df.iterrows():
                report_group = self._safe_str(row.get("Report Group"))
                raw_sku = self._safe_str(row.get("SKU"))
                raw_product_id = self._normalize_product_id(row.get("Product ID"))
                sku = self._normalize_sku(raw_sku)

                if not report_group:
                    skipped_count += 1
                    continue

                target_sku = ""
                if sku:
                    cursor.execute("SELECT sku, COALESCE(product_group, '') AS product_group FROM sku_master WHERE sku = ?", (sku,))
                    existing = cursor.fetchone()
                    if existing:
                        target_sku = existing["sku"]

                if not target_sku and raw_product_id:
                    cursor.execute(
                        """
                        SELECT sku, COALESCE(product_group, '') AS product_group
                        FROM sku_master
                        WHERE COALESCE(product_id, '') = ?
                        ORDER BY COALESCE(updated_at, '') DESC, sku ASC
                        LIMIT 1
                        """,
                        (raw_product_id,),
                    )
                    existing = cursor.fetchone()
                    if existing:
                        target_sku = existing["sku"]

                if not target_sku:
                    skipped_count += 1
                    unmatched_rows.append(
                        {
                            "row_no": row_no + 2,
                            "sku": raw_sku,
                            "product_id": raw_product_id,
                            "report_group": report_group,
                        }
                    )
                    continue

                matched_count += 1
                cursor.execute(
                    """
                    UPDATE sku_master
                    SET product_group = ?,
                        updated_at = ?
                    WHERE sku = ?
                    """,
                    (report_group, now_str, target_sku),
                )
                if int(cursor.rowcount or 0) > 0:
                    updated_count += 1

            conn.commit()
            message = (
                f"Report group import completed: matched {matched_count}, updated {updated_count}, "
                f"skipped {skipped_count}"
            )
            if unmatched_rows:
                preview = unmatched_rows[:10]
                preview_text = "；".join(
                    f"第{item['row_no']}行 SKU={item['sku'] or '-'} 产品ID={item['product_id'] or '-'}"
                    for item in preview
                )
                message += f"。未匹配示例：{preview_text}"
                if len(unmatched_rows) > len(preview):
                    message += f" 等 {len(unmatched_rows)} 行"

            return {
                "success": True,
                "matched_count": matched_count,
                "updated_count": updated_count,
                "skipped_count": skipped_count,
                "unmatched_rows": unmatched_rows,
                "message": message,
            }
        except Exception:
            conn.rollback()
            self.logger.exception("Failed to import report groups")
            raise
        finally:
            conn.close()

    @serialized_write(lambda self, skus, report_group: "bulk_update_report_group")
    def bulk_update_report_group(self, skus: list[str], report_group: str) -> dict:
        normalized_skus = []
        for sku in skus:
            normalized = self._normalize_sku(sku)
            if normalized and normalized not in normalized_skus:
                normalized_skus.append(normalized)
        if not normalized_skus:
            raise ValueError("Select at least one SKU before running a bulk update.")

        report_group = self._safe_str(report_group)
        if not report_group:
            raise ValueError("Select a report group.")

        create_db_backup("bulk_update_report_group")
        conn = get_connection()
        try:
            cursor = conn.cursor()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            placeholders = ",".join("?" for _ in normalized_skus)
            cursor.execute(
                f"""
                UPDATE sku_master
                SET product_group = ?,
                    updated_at = ?
                WHERE sku IN ({placeholders})
                """,
                (report_group, now_str, *normalized_skus),
            )
            updated_count = int(cursor.rowcount or 0)
            conn.commit()
            return {
                "success": True,
                "updated_count": updated_count,
                "message": f"Report group updated in bulk: {report_group}, SKU count {updated_count}",
            }
        except Exception:
            conn.rollback()
            self.logger.exception("Bulk report group update failed")
            raise
        finally:
            conn.close()

    def get_sku_detail(self, sku: str) -> dict | None:
        sku = self._normalize_sku(sku)
        if not sku:
            return None

        conn = get_connection()
        try:
            cursor = conn.cursor()
            recent_start_date = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
            historical_start_date = (datetime.now() - timedelta(days=self.HISTORY_ORDER_DAYS)).strftime("%Y-%m-%d")
            cursor.execute(
                """
                SELECT
                    sm.*,
                    COALESCE((
                        SELECT ROUND(SUM(COALESCE(iw.total_available_qty, 0)), 2)
                        FROM inventory_wfs iw
                        WHERE iw.sku = sm.sku
                          AND (
                              COALESCE(sm.store, '') = ''
                              OR iw.store_name = sm.store
                              OR iw.store_code = sm.store
                          )
                    ), 0) AS total_available_qty,
                    COALESCE((
                        SELECT ROUND(SUM(COALESCE(iw.wfs_inbound_units, iw.inbound_units, 0)), 2)
                        FROM inventory_wfs iw
                        WHERE iw.sku = sm.sku
                          AND (
                              COALESCE(sm.store, '') = ''
                              OR iw.store_name = sm.store
                              OR iw.store_code = sm.store
                          )
                    ), 0) AS total_inbound_units,
                    COALESCE((
                        SELECT COUNT(DISTINCT oi.platform_order_id)
                        FROM order_items oi
                        INNER JOIN orders o
                            ON oi.store_code = o.store_code
                           AND oi.platform_order_id = o.platform_order_id
                        WHERE oi.sku = sm.sku
                          AND DATE(COALESCE(o.payment_time, '')) >= ?
                    ), 0) AS recent_order_count_30d,
                    COALESCE((
                        SELECT COUNT(DISTINCT oi.platform_order_id)
                        FROM order_items oi
                        INNER JOIN orders o
                            ON oi.store_code = o.store_code
                           AND oi.platform_order_id = o.platform_order_id
                        WHERE oi.sku = sm.sku
                          AND DATE(COALESCE(o.payment_time, '')) >= ?
                    ), 0) AS recent_order_count_90d,
                    COALESCE((
                        SELECT o.platform_order_id
                        FROM order_items oi
                        INNER JOIN orders o
                            ON oi.store_code = o.store_code
                           AND oi.platform_order_id = o.platform_order_id
                        WHERE oi.sku = sm.sku
                        ORDER BY COALESCE(o.payment_time, '') DESC,
                                 o.platform_order_id DESC
                        LIMIT 1
                    ), '') AS latest_order_id,
                    COALESCE((
                        SELECT o.payment_time
                        FROM order_items oi
                        INNER JOIN orders o
                            ON oi.store_code = o.store_code
                           AND oi.platform_order_id = o.platform_order_id
                        WHERE oi.sku = sm.sku
                        ORDER BY COALESCE(o.payment_time, '') DESC,
                                 o.platform_order_id DESC
                        LIMIT 1
                    ), '') AS latest_order_time,
                    COALESCE((
                        SELECT o.order_type
                        FROM order_items oi
                        INNER JOIN orders o
                            ON oi.store_code = o.store_code
                           AND oi.platform_order_id = o.platform_order_id
                        WHERE oi.sku = sm.sku
                          AND COALESCE(o.order_type, '') <> ''
                        ORDER BY COALESCE(o.payment_time, '') DESC,
                                 o.platform_order_id DESC
                        LIMIT 1
                    ), '') AS latest_order_type
                FROM sku_master sm
                WHERE sm.sku = ?
                """,
                (recent_start_date, historical_start_date, sku),
            )
            row = cursor.fetchone()
            if not row:
                return None
            data = dict(row)
            data["store"] = self._safe_str(data.get("store"))
            data["parent_sku"] = self._safe_str(data.get("parent_sku"))
            data["warehouse_code"] = self._safe_str(data.get("warehouse_code"))
            data["product_id"] = self._normalize_product_id(data.get("product_id"))
            data["product_name_en"] = self._safe_str(data.get("product_name_en"))
            data["product_name_cn"] = self._safe_str(data.get("product_name_cn"))
            data["product_group"] = self._safe_str(data.get("product_group"))
            data["listing_quality_updated_at"] = self._safe_str(data.get("listing_quality_updated_at"))
            data["product_name"] = data["product_name_cn"] or data["product_name_en"] or self._safe_str(data.get("product_name"))
            exchange_rate = self._safe_float(data.get("exchange_rate")) or self.DEFAULT_EXCHANGE_RATE
            data["net_profit_rmb"] = round(self._safe_float(data.get("net_profit_rmb")) / exchange_rate, 2)
            return self._hydrate_sku_row(data)
        finally:
            conn.close()

    @serialized_write(lambda self, data: f"save_sku:{normalize_sku_token((data or {}).get('sku', ''))}")
    def save_sku(self, data: dict) -> dict:
        sku = self._normalize_sku(data.get("sku"))
        if not sku:
            raise ValueError("SKU cannot be empty.")
        if not self._is_valid_sku(sku):
            raise ValueError("SKU may only contain letters, numbers, - and *.")

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        raw_payload = {
            "sku": sku,
            "store": self._safe_str(data.get("store")),
            "parent_sku": self._normalize_sku(data.get("parent_sku")),
            "warehouse_code": self._safe_str(data.get("warehouse_code")),
            "product_id": self._normalize_product_id(data.get("product_id")),
            "variant_group_id": self._safe_str(data.get("variant_group_id")),
            "primary_category_path": self._safe_str(data.get("primary_category_path")),
            "product_name_en": self._safe_str(data.get("product_name_en")),
            "product_name_cn": self._safe_str(data.get("product_name_cn")),
            "product_group": self._safe_str(data.get("product_group")),
            "exchange_rate": self._safe_float(data.get("exchange_rate")),
            "sale_price_usd": self._safe_float(data.get("sale_price_usd")),
            "volume": self._safe_str(data.get("volume")),
            "weight_kg": self._safe_float(data.get("weight_kg")),
            "product_cost_rmb": self._safe_float(data.get("product_cost_rmb")),
            "product_cost_usd": self._safe_float(data.get("product_cost_usd")),
            "first_leg_usd": self._safe_float(data.get("first_leg_usd")),
            "platform_commission_rate": self._safe_float(data.get("platform_commission_rate")),
            "monthly_storage_usd": self._safe_float(data.get("monthly_storage_usd")),
            "transaction_fee_usd": self._safe_float(data.get("transaction_fee_usd")),
            "wfs_fee_usd": self._safe_float(data.get("wfs_fee_usd")),
            "seller_tail_shipping_usd": self._safe_float(data.get("seller_tail_shipping_usd")),
            "tax_usd": self._safe_float(data.get("tax_usd")),
            "total_cost_usd": self._safe_float(data.get("total_cost_usd")),
            "gross_profit_usd": self._safe_float(data.get("gross_profit_usd")),
            "offer_start_date": self._safe_str(data.get("offer_start_date")),
            "reviews_count": int(self._safe_float(data.get("reviews_count"))),
            "average_rating": self._safe_float(data.get("average_rating")),
            "primary_image_url": self._safe_str(data.get("primary_image_url")),
            "item_page_url": self._safe_str(data.get("item_page_url")),
            "platform_gross_margin": self._safe_float(data.get("platform_gross_margin")),
            "gross_profit_rmb": self._safe_float(data.get("gross_profit_rmb")),
            "ad_rate": self._safe_float(data.get("ad_rate")),
            "return_rate": self._safe_float(data.get("return_rate")),
            "net_margin": self._safe_float(data.get("net_margin")),
            "net_profit_rmb": self._safe_float(data.get("net_profit_rmb")),
            "is_active": 1 if str(data.get("is_active", "1")).strip() not in ("0", "False", "false") else 0,
        }
        payload = self._apply_formula_fields(raw_payload)

        create_db_backup(f"save_sku_{sku}")
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM sku_master WHERE sku = ?", (sku,))
            existing_row = cursor.fetchone()

            if existing_row:
                existing = dict(existing_row)
                merged = {
                    "sku": sku,
                    "store": self._merge_text(payload["store"], existing.get("store", "")),
                    "parent_sku": self._merge_text(payload["parent_sku"], existing.get("parent_sku", "")),
                    "warehouse_code": self._merge_text(payload["warehouse_code"], existing.get("warehouse_code", "")),
                    "product_id": self._merge_text(payload["product_id"], existing.get("product_id", "")),
                    "variant_group_id": self._merge_text(payload["variant_group_id"], existing.get("variant_group_id", "")),
                    "primary_category_path": self._merge_text(payload["primary_category_path"], existing.get("primary_category_path", "")),
                    "product_name_en": self._merge_text(payload["product_name_en"], existing.get("product_name_en", "")),
                    "product_name_cn": self._merge_text(payload["product_name_cn"], existing.get("product_name_cn", "")),
                    "product_group": self._merge_text(payload["product_group"], existing.get("product_group", "")),
                    "exchange_rate": self._merge_numeric(data.get("exchange_rate"), payload["exchange_rate"], existing.get("exchange_rate", 0)),
                    "sale_price_usd": self._merge_numeric(data.get("sale_price_usd"), payload["sale_price_usd"], existing.get("sale_price_usd", 0)),
                    "volume": self._merge_text(payload["volume"], existing.get("volume", "")),
                    "weight_kg": self._merge_numeric(data.get("weight_kg"), payload["weight_kg"], existing.get("weight_kg", 0)),
                    "product_cost_rmb": self._merge_numeric(data.get("product_cost_rmb"), payload["product_cost_rmb"], existing.get("product_cost_rmb", 0)),
                    "product_cost_usd": self._merge_numeric(data.get("product_cost_usd"), payload["product_cost_usd"], existing.get("product_cost_usd", 0)),
                    "first_leg_usd": self._merge_numeric(data.get("first_leg_usd"), payload["first_leg_usd"], existing.get("first_leg_usd", 0)),
                    "platform_commission_rate": self._merge_numeric(data.get("platform_commission_rate"), payload["platform_commission_rate"], existing.get("platform_commission_rate", 0)),
                    "monthly_storage_usd": self._merge_numeric(data.get("monthly_storage_usd"), payload["monthly_storage_usd"], existing.get("monthly_storage_usd", 0)),
                    "transaction_fee_usd": self._merge_numeric(data.get("transaction_fee_usd"), payload["transaction_fee_usd"], existing.get("transaction_fee_usd", 0)),
                    "wfs_fee_usd": self._merge_numeric(data.get("wfs_fee_usd"), payload["wfs_fee_usd"], existing.get("wfs_fee_usd", 0)),
                    "seller_tail_shipping_usd": self._merge_numeric(data.get("seller_tail_shipping_usd"), payload["seller_tail_shipping_usd"], existing.get("seller_tail_shipping_usd", 0)),
                    "tax_usd": self._merge_numeric(data.get("tax_usd"), payload["tax_usd"], existing.get("tax_usd", 0)),
                    "total_cost_usd": self._merge_numeric(data.get("total_cost_usd"), payload["total_cost_usd"], existing.get("total_cost_usd", 0)),
                    "gross_profit_usd": self._merge_numeric(data.get("gross_profit_usd"), payload["gross_profit_usd"], existing.get("gross_profit_usd", 0)),
                    "offer_start_date": self._merge_text(payload["offer_start_date"], existing.get("offer_start_date", "")),
                    "reviews_count": self._merge_numeric(data.get("reviews_count"), payload["reviews_count"], existing.get("reviews_count", 0)),
                    "average_rating": self._merge_numeric(data.get("average_rating"), payload["average_rating"], existing.get("average_rating", 0)),
                    "primary_image_url": self._merge_text(payload["primary_image_url"], existing.get("primary_image_url", "")),
                    "item_page_url": self._merge_text(payload["item_page_url"], existing.get("item_page_url", "")),
                    "platform_gross_margin": self._merge_numeric(data.get("platform_gross_margin"), payload["platform_gross_margin"], existing.get("platform_gross_margin", 0)),
                    "gross_profit_rmb": self._merge_numeric(data.get("gross_profit_rmb"), payload["gross_profit_rmb"], existing.get("gross_profit_rmb", 0)),
                    "ad_rate": self._merge_numeric(data.get("ad_rate"), payload["ad_rate"], existing.get("ad_rate", 0)),
                    "return_rate": self._merge_numeric(data.get("return_rate"), payload["return_rate"], existing.get("return_rate", 0)),
                    "net_margin": self._merge_numeric(data.get("net_margin"), payload["net_margin"], existing.get("net_margin", 0)),
                    "net_profit_rmb": self._merge_numeric(data.get("net_profit_rmb"), payload["net_profit_rmb"], existing.get("net_profit_rmb", 0)),
                    "is_active": payload["is_active"] if self._has_input_value(data.get("is_active")) else int(existing.get("is_active", 1) or 1),
                }
                merged = self._apply_formula_fields(merged)
                cursor.execute(
                    """
                    UPDATE sku_master
                    SET store = ?,
                        parent_sku = ?,
                        warehouse_code = ?,
                        product_id = ?,
                        variant_group_id = ?,
                        primary_category_path = ?,
                        product_name = ?,
                        product_name_en = ?,
                        product_name_cn = ?,
                        product_group = ?,
                        exchange_rate = ?,
                        sale_price_usd = ?,
                        volume = ?,
                        weight_kg = ?,
                        product_cost_rmb = ?,
                        product_cost_usd = ?,
                        first_leg_usd = ?,
                        platform_commission_rate = ?,
                        monthly_storage_usd = ?,
                        transaction_fee_usd = ?,
                        base_cost_usd = ?,
                        wfs_fee_usd = ?,
                        seller_tail_shipping_usd = ?,
                        wfs_total_cost_usd = ?,
                        seller_total_cost_usd = ?,
                        tax_usd = ?,
                        total_cost_usd = ?,
                        gross_profit_usd = ?,
                        offer_start_date = ?,
                        reviews_count = ?,
                        average_rating = ?,
                        primary_image_url = ?,
                        item_page_url = ?,
                        platform_gross_margin = ?,
                        gross_profit_rmb = ?,
                        ad_rate = ?,
                        return_rate = ?,
                        net_margin = ?,
                        net_profit_rmb = ?,
                        is_active = ?,
                        updated_at = ?
                    WHERE sku = ?
                    """,
                    (
                        merged["store"],
                        merged["parent_sku"],
                        merged["warehouse_code"],
                        merged["product_id"],
                        merged["variant_group_id"],
                        merged["primary_category_path"],
                        merged["product_name_cn"] or merged["product_name_en"],
                        merged["product_name_en"],
                        merged["product_name_cn"],
                        merged["product_group"],
                        merged["exchange_rate"],
                        merged["sale_price_usd"],
                        merged["volume"],
                        merged["weight_kg"],
                        merged["product_cost_rmb"],
                        merged["product_cost_usd"],
                        merged["first_leg_usd"],
                        merged["platform_commission_rate"],
                        merged["monthly_storage_usd"],
                        merged["transaction_fee_usd"],
                        merged["base_cost_usd"],
                        merged["wfs_fee_usd"],
                        merged["seller_tail_shipping_usd"],
                        merged["wfs_total_cost_usd"],
                        merged["seller_total_cost_usd"],
                        merged["tax_usd"],
                        merged["total_cost_usd"],
                        merged["gross_profit_usd"],
                        merged["offer_start_date"],
                        int(merged["reviews_count"]),
                        merged["average_rating"],
                        merged["primary_image_url"],
                        merged["item_page_url"],
                        merged["platform_gross_margin"],
                        merged["gross_profit_rmb"],
                        merged["ad_rate"],
                        merged["return_rate"],
                        merged["net_margin"],
                        merged["net_profit_rmb"],
                        merged["is_active"],
                        now_str,
                        sku,
                    ),
                )
                action = "保存"
            else:
                cursor.execute(
                    """
                    INSERT INTO sku_master (
                        sku,
                        store,
                        parent_sku,
                        warehouse_code,
                        product_id,
                        variant_group_id,
                        primary_category_path,
                        product_name,
                        product_name_en,
                        product_name_cn,
                        product_group,
                        exchange_rate,
                        sale_price_usd,
                        volume,
                        weight_kg,
                        product_cost_rmb,
                        product_cost_usd,
                        first_leg_usd,
                        platform_commission_rate,
                        monthly_storage_usd,
                        transaction_fee_usd,
                        base_cost_usd,
                        wfs_fee_usd,
                        seller_tail_shipping_usd,
                        wfs_total_cost_usd,
                        seller_total_cost_usd,
                        tax_usd,
                        total_cost_usd,
                        gross_profit_usd,
                        offer_start_date,
                        reviews_count,
                        average_rating,
                        primary_image_url,
                        item_page_url,
                        platform_gross_margin,
                        gross_profit_rmb,
                        ad_rate,
                        return_rate,
                        net_margin,
                        net_profit_rmb,
                        is_active,
                        created_at,
                        updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        payload["sku"],
                        payload["store"],
                        payload["parent_sku"],
                        payload["warehouse_code"],
                        payload["product_id"],
                        payload["variant_group_id"],
                        payload["primary_category_path"],
                        payload["product_name_cn"] or payload["product_name_en"],
                        payload["product_name_en"],
                        payload["product_name_cn"],
                        payload["product_group"],
                        payload["exchange_rate"],
                        payload["sale_price_usd"],
                        payload["volume"],
                        payload["weight_kg"],
                        payload["product_cost_rmb"],
                        payload["product_cost_usd"],
                        payload["first_leg_usd"],
                        payload["platform_commission_rate"],
                        payload["monthly_storage_usd"],
                        payload["transaction_fee_usd"],
                        payload["base_cost_usd"],
                        payload["wfs_fee_usd"],
                        payload["seller_tail_shipping_usd"],
                        payload["wfs_total_cost_usd"],
                        payload["seller_total_cost_usd"],
                        payload["tax_usd"],
                        payload["total_cost_usd"],
                        payload["gross_profit_usd"],
                        payload["offer_start_date"],
                        int(payload["reviews_count"]),
                        payload["average_rating"],
                        payload["primary_image_url"],
                        payload["item_page_url"],
                        payload["platform_gross_margin"],
                        payload["gross_profit_rmb"],
                        payload["ad_rate"],
                        payload["return_rate"],
                        payload["net_margin"],
                        payload["net_profit_rmb"],
                        payload["is_active"],
                        now_str,
                        now_str,
                    ),
                )
                action = "新建"

            conn.commit()
            message = f"SKU {sku} saved" if existing_row else f"SKU {sku} created"
            return {"success": True, "message": message}
        except Exception:
            conn.rollback()
            self.logger.exception("Failed to save SKU")
            raise
        finally:
            conn.close()

    @serialized_write(lambda self, sku: f"delete_sku:{sku}")
    def delete_sku(self, sku: str) -> dict:
        sku = self._normalize_sku(sku)
        if not sku:
            raise ValueError("SKU cannot be empty.")

        create_db_backup(f"delete_sku_{sku}")
        conn = get_connection()
        snapshot_id = None
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM sku_master WHERE sku = ?", (sku,))
            existing_row = cursor.fetchone()
            if not existing_row:
                raise ValueError(f"SKU not found: {sku}")

            snapshot_id = self.audit_service.create_snapshot(
                module_name="sku_management",
                operation_type="delete_sku",
                target_id=sku,
                payload={"sku_before": dict(existing_row)},
            )
            cursor.execute("DELETE FROM sku_master WHERE sku = ?", (sku,))
            conn.commit()
            message = f"SKU {sku} deleted"
            self.audit_service.create_log(
                module_name="sku_management",
                operation_type="delete_sku",
                target_id=sku,
                status="success",
                summary=message,
                rollback_snapshot_id=snapshot_id,
            )
            return {"success": True, "message": message, "rollback_snapshot_id": snapshot_id}
        except Exception as exc:
            conn.rollback()
            self.logger.exception("Failed to delete SKU")
            self.audit_service.create_log(
                module_name="sku_management",
                operation_type="delete_sku",
                target_id=sku,
                status="failed",
                summary="Failed to delete SKU",
                detail={"error": str(exc)},
                rollback_snapshot_id=snapshot_id,
            )
            raise
        finally:
            conn.close()

    @serialized_write(lambda self: "apply_auto_disable_skus")
    def apply_auto_disable_skus(self) -> dict:
        create_db_backup("apply_auto_disable_skus")
        conn = get_connection()
        snapshot_id = None
        try:
            cursor = conn.cursor()
            cutoff_date = (datetime.now() - timedelta(days=self.HISTORY_ORDER_DAYS)).strftime("%Y-%m-%d")
            cursor.execute(
                """
                SELECT sm.sku
                FROM sku_master sm
                WHERE COALESCE((
                    SELECT SUM(COALESCE(iw.total_available_qty, 0))
                    FROM inventory_wfs iw
                    WHERE iw.sku = sm.sku
                ), 0) <= 0
                  AND COALESCE((
                    SELECT SUM(COALESCE(iw.wfs_inbound_units, iw.inbound_units, 0))
                    FROM inventory_wfs iw
                    WHERE iw.sku = sm.sku
                ), 0) <= 0
                  AND COALESCE((
                    SELECT COUNT(DISTINCT oi.platform_order_id)
                    FROM order_items oi
                    INNER JOIN orders o
                        ON oi.store_code = o.store_code
                       AND oi.platform_order_id = o.platform_order_id
                    WHERE oi.sku = sm.sku
                      AND DATE(COALESCE(o.payment_time, '')) >= ?
                ), 0) <= 0
                """,
                (cutoff_date,),
            )
            target_skus = [self._safe_str(row["sku"]) for row in cursor.fetchall()]
            if not target_skus:
                return {
                    "success": True,
                    "matched_count": 0,
                    "updated_count": 0,
                    "message": "No SKUs matched the auto-disable criteria.",
                }

            placeholders = ",".join("?" for _ in target_skus)
            cursor.execute(
                f"""
                SELECT *
                FROM sku_master
                WHERE sku IN ({placeholders})
                ORDER BY sku ASC
                """,
                tuple(target_skus),
            )
            snapshot_id = self.audit_service.create_snapshot(
                module_name="sku_management",
                operation_type="apply_auto_disable_skus",
                target_id="bulk_auto_disable",
                payload={
                    "target_skus": target_skus,
                    "sku_rows_before": [dict(row) for row in cursor.fetchall()],
                },
            )

            cursor.execute(
                f"""
                SELECT COUNT(1)
                FROM sku_master
                WHERE sku IN ({placeholders})
                  AND COALESCE(is_active, 1) <> 0
                """,
                tuple(target_skus),
            )
            updated_count = int(cursor.fetchone()[0] or 0)
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute(
                f"""
                UPDATE sku_master
                SET is_active = 0,
                    updated_at = ?
                WHERE sku IN ({placeholders})
                """,
                (now_str, *target_skus),
            )
            conn.commit()

            message = (
                f"SKU auto-disable completed: matched {len(target_skus)}, "
                f"newly disabled {updated_count}"
            )
            self.audit_service.create_log(
                module_name="sku_management",
                operation_type="apply_auto_disable_skus",
                target_id="bulk_auto_disable",
                status="success",
                summary=message,
                detail={
                    "matched_count": len(target_skus),
                    "updated_count": updated_count,
                },
                rollback_snapshot_id=snapshot_id,
            )
            return {
                "success": True,
                "matched_count": len(target_skus),
                "updated_count": updated_count,
                "rollback_snapshot_id": snapshot_id,
                "message": message,
            }
        except Exception as exc:
            conn.rollback()
            self.logger.exception("SKU auto-disable failed")
            self.audit_service.create_log(
                module_name="sku_management",
                operation_type="apply_auto_disable_skus",
                target_id="bulk_auto_disable",
                status="failed",
                summary="SKU auto-disable failed",
                detail={"error": str(exc)},
                rollback_snapshot_id=snapshot_id,
            )
            raise
        finally:
            conn.close()

    def get_sku_usage_summary(self, sku: str) -> dict:
        sku = self._normalize_sku(sku)
        if not sku:
            return {
                "sku": "",
                "order_item_count": 0,
                "order_count": 0,
                "inventory_count": 0,
                "inventory_store_count": 0,
            }

        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT
                    COUNT(1) AS order_item_count,
                    COUNT(DISTINCT platform_order_id) AS order_count
                FROM order_items
                WHERE sku = ?
                """,
                (sku,),
            )
            order_row = cursor.fetchone()

            cursor.execute(
                """
                SELECT
                    COUNT(1) AS inventory_count,
                    COUNT(DISTINCT store_code) AS inventory_store_count
                FROM inventory_wfs
                WHERE sku = ?
                """,
                (sku,),
            )
            inventory_row = cursor.fetchone()

            return {
                "sku": sku,
                "order_item_count": int((order_row[0] if order_row else 0) or 0),
                "order_count": int((order_row[1] if order_row else 0) or 0),
                "inventory_count": int((inventory_row[0] if inventory_row else 0) or 0),
                "inventory_store_count": int((inventory_row[1] if inventory_row else 0) or 0),
            }
        finally:
            conn.close()

