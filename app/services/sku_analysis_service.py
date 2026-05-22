from __future__ import annotations

from datetime import datetime, timedelta

from app.models.db import get_connection
from app.services.ad_service import AdService
from app.services.fulfillment_cost_helper import FulfillmentCostHelper
from app.utils.time_utils import EST_datetime_text, now_EST, stored_EST_date


class SkuAnalysisService:
    ALL_SKU = "All SKU"
    RISK_SAFE = "Safe"
    RISK_LOW = "Low Warning"
    RISK_MEDIUM = "Medium Warning"
    RISK_HIGH = "High Risk"
    RISK_NO_MOVEMENT = "No Movement"
    RISK_UNKNOWN = "Unknown"

    TARGET_DAYS = 45

    def __init__(self) -> None:
        self._known_sku_cache: set[str] | None = None

    @staticmethod
    def _safe_float(value) -> float:
        try:
            if value in ("", None):
                return 0.0
            return float(str(value).replace(",", "").replace("$", "").replace("%", ""))
        except Exception:
            return 0.0

    @staticmethod
    def _safe_int(value) -> int:
        try:
            return int(float(value or 0))
        except Exception:
            return 0

    @staticmethod
    def _safe_str(value) -> str:
        if value is None:
            return ""
        text = str(value).strip()
        return "" if text.lower() in {"none", "nan", "nat"} else text

    @staticmethod
    def _date_text(value: datetime) -> str:
        return value.strftime("%Y-%m-%d")

    @staticmethod
    def _date_from_text(value: str) -> datetime | None:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            return datetime.strptime(text[:10], "%Y-%m-%d")
        except Exception:
            return None

    @staticmethod
    def _cancelled_sql(alias: str = "o") -> str:
        return f"LOWER(COALESCE({alias}.order_status, '')) IN ('cancelled', 'canceled')"

    def _date_range(self, days: int) -> tuple[str, str]:
        safe_days = max(1, self._safe_int(days) or 14)
        end_day = now_EST()
        start_day = end_day - timedelta(days=safe_days - 1)
        return self._date_text(start_day), self._date_text(end_day)

    def _window_start_date(self, end_date_text: str, days: int) -> str:
        end_day = self._date_from_text(end_date_text) or now_EST()
        start_day = end_day - timedelta(days=max(1, self._safe_int(days) or 1) - 1)
        return self._date_text(start_day)

    @staticmethod
    def _previous_month_key(month_key: str) -> str:
        try:
            current = datetime.strptime(f"{month_key}-01", "%Y-%m-%d")
        except Exception:
            return ""
        if current.month == 1:
            previous = current.replace(year=current.year - 1, month=12)
        else:
            previous = current.replace(month=current.month - 1)
        return previous.strftime("%Y-%m")

    def _sales_lookback_days(self, days: int) -> int:
        display_start_text, display_end_text = self._date_range(days)
        display_start = self._date_from_text(display_start_text) or now_EST()
        display_end = self._date_from_text(display_end_text) or now_EST()
        month_start = display_start.replace(day=1)
        return max(14, (display_end - month_start).days + 1)

    @staticmethod
    def _date_in_range(day_text: str, start_date: str, end_date: str) -> bool:
        return bool(day_text) and start_date <= day_text <= end_date

    def _known_skus(self) -> set[str]:
        if self._known_sku_cache is not None:
            return self._known_sku_cache
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT DISTINCT TRIM(COALESCE(sku, '')) AS sku
                FROM (
                    SELECT sku FROM sku_master
                    UNION
                    SELECT sku FROM order_items
                    UNION
                    SELECT sku FROM inventory_wfs
                )
                WHERE TRIM(COALESCE(sku, '')) <> ''
                """
            )
            self._known_sku_cache = {self._safe_str(row["sku"]) for row in cursor.fetchall() if self._safe_str(row["sku"])}
            return self._known_sku_cache
        finally:
            conn.close()

    def _is_exact_sku_scope(self, sku_scope: str) -> bool:
        text = self._safe_str(sku_scope)
        if not text or text == self.ALL_SKU:
            return False
        return text in self._known_skus()

    def _line_product_profit_before_ads(self, row: dict) -> float:
        line_total_cost = FulfillmentCostHelper.line_total_cost(row)
        item_amount = self._safe_float(row.get("item_amount"))
        if line_total_cost > 0:
            return item_amount - line_total_cost
        real_profit = self._safe_float(row.get("real_profit"))
        if real_profit:
            return real_profit + self._safe_float(row.get("ad_cost"))
        return 0.0

    def _recent_sales_window_totals(self, sales_rows: list[dict], end_date_text: str) -> tuple[dict[str, float], dict[str, float], dict[str, float], dict[str, float]]:
        sales_7d_by_sku: dict[str, float] = {}
        sales_14d_by_sku: dict[str, float] = {}
        units_7d_by_sku: dict[str, float] = {}
        units_14d_by_sku: dict[str, float] = {}
        start_7d = self._window_start_date(end_date_text, 7)
        start_14d = self._window_start_date(end_date_text, 14)
        for row in sales_rows:
            sku = self._safe_str(row.get("sku"))
            day = self._safe_str(row.get("date"))
            if not sku or not day:
                continue
            gmv = self._safe_float(row.get("gmv"))
            units = self._safe_float(row.get("units"))
            if self._date_in_range(day, start_7d, end_date_text):
                sales_7d_by_sku[sku] = sales_7d_by_sku.get(sku, 0.0) + gmv
                units_7d_by_sku[sku] = units_7d_by_sku.get(sku, 0.0) + units
            if self._date_in_range(day, start_14d, end_date_text):
                sales_14d_by_sku[sku] = sales_14d_by_sku.get(sku, 0.0) + gmv
                units_14d_by_sku[sku] = units_14d_by_sku.get(sku, 0.0) + units
        return sales_7d_by_sku, sales_14d_by_sku, units_7d_by_sku, units_14d_by_sku

    def _monthly_sales_totals(self, sales_rows: list[dict]) -> tuple[dict[tuple[str, str], float], dict[tuple[str, str], float]]:
        sales_by_month_sku: dict[tuple[str, str], float] = {}
        units_by_month_sku: dict[tuple[str, str], float] = {}
        for row in sales_rows:
            sku = self._safe_str(row.get("sku"))
            day = self._safe_str(row.get("date"))
            if not sku or not day:
                continue
            month_key = day[:7]
            key = (month_key, sku)
            sales_by_month_sku[key] = sales_by_month_sku.get(key, 0.0) + self._safe_float(row.get("gmv"))
            units_by_month_sku[key] = units_by_month_sku.get(key, 0.0) + self._safe_float(row.get("units"))
        return sales_by_month_sku, units_by_month_sku

    def _sku_filter_sql(self, sku_scope: str, params: list) -> str:
        text = self._safe_str(sku_scope)
        if not text or text == self.ALL_SKU:
            return ""
        if self._is_exact_sku_scope(text):
            params.append(text)
            return " AND i.sku = ? "
        like = f"%{text}%"
        params.extend([text, like, like, like])
        return """
            AND (
                i.sku = ?
                OR i.sku LIKE ?
                OR COALESCE(sm.product_id, '') LIKE ?
                OR COALESCE(sm.product_name_cn, sm.product_name_en, sm.product_name, i.product_name, '') LIKE ?
            )
        """

    def _ad_filter_sql(self, sku_scope: str, params: list) -> str:
        text = self._safe_str(sku_scope)
        if not text or text == self.ALL_SKU:
            return ""
        if self._is_exact_sku_scope(text):
            params.append(text)
            return " AND ad.sku = ? "
        like = f"%{text}%"
        params.extend([text, like, like, like])
        return """
            AND (
                ad.sku = ?
                OR ad.sku LIKE ?
                OR COALESCE(ad.item_id, '') LIKE ?
                OR COALESCE(sm.product_name_cn, sm.product_name_en, sm.product_name, '') LIKE ?
            )
        """

    def _inventory_filter_match(self, row: dict, sku_scope: str) -> bool:
        raw_text = self._safe_str(sku_scope)
        text = raw_text.lower()
        if not text or text == self.ALL_SKU.lower():
            return True
        if self._is_exact_sku_scope(raw_text):
            return self._safe_str(row.get("sku")) == raw_text
        haystack = " ".join(
            self._safe_str(row.get(key)).lower()
            for key in ("sku", "item_id", "product_name")
        )
        return text in haystack

    def _active_sku_set(self, sku_scope: str = ALL_SKU) -> set[str]:
        raw_text = self._safe_str(sku_scope)
        text = raw_text.lower()
        conn = get_connection()
        active: set[str] = set()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT DISTINCT sku,
                       COALESCE(product_id, '') AS item_id,
                       COALESCE(product_name_cn, product_name_en, product_name, '') AS product_name
                FROM sku_master
                WHERE TRIM(COALESCE(sku, '')) <> ''
                  AND COALESCE(is_active, 1) <> 0
                """
            )
            for raw in cursor.fetchall():
                row = dict(raw)
                sku = self._safe_str(row.get("sku"))
                if not sku:
                    continue
                if self._is_exact_sku_scope(raw_text):
                    if sku == raw_text:
                        active.add(sku)
                    continue
                if not text or text == self.ALL_SKU.lower():
                    active.add(sku)
                    continue
                haystack = " ".join(
                    self._safe_str(row.get(key)).lower()
                    for key in ("sku", "item_id", "product_name")
                )
                if text in haystack:
                    active.add(sku)
            if active:
                return active

            cursor.execute(
                """
                SELECT DISTINCT sku, COALESCE(item_id, '') AS item_id, COALESCE(product_name_cn, '') AS product_name
                FROM inventory_wfs
                WHERE TRIM(COALESCE(sku, '')) <> ''
                """
            )
            for raw in cursor.fetchall():
                row = dict(raw)
                sku = self._safe_str(row.get("sku"))
                if not sku:
                    continue
                if self._is_exact_sku_scope(raw_text):
                    if sku == raw_text:
                        active.add(sku)
                    continue
                if not text or text == self.ALL_SKU.lower():
                    active.add(sku)
                    continue
                haystack = " ".join(
                    self._safe_str(row.get(key)).lower()
                    for key in ("sku", "item_id", "product_name")
                )
                if text in haystack:
                    active.add(sku)
            return active
        finally:
            conn.close()

    def get_sku_options(self) -> list[dict]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT sku,
                       COALESCE(product_id, '') AS item_id,
                       COALESCE(product_name_cn, product_name_en, product_name, '') AS product_name
                FROM sku_master
                WHERE TRIM(COALESCE(sku, '')) <> ''
                UNION
                SELECT i.sku,
                       COALESCE(sm.product_id, '') AS item_id,
                       COALESCE(sm.product_name_cn, sm.product_name_en, sm.product_name, i.product_name, '') AS product_name
                FROM order_items i
                LEFT JOIN sku_master sm ON i.sku = sm.sku
                WHERE TRIM(COALESCE(i.sku, '')) <> ''
                ORDER BY sku ASC
                """
            )
            options = [{"label": self.ALL_SKU, "value": self.ALL_SKU}]
            for row in cursor.fetchall():
                sku = self._safe_str(row["sku"])
                if not sku:
                    continue
                name = self._safe_str(row["product_name"])
                item_id = self._safe_str(row["item_id"])
                suffix = " | ".join(part for part in (item_id, name) if part)
                label = f"{sku} - {suffix}" if suffix else sku
                options.append({"label": label, "value": sku})
            return options
        finally:
            conn.close()

    def get_metric_options(self) -> list[dict]:
        return [
            {"key": "orders", "label": "Orders", "type": "int"},
            {"key": "units", "label": "Units", "type": "number"},
            {"key": "gmv", "label": "GMV", "type": "money"},
            {"key": "daily_sales_7d", "label": "最近7天总销售额", "type": "money"},
            {"key": "daily_sales_14d", "label": "最近14天总销售额", "type": "money"},
            {"key": "monthly_avg_price", "label": "当月均价", "type": "money"},
            {"key": "prev_month_avg_price", "label": "上月均价", "type": "money"},
            {"key": "ad_spend", "label": "Ad Spend", "type": "money"},
            {"key": "ad_sales", "label": "Ad Sales", "type": "money"},
            {"key": "ad_dependency_rate", "label": "Ad Dependency Rate", "type": "percent"},
            {"key": "ad_sales_ratio", "label": "Ad Sales Ratio", "type": "percent"},
            {"key": "tacos", "label": "TACOS", "type": "percent"},
            {"key": "profit", "label": "Operating Profit", "type": "money"},
            {"key": "current_available_inventory", "label": "Current Available Inventory", "type": "number"},
            {"key": "reserved_inventory", "label": "Reserved Inventory", "type": "number"},
            {"key": "walmart_inbound_inventory", "label": "Walmart Inbound Inventory", "type": "number"},
            {"key": "local_inventory", "label": "Local Inventory", "type": "number"},
            {"key": "overseas_warehouse_inventory", "label": "Overseas Warehouse Inventory", "type": "number"},
            {"key": "total_inbound_inventory", "label": "Total Inbound Inventory", "type": "number"},
            {"key": "available_days", "label": "Available Days", "type": "number"},
            {"key": "total_cover_days", "label": "Total Cover Days", "type": "number"},
            {"key": "inventory_turnover_days", "label": "Inventory Turnover Days", "type": "number"},
            {"key": "production_cycle_days", "label": "Production Cycle Days", "type": "number"},
            {"key": "shipping_lead_days", "label": "Shipping Lead Days", "type": "number"},
            {"key": "supply_days", "label": "Supply Days", "type": "number"},
            {"key": "arrival_gap", "label": "Arrival Gap", "type": "number"},
            {"key": "risk_level", "label": "Risk Level", "type": "text"},
            {"key": "arrival_warning", "label": "Arrival Warning", "type": "text"},
            {"key": "replenishment_qty", "label": "Replenishment Qty", "type": "number"},
            {"key": "high_stock_flag", "label": "High Stock Flag", "type": "text"},
            {"key": "has_sales", "label": "Has Sales", "type": "text"},
            {"key": "no_movement_flag", "label": "No Movement Flag", "type": "text"},
            {"key": "listing_quality", "label": "Listing Quality", "type": "number"},
        ]

    def get_chart_options(self) -> list[dict]:
        return [
            {"key": "gmv", "label": "GMV Trend", "type": "money", "color": "#16a34a"},
            {"key": "orders", "label": "Orders Trend", "type": "number", "color": "#0ea5e9"},
            {"key": "units", "label": "Units Trend", "type": "number", "color": "#2563eb"},
            {"key": "ad_spend", "label": "Ad Spend Trend", "type": "money", "color": "#f97316"},
            {"key": "ad_sales", "label": "Ad Sales Trend", "type": "money", "color": "#8b5cf6"},
            {"key": "tacos", "label": "TACOS Trend", "type": "percent", "color": "#dc2626"},
            {"key": "profit", "label": "Operating Profit Trend", "type": "money", "color": "#14b8a6"},
            {"key": "current_available_inventory", "label": "Current Available Inventory Trend", "type": "number", "color": "#0f766e"},
            {"key": "total_inbound_inventory", "label": "Total Inbound Inventory Trend", "type": "number", "color": "#64748b"},
        ]

    def get_field_groups(self) -> list[dict]:
        return [
            {"group": "Basic", "fields": [("date", "Date"), ("sku", "SKU"), ("item_id", "Item ID"), ("product_name", "Product Name")]},
            {"group": "Sales", "fields": [("orders", "Orders"), ("units", "Units"), ("gmv", "GMV"), ("daily_sales_7d", "最近7天总销售额"), ("daily_sales_14d", "最近14天总销售额"), ("monthly_avg_price", "当月均价"), ("prev_month_avg_price", "上月均价")]},
            {"group": "Ads", "fields": [("ad_spend", "Ad Spend"), ("ad_sales", "Ad Sales"), ("ad_dependency_rate", "Ad Dependency Rate"), ("ad_sales_ratio", "Ad Sales Ratio"), ("tacos", "TACOS"), ("profit", "Profit")]},
            {"group": "Inventory", "fields": [("current_available_inventory", "Current Available Inventory"), ("reserved_inventory", "Reserved Inventory"), ("walmart_inbound_inventory", "Walmart Inbound Inventory"), ("local_inventory", "Local Inventory"), ("overseas_warehouse_inventory", "Overseas Warehouse Inventory"), ("total_inbound_inventory", "Total Inbound Inventory"), ("inventory_snapshot_date", "Inventory Snapshot Date")]},
            {"group": "Decision", "fields": [("available_days", "Available Days"), ("total_cover_days", "Total Cover Days"), ("inventory_turnover_days", "Inventory Turnover Days"), ("production_cycle_days", "Production Cycle Days"), ("shipping_lead_days", "Shipping Lead Days"), ("supply_days", "Supply Days"), ("arrival_gap", "Arrival Gap"), ("risk_level", "Risk Level"), ("replenishment_qty", "Replenishment Qty"), ("high_stock_flag", "High Stock Flag"), ("no_movement_flag", "No Movement Flag"), ("has_sales", "Has Sales"), ("arrival_warning", "Arrival Warning")]},
            {"group": "Quality", "fields": [("listing_quality", "Listing Quality")]},
        ]

    def _load_sales_rows(self, sku_scope: str, days: int) -> list[dict]:
        start_date, end_date = self._date_range(days)
        params: list = [start_date, end_date]
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cancelled = self._cancelled_sql("o")
            sql = f"""
                SELECT o.payment_time AS payment_time,
                       o.platform_order_id AS platform_order_id,
                       o.order_type AS order_type,
                       COALESCE(o.order_total_amount, 0) AS order_total_amount,
                       COALESCE(o.seller_tail_shipping_usd, 0) AS seller_tail_shipping_usd,
                       i.sku AS sku,
                       COALESCE(sm.product_id, '') AS item_id,
                       COALESCE(sm.product_name_cn, sm.product_name_en, sm.product_name, i.product_name, '') AS product_name,
                       COALESCE(i.quantity, 0) AS quantity,
                       COALESCE(i.item_amount, 0) AS item_amount,
                       COALESCE(i.ad_cost, 0) AS ad_cost,
                       COALESCE(i.real_profit, 0) AS real_profit,
                       COALESCE(sm.base_cost_usd, 0) AS base_cost_usd,
                       COALESCE(sm.wfs_total_cost_usd, COALESCE(sm.total_cost_usd, 0)) AS wfs_total_cost_usd,
                       COALESCE(sm.total_cost_usd, 0) AS total_cost_usd,
                       COALESCE(sm.wfs_fee_usd, 0) AS wfs_fee_usd,
                       COALESCE(sm.seller_tail_shipping_usd, 0) AS sku_seller_tail_shipping_usd
                FROM orders o
                LEFT JOIN order_items i
                    ON o.store_code = i.store_code
                   AND o.platform_order_id = i.platform_order_id
                LEFT JOIN sku_master sm ON i.sku = sm.sku
                WHERE TRIM(COALESCE(i.sku, '')) <> ''
                  AND NOT ({cancelled})
            """
            params = []
            sql += self._sku_filter_sql(sku_scope, params)
            cursor.execute(sql, tuple(params))
            grouped: dict[tuple[str, str], dict] = {}
            seen_orders: dict[tuple[str, str], set[str]] = {}
            for raw in cursor.fetchall():
                row = dict(raw)
                day = stored_EST_date(row.get("payment_time"))
                if not self._date_in_range(day, start_date, end_date):
                    continue
                sku = self._safe_str(row.get("sku"))
                key = (day, sku)
                bucket = grouped.setdefault(key, {
                    "date": day,
                    "sku": sku,
                    "item_id": self._safe_str(row.get("item_id")),
                    "product_name": self._safe_str(row.get("product_name")),
                    "orders": 0,
                    "units": 0.0,
                    "gmv": 0.0,
                    "product_profit": 0.0,
                    "profit": 0.0,
                })
                order_id = self._safe_str(row.get("platform_order_id"))
                seen = seen_orders.setdefault(key, set())
                if order_id and order_id not in seen:
                    seen.add(order_id)
                    bucket["orders"] += 1
                quantity = self._safe_float(row.get("quantity"))
                item_amount = self._safe_float(row.get("item_amount"))
                bucket["units"] += quantity
                bucket["gmv"] += item_amount
                bucket["product_profit"] += self._line_product_profit_before_ads(row)
            for bucket in grouped.values():
                bucket["profit"] = bucket["product_profit"]
            return list(grouped.values())
        finally:
            conn.close()

    def _load_ad_rows(self, sku_scope: str, days: int) -> list[dict]:
        start_date, end_date = self._date_range(days)
        params: list = []
        conn = get_connection()
        try:
            cursor = conn.cursor()
            sql = AdService._deduped_ad_data_cte() + """
                SELECT ad.report_date AS report_date,
                       ad.sku AS sku,
                       COALESCE(ad.item_id, '') AS item_id,
                       COALESCE(ad.ad_spend, 0) AS ad_spend,
                       COALESCE(ad.ad_sales, 0) AS ad_sales
                FROM latest_ad_data ad
                LEFT JOIN sku_master sm ON ad.sku = sm.sku
                WHERE TRIM(COALESCE(ad.sku, '')) <> ''
            """
            sql += self._ad_filter_sql(sku_scope, params)
            cursor.execute(sql, tuple(params))
            grouped: dict[tuple[str, str], dict] = {}
            for raw in cursor.fetchall():
                row = dict(raw)
                day = stored_EST_date(row.get("report_date"))
                if not self._date_in_range(day, start_date, end_date):
                    continue
                sku = self._safe_str(row.get("sku"))
                key = (day, sku)
                bucket = grouped.setdefault(key, {"date": day, "sku": sku, "item_id": self._safe_str(row.get("item_id")), "ad_spend": 0.0, "ad_sales": 0.0})
                bucket["ad_spend"] += self._safe_float(row.get("ad_spend"))
                bucket["ad_sales"] += self._safe_float(row.get("ad_sales"))
            return list(grouped.values())
        finally:
            conn.close()

    def _load_inventory_rows(self, sku_scope: str) -> dict[str, dict]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT iw.sku AS sku,
                       MAX(COALESCE(iw.item_id, sm.product_id, '')) AS item_id,
                       MAX(COALESCE(iw.product_name_cn, sm.product_name_cn, sm.product_name_en, sm.product_name, '')) AS product_name,
                       ROUND(COALESCE(SUM(iw.available_units), 0), 2) AS current_available_inventory,
                       ROUND(COALESCE(SUM(iw.reserved_units), 0), 2) AS reserved_inventory,
                       ROUND(COALESCE(SUM(COALESCE(iw.wfs_inbound_units, iw.inbound_units, 0)), 0), 2) AS walmart_inbound_inventory,
                       ROUND(COALESCE(SUM(iw.local_available_qty), 0), 2) AS local_inventory,
                       ROUND(COALESCE(SUM(iw.overseas_warehouse_qty), 0), 2) AS overseas_warehouse_inventory,
                       ROUND(MAX(COALESCE(iw.production_cycle_days, 0)), 2) AS production_cycle_days,
                       ROUND(MAX(COALESCE(iw.shipping_lead_days, 0)), 2) AS shipping_lead_days,
                       ROUND(MAX(COALESCE(sm.listing_quality_score, 0)), 2) AS listing_quality
                FROM inventory_wfs iw
                LEFT JOIN sku_master sm ON iw.sku = sm.sku
                WHERE TRIM(COALESCE(iw.sku, '')) <> ''
                GROUP BY iw.sku
                """
            )
            rows = {}
            for raw in cursor.fetchall():
                row = dict(raw)
                if not self._inventory_filter_match(row, sku_scope):
                    continue
                sku = self._safe_str(row.get("sku"))
                row["total_inbound_inventory"] = round(
                    self._safe_float(row.get("walmart_inbound_inventory")),
                    2,
                )
                row["total_inventory"] = round(
                    self._safe_float(row.get("current_available_inventory"))
                    + self._safe_float(row.get("walmart_inbound_inventory"))
                    + self._safe_float(row.get("local_inventory"))
                    + self._safe_float(row.get("overseas_warehouse_inventory")),
                    2,
                )
                rows[sku] = row
            return rows
        finally:
            conn.close()

    def _load_inventory_snapshot_rows(self, sku_scope: str, days: int) -> dict[tuple[str, str], dict]:
        start_date, end_date = self._date_range(days)
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
                  AND name = 'inventory_daily_snapshot'
                """
            )
            if not cursor.fetchone():
                return {}

            cursor.execute(
                """
                SELECT snap.snapshot_date AS snapshot_date,
                       snap.sku AS sku,
                       COALESCE(sm.product_id, '') AS item_id,
                       COALESCE(sm.product_name_cn, sm.product_name_en, sm.product_name, '') AS product_name,
                       ROUND(COALESCE(SUM(snap.available_units), 0), 2) AS current_available_inventory,
                       ROUND(COALESCE(SUM(snap.inbound_units), 0), 2) AS walmart_inbound_inventory,
                       ROUND(COALESCE(SUM(snap.total_inbound_units), 0), 2) AS total_inbound_inventory
                FROM inventory_daily_snapshot snap
                LEFT JOIN sku_master sm ON snap.sku = sm.sku
                WHERE snap.snapshot_date BETWEEN ? AND ?
                  AND TRIM(COALESCE(snap.sku, '')) <> ''
                GROUP BY snap.snapshot_date, snap.sku
                """,
                (start_date, end_date),
            )
            rows: dict[tuple[str, str], dict] = {}
            for raw in cursor.fetchall():
                row = dict(raw)
                if not self._inventory_filter_match(row, sku_scope):
                    continue
                day = self._safe_str(row.get("snapshot_date"))
                sku = self._safe_str(row.get("sku"))
                if day and sku:
                    rows[(day, sku)] = row
            return rows
        finally:
            conn.close()

    def _load_inventory_snapshot_totals(self, sku_scope: str, days: int) -> dict[str, dict]:
        snapshot_rows = self._load_inventory_snapshot_rows(sku_scope, days)
        totals: dict[str, dict] = {}
        for (day, _sku), row in snapshot_rows.items():
            bucket = totals.setdefault(
                day,
                {
                    "date": day,
                    "current_available_inventory": 0.0,
                    "total_inbound_inventory": 0.0,
                },
            )
            bucket["current_available_inventory"] += self._safe_float(row.get("current_available_inventory"))
            bucket["total_inbound_inventory"] += self._safe_float(row.get("total_inbound_inventory"))
        for bucket in totals.values():
            bucket["current_available_inventory"] = round(self._safe_float(bucket.get("current_available_inventory")), 2)
            bucket["total_inbound_inventory"] = round(self._safe_float(bucket.get("total_inbound_inventory")), 2)
        return totals

    def _apply_decision_fields(self, row: dict) -> dict:
        daily_7d = self._safe_float(row.get("daily_units_7d"))
        inventory_missing = row.get("current_available_inventory") is None or row.get("total_inventory") is None
        available = self._safe_float(row.get("current_available_inventory"))
        total_inventory = self._safe_float(row.get("total_inventory"))
        production = self._safe_float(row.get("production_cycle_days"))
        shipping = self._safe_float(row.get("shipping_lead_days"))
        supply_days = production + shipping
        if daily_7d > 0 and inventory_missing:
            row["available_days"] = None
            row["total_cover_days"] = None
            row["inventory_turnover_days"] = None
            row["arrival_gap"] = None
            row["replenishment_qty"] = None
            row["has_sales"] = "Yes"
            row["no_movement_flag"] = "No"
        elif daily_7d > 0:
            row["available_days"] = round(available / daily_7d, 2)
            row["total_cover_days"] = round(total_inventory / daily_7d, 2)
            row["inventory_turnover_days"] = round(total_inventory / daily_7d, 2)
            row["arrival_gap"] = round(row["available_days"] - supply_days, 2)
            row["replenishment_qty"] = max(0, round(self.TARGET_DAYS * daily_7d - total_inventory, 2))
            row["has_sales"] = "Yes"
            row["no_movement_flag"] = "No"
        else:
            row["available_days"] = None
            row["total_cover_days"] = None
            row["inventory_turnover_days"] = None
            row["arrival_gap"] = None
            row["replenishment_qty"] = 0
            row["has_sales"] = "No"
            row["no_movement_flag"] = "Yes"
        row["supply_days"] = round(supply_days, 2) if supply_days > 0 else None
        row["high_stock_flag"] = "Yes" if daily_7d > 0 and self._safe_float(row.get("inventory_turnover_days")) > 60 and daily_7d < 1 else "No"
        row["arrival_warning"] = self._arrival_warning(row)
        row["risk_level"] = self._risk_level(row)
        return row

    def _arrival_warning(self, row: dict) -> str:
        daily_7d = self._safe_float(row.get("daily_units_7d"))
        available_days = row.get("available_days")
        supply_days = self._safe_float(row.get("supply_days"))
        inbound = self._safe_float(row.get("total_inbound_inventory"))
        if daily_7d <= 0:
            return self.RISK_NO_MOVEMENT
        if available_days is None or supply_days <= 0:
            return self.RISK_UNKNOWN
        if inbound <= 0:
            return "Yes" if self._safe_float(available_days) < supply_days else "No"
        return "Yes" if self._safe_float(row.get("total_cover_days")) < supply_days else "No"

    def _risk_level(self, row: dict) -> str:
        daily_7d = self._safe_float(row.get("daily_units_7d"))
        available_days = row.get("available_days")
        if daily_7d <= 0:
            return self.RISK_NO_MOVEMENT
        if available_days is None:
            return self.RISK_UNKNOWN
        available_days = self._safe_float(available_days)
        if available_days > 30 and row.get("arrival_warning") != "Yes":
            return self.RISK_SAFE
        if available_days > 15:
            return self.RISK_LOW
        if available_days > 7:
            return self.RISK_MEDIUM
        return self.RISK_HIGH

    def _merged_table_rows(self, sku_scope: str, days: int) -> list[dict]:
        display_start_date, display_end_date = self._date_range(days)
        lookback_days = self._sales_lookback_days(days)
        sales_rows = self._load_sales_rows(sku_scope, lookback_days)
        ad_rows = self._load_ad_rows(sku_scope, lookback_days)
        inventory = self._load_inventory_rows(sku_scope)
        inventory_snapshots = self._load_inventory_snapshot_rows(sku_scope, days)
        sales_7d_by_sku, sales_14d_by_sku, units_7d_by_sku, units_14d_by_sku = self._recent_sales_window_totals(
            sales_rows,
            display_end_date,
        )
        monthly_sales_by_sku, monthly_units_by_sku = self._monthly_sales_totals(sales_rows)
        merged: dict[tuple[str, str], dict] = {}
        for row in sales_rows:
            day = self._safe_str(row.get("date"))
            if not self._date_in_range(day, display_start_date, display_end_date):
                continue
            key = (self._safe_str(row.get("date")), self._safe_str(row.get("sku")))
            merged[key] = {
                "date": key[0],
                "sku": key[1],
                "item_id": self._safe_str(row.get("item_id")),
                "product_name": self._safe_str(row.get("product_name")),
                "orders": self._safe_int(row.get("orders")),
                "units": self._safe_float(row.get("units")),
                "gmv": self._safe_float(row.get("gmv")),
                "product_profit": self._safe_float(row.get("product_profit")),
                "profit": self._safe_float(row.get("profit")),
                "ad_spend": 0.0,
                "ad_sales": 0.0,
            }
        for row in ad_rows:
            day = self._safe_str(row.get("date"))
            if not self._date_in_range(day, display_start_date, display_end_date):
                continue
            key = (self._safe_str(row.get("date")), self._safe_str(row.get("sku")))
            if key not in merged:
                inv = inventory.get(key[1], {})
                merged[key] = {
                    "date": key[0],
                    "sku": key[1],
                    "item_id": self._safe_str(row.get("item_id") or inv.get("item_id")),
                    "product_name": self._safe_str(inv.get("product_name")),
                    "orders": 0,
                    "units": 0.0,
                    "gmv": 0.0,
                    "product_profit": 0.0,
                    "profit": 0.0,
                }
            merged[key]["ad_spend"] = self._safe_float(row.get("ad_spend"))
            merged[key]["ad_sales"] = self._safe_float(row.get("ad_sales"))
        today_key = now_EST().strftime("%Y-%m-%d")
        if not merged:
            for sku, inv in inventory.items():
                merged[(today_key, sku)] = {"date": today_key, "sku": sku, "orders": 0, "units": 0.0, "gmv": 0.0, "product_profit": 0.0, "profit": 0.0, "ad_spend": 0.0, "ad_sales": 0.0}
        for row in merged.values():
            sku = row["sku"]
            inv = inventory.get(sku, {})
            snapshot = inventory_snapshots.get((self._safe_str(row.get("date")), sku))
            month_key = self._safe_str(row.get("date"))[:7]
            prev_month_key = self._previous_month_key(month_key)
            row["item_id"] = row.get("item_id") or self._safe_str(inv.get("item_id"))
            row["product_name"] = row.get("product_name") or self._safe_str(inv.get("product_name"))
            row["daily_units_7d"] = round(units_7d_by_sku.get(sku, 0.0) / 7, 4)
            row["daily_units_14d"] = round(units_14d_by_sku.get(sku, 0.0) / 14, 4)
            row["daily_sales_7d"] = round(sales_7d_by_sku.get(sku, 0.0), 4)
            row["daily_sales_14d"] = round(sales_14d_by_sku.get(sku, 0.0), 4)
            month_sales = monthly_sales_by_sku.get((month_key, sku), 0.0)
            month_units = monthly_units_by_sku.get((month_key, sku), 0.0)
            prev_month_sales = monthly_sales_by_sku.get((prev_month_key, sku), 0.0)
            prev_month_units = monthly_units_by_sku.get((prev_month_key, sku), 0.0)
            row["monthly_avg_price"] = round(month_sales / month_units, 4) if month_units > 0 else None
            row["prev_month_avg_price"] = round(prev_month_sales / prev_month_units, 4) if prev_month_units > 0 else None
            row["tacos"] = round(row["ad_spend"] / row["gmv"], 4) if self._safe_float(row.get("gmv")) > 0 else None
            row["ad_dependency_rate"] = round(row["ad_sales"] / row["gmv"], 4) if self._safe_float(row.get("gmv")) > 0 else None
            row["ad_sales_ratio"] = round(row["ad_sales"] / row["gmv"], 4) if self._safe_float(row.get("gmv")) > 0 else None
            row["profit"] = round(
                self._safe_float(row.get("product_profit")) - self._safe_float(row.get("ad_spend")),
                2,
            )
            for field in (
                "current_available_inventory", "reserved_inventory", "walmart_inbound_inventory",
                "local_inventory", "overseas_warehouse_inventory",
                "total_inbound_inventory", "total_inventory", "production_cycle_days",
                "shipping_lead_days", "listing_quality",
            ):
                row[field] = inv.get(field, 0 if field not in {"production_cycle_days", "shipping_lead_days", "listing_quality"} else None)
            if snapshot:
                row["current_available_inventory"] = self._safe_float(snapshot.get("current_available_inventory"))
                row["walmart_inbound_inventory"] = self._safe_float(snapshot.get("walmart_inbound_inventory"))
                row["total_inbound_inventory"] = self._safe_float(snapshot.get("total_inbound_inventory"))
                row["total_inventory"] = round(
                    self._safe_float(row.get("current_available_inventory"))
                    + self._safe_float(row.get("walmart_inbound_inventory"))
                    + self._safe_float(row.get("local_inventory"))
                    + self._safe_float(row.get("overseas_warehouse_inventory")),
                    2,
                )
                row["inventory_snapshot_date"] = self._safe_str(snapshot.get("snapshot_date"))
            elif self._safe_str(row.get("date")) != today_key:
                row["current_available_inventory"] = None
                row["walmart_inbound_inventory"] = None
                row["total_inbound_inventory"] = None
                row["total_inventory"] = None
                row["inventory_snapshot_date"] = ""
            else:
                row["inventory_snapshot_date"] = today_key
            self._apply_decision_fields(row)
        return sorted(merged.values(), key=lambda r: (r.get("date", ""), r.get("sku", "")), reverse=True)

    def get_metric_summary(self, sku_scope: str = ALL_SKU, days: int = 14) -> dict:
        rows = self._merged_table_rows(sku_scope, days)
        sales_rows_lookback = self._load_sales_rows(sku_scope, self._sales_lookback_days(days))
        _start_date, end_date = self._date_range(days)
        sales_7d_by_sku, sales_14d_by_sku, units_7d_by_sku, units_14d_by_sku = self._recent_sales_window_totals(
            sales_rows_lookback,
            end_date,
        )
        monthly_sales_by_sku, monthly_units_by_sku = self._monthly_sales_totals(sales_rows_lookback)
        current_month_key = end_date[:7]
        previous_month_key = self._previous_month_key(current_month_key)
        current_month_sales = sum(value for (month_key, _sku), value in monthly_sales_by_sku.items() if month_key == current_month_key)
        current_month_units = sum(value for (month_key, _sku), value in monthly_units_by_sku.items() if month_key == current_month_key)
        previous_month_sales = sum(value for (month_key, _sku), value in monthly_sales_by_sku.items() if month_key == previous_month_key)
        previous_month_units = sum(value for (month_key, _sku), value in monthly_units_by_sku.items() if month_key == previous_month_key)
        sku_set = {self._safe_str(row.get("sku")) for row in rows if self._safe_str(row.get("sku"))}
        active_sku_set = self._active_sku_set(sku_scope)
        effective_sku_set = {sku for sku in sku_set if not active_sku_set or sku in active_sku_set}
        moving_sku_set = {
            self._safe_str(row.get("sku"))
            for row in rows
            if self._safe_float(row.get("units")) > 0
            and self._safe_str(row.get("sku"))
            and (not active_sku_set or self._safe_str(row.get("sku")) in active_sku_set)
        }
        inventory = self._load_inventory_rows(sku_scope)
        gmv = sum(self._safe_float(row.get("gmv")) for row in rows)
        ad_spend = sum(self._safe_float(row.get("ad_spend")) for row in rows)
        ad_sales = sum(self._safe_float(row.get("ad_sales")) for row in rows)
        return {
            "orders": sum(self._safe_int(row.get("orders")) for row in rows),
            "units": round(sum(self._safe_float(row.get("units")) for row in rows), 2),
            "gmv": round(gmv, 2),
            "ad_spend": round(ad_spend, 2),
            "ad_sales": round(ad_sales, 2),
            "ad_dependency_rate": round(ad_sales / gmv, 4) if gmv > 0 else None,
            "ad_sales_ratio": round(ad_sales / gmv, 4) if gmv > 0 else None,
            "tacos": round(ad_spend / gmv, 4) if gmv > 0 else None,
            "profit": round(sum(self._safe_float(row.get("profit")) for row in rows), 2),
            "daily_sales_7d": round(sum(sales_7d_by_sku.values()), 4),
            "daily_sales_14d": round(sum(sales_14d_by_sku.values()), 4),
            "daily_units_7d": round(sum(units_7d_by_sku.values()) / 7, 4),
            "daily_units_14d": round(sum(units_14d_by_sku.values()) / 14, 4),
            "monthly_avg_price": round(current_month_sales / current_month_units, 4) if current_month_units > 0 else None,
            "prev_month_avg_price": round(previous_month_sales / previous_month_units, 4) if previous_month_units > 0 else None,
            "current_available_inventory": round(sum(self._safe_float(row.get("current_available_inventory")) for row in inventory.values()), 2),
            "reserved_inventory": round(sum(self._safe_float(row.get("reserved_inventory")) for row in inventory.values()), 2),
            "walmart_inbound_inventory": round(sum(self._safe_float(row.get("walmart_inbound_inventory")) for row in inventory.values()), 2),
            "local_inventory": round(sum(self._safe_float(row.get("local_inventory")) for row in inventory.values()), 2),
            "overseas_warehouse_inventory": round(sum(self._safe_float(row.get("overseas_warehouse_inventory")) for row in inventory.values()), 2),
            "total_inbound_inventory": round(sum(self._safe_float(row.get("total_inbound_inventory")) for row in inventory.values()), 2),
            "sku_count": len(active_sku_set) if active_sku_set else len(effective_sku_set),
            "moving_sku_count": len(moving_sku_set),
            "moving_sku_rate": round(len(moving_sku_set) / (len(active_sku_set) if active_sku_set else len(effective_sku_set)), 4)
            if (len(active_sku_set) if active_sku_set else len(effective_sku_set)) > 0
            else None,
        }

    def get_chart_series(self, chart_key: str, sku_scope: str = ALL_SKU, days: int = 14) -> list[dict]:
        key = self._safe_str(chart_key)
        if key in {"current_available_inventory", "total_inbound_inventory"}:
            snapshot_totals = self._load_inventory_snapshot_totals(sku_scope, days)
            start_date, _end_date = self._date_range(days)
            start = datetime.strptime(start_date, "%Y-%m-%d")
            series = []
            for offset in range(max(1, self._safe_int(days) or 14)):
                day = self._date_text(start + timedelta(days=offset))
                row = snapshot_totals.get(
                    day,
                    {
                        "date": day,
                        "current_available_inventory": 0.0,
                        "total_inbound_inventory": 0.0,
                    },
                )
                series.append(dict(row))
            return self._aggregate_point_in_time_series_by_week(series, fields=[key]) if (self._safe_int(days) or 14) >= 45 else series

        rows = self._merged_table_rows(sku_scope, days)
        by_day: dict[str, dict] = {}
        for row in rows:
            day = self._safe_str(row.get("date"))
            current = by_day.setdefault(
                day,
                {
                    "date": day,
                    "orders": 0,
                    "units": 0.0,
                    "gmv": 0.0,
                    "ad_spend": 0.0,
                    "ad_sales": 0.0,
                    "profit": 0.0,
                    "current_available_inventory": 0.0,
                    "total_inbound_inventory": 0.0,
                },
            )
            for field in ("orders", "units", "gmv", "ad_spend", "ad_sales", "profit"):
                current[field] += self._safe_float(row.get(field))
            current["current_available_inventory"] += self._safe_float(row.get("current_available_inventory"))
            current["total_inbound_inventory"] += self._safe_float(row.get("total_inbound_inventory"))
        start_date, _end_date = self._date_range(days)
        start = datetime.strptime(start_date, "%Y-%m-%d")
        series = []
        for offset in range(max(1, self._safe_int(days) or 14)):
            day = self._date_text(start + timedelta(days=offset))
            row = by_day.get(
                day,
                {
                    "date": day,
                    "orders": 0,
                    "units": 0.0,
                    "gmv": 0.0,
                    "ad_spend": 0.0,
                    "ad_sales": 0.0,
                    "profit": 0.0,
                    "current_available_inventory": 0.0,
                    "total_inbound_inventory": 0.0,
                },
            )
            row["tacos"] = round(row["ad_spend"] / row["gmv"], 4) if self._safe_float(row.get("gmv")) > 0 else None
            series.append(row)
        return self._aggregate_chart_series_by_week(series) if (self._safe_int(days) or 14) >= 45 else series

    def _aggregate_point_in_time_series_by_week(self, rows: list[dict], fields: list[str]) -> list[dict]:
        buckets: dict[str, dict] = {}
        for row in rows:
            date_text = self._safe_str(row.get("date"))
            try:
                day = datetime.strptime(date_text[:10], "%Y-%m-%d")
            except Exception:
                continue
            week_start = day - timedelta(days=day.weekday())
            week_key = self._date_text(week_start)
            bucket = buckets.get(week_key)
            if bucket is None or date_text >= self._safe_str(bucket.get("date")):
                buckets[week_key] = {"date": date_text, **{field: self._safe_float(row.get(field)) for field in fields}}
        return [buckets[week_key] for week_key in sorted(buckets)]

    def _aggregate_chart_series_by_week(self, rows: list[dict]) -> list[dict]:
        buckets: dict[str, dict] = {}
        for row in rows:
            date_text = self._safe_str(row.get("date"))
            try:
                day = datetime.strptime(date_text[:10], "%Y-%m-%d")
            except Exception:
                continue
            week_start = day - timedelta(days=day.weekday())
            week_key = self._date_text(week_start)
            bucket = buckets.setdefault(
                week_key,
                {
                    "date": week_key,
                    "orders": 0.0,
                    "units": 0.0,
                    "gmv": 0.0,
                    "ad_spend": 0.0,
                    "ad_sales": 0.0,
                    "profit": 0.0,
                    "current_available_inventory": 0.0,
                    "total_inbound_inventory": 0.0,
                },
            )
            for field in ("orders", "units", "gmv", "ad_spend", "ad_sales", "profit", "current_available_inventory", "total_inbound_inventory"):
                bucket[field] += self._safe_float(row.get(field))

        weekly_rows = []
        for week_key in sorted(buckets):
            bucket = buckets[week_key]
            gmv = self._safe_float(bucket.get("gmv"))
            ad_spend = self._safe_float(bucket.get("ad_spend"))
            bucket["orders"] = int(self._safe_float(bucket.get("orders")))
            for field in ("units", "gmv", "ad_spend", "ad_sales", "profit"):
                bucket[field] = round(self._safe_float(bucket.get(field)), 2)
            bucket["tacos"] = round(ad_spend / gmv, 4) if gmv > 0 else None
            weekly_rows.append(bucket)
        return weekly_rows

    def get_table_rows(self, sku_scope: str = ALL_SKU, days: int = 14, selected_fields=None) -> list[dict]:
        rows = self._merged_table_rows(sku_scope, days)
        if not selected_fields:
            return rows
        selected = set(selected_fields)
        return [{key: value for key, value in row.items() if key in selected} for row in rows]

    def get_sku_analysis_payload(self, sku_scope: str = ALL_SKU, days: int = 14) -> dict:
        try:
            return {
                "sku_options": self.get_sku_options(),
                "metric_options": self.get_metric_options(),
                "chart_options": self.get_chart_options(),
                "field_groups": self.get_field_groups(),
                "summary": self.get_metric_summary(sku_scope, days),
                "charts": {
                    "gmv": self.get_chart_series("gmv", sku_scope, days),
                    "orders": self.get_chart_series("orders", sku_scope, days),
                },
                "table_rows": self.get_table_rows(sku_scope, days),
                "generated_at": EST_datetime_text(),
                "error": "",
            }
        except Exception as exc:
            return {
                "sku_options": [{"label": self.ALL_SKU, "value": self.ALL_SKU}],
                "metric_options": self.get_metric_options(),
                "chart_options": self.get_chart_options(),
                "field_groups": self.get_field_groups(),
                "summary": {},
                "charts": {},
                "table_rows": [],
                "generated_at": EST_datetime_text(),
                "error": str(exc),
            }
