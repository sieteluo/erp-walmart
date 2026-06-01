from __future__ import annotations

from datetime import date, datetime, timedelta

from app.models.db import get_connection
from app.services.ad_service import AdService
from app.services.fulfillment_cost_helper import FulfillmentCostHelper
from app.services.inventory_service import InventoryService
from app.utils.time_utils import now_EST, stored_EST_date


class DashboardService:
    ALL_STORES = "All Stores"

    def __init__(self) -> None:
        self.inventory_service = InventoryService()

    @staticmethod
    def _safe_float(value) -> float:
        try:
            if value in ("", None):
                return 0.0
            return float(value)
        except Exception:
            return 0.0

    @staticmethod
    def _safe_int(value) -> int:
        try:
            return int(float(value or 0))
        except Exception:
            return 0

    @staticmethod
    def _safe_round(value, digits: int = 2):
        if value is None:
            return None
        try:
            return round(float(value), digits)
        except Exception:
            return None

    @staticmethod
    def _today() -> date:
        return now_EST().date()

    def _rolling_7_start(self) -> date:
        return self._today() - timedelta(days=6)

    @staticmethod
    def _date_text(value: date) -> str:
        return value.strftime("%Y-%m-%d")

    @staticmethod
    def _local_datetime_text() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def _cancelled_sql(alias: str = "o") -> str:
        return f"""
            (
                INSTR(COALESCE({alias}.order_status, ''), '取消') > 0
                OR LOWER(COALESCE({alias}.order_status, '')) LIKE '%cancelled%'
                OR LOWER(COALESCE({alias}.order_status, '')) LIKE '%canceled%'
            )
        """

    @staticmethod
    def _date_in_range(day_text: str, start_date: str, end_date: str) -> bool:
        return bool(day_text) and start_date <= day_text <= end_date

    @staticmethod
    def _register_sql_functions(conn) -> None:
        conn.create_function("stored_est_date", 1, stored_EST_date)

    @classmethod
    def _line_profit_sql(cls, order_alias: str = "o", item_alias: str = "i", sku_alias: str = "s") -> str:
        seller_fulfilled = FulfillmentCostHelper.seller_fulfilled_condition(order_alias)
        seller_base_cost = f"""
            CASE
                WHEN COALESCE({sku_alias}.base_cost_usd, 0) > 0 THEN
                    COALESCE({sku_alias}.base_cost_usd, 0)
                ELSE
                    MAX(
                        COALESCE({sku_alias}.total_cost_usd, 0)
                        - COALESCE({sku_alias}.wfs_fee_usd, 0)
                        - COALESCE({sku_alias}.seller_tail_shipping_usd, 0),
                        0
                    )
            END
        """
        non_seller_cost = f"""
            CASE
                WHEN COALESCE({sku_alias}.wfs_total_cost_usd, 0) > 0 THEN
                    COALESCE({sku_alias}.wfs_total_cost_usd, 0)
                ELSE
                    COALESCE({sku_alias}.total_cost_usd, 0)
            END
        """
        base_unit_cost = f"""
            CASE
                WHEN {seller_fulfilled} THEN ({seller_base_cost})
                ELSE ({non_seller_cost})
            END
        """
        allocated_tail_shipping = FulfillmentCostHelper.allocated_tail_shipping_sql(order_alias, item_alias)
        default_tail_shipping = FulfillmentCostHelper.default_tail_shipping_sql(order_alias, item_alias, sku_alias)
        line_total_cost = f"""
            (
                COALESCE({item_alias}.quantity, 0) * ({base_unit_cost})
                + ({allocated_tail_shipping})
                + ({default_tail_shipping})
            )
        """
        return f"""
            CASE
                WHEN ({line_total_cost}) > 0 THEN
                    COALESCE({item_alias}.item_amount, 0)
                    - ({line_total_cost})
                    - COALESCE({item_alias}.ad_cost, 0)
                ELSE
                    COALESCE({item_alias}.real_profit, 0)
            END
        """

    def _line_product_profit_before_ads(self, row: dict) -> float:
        line_total_cost = FulfillmentCostHelper.line_total_cost(row)
        item_amount = self._safe_float(row.get("item_amount"))
        ad_cost = self._safe_float(row.get("ad_cost"))
        if line_total_cost > 0:
            return item_amount - line_total_cost - ad_cost
        real_profit = self._safe_float(row.get("real_profit"))
        if real_profit:
            return real_profit
        return 0.0

    def _store_code(self, store_scope: str = ALL_STORES) -> str:
        text = str(store_scope or "").strip()
        return "" if not text or text == self.ALL_STORES else text

    def _load_stores(self) -> list[dict]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT store_code, store_name
                FROM stores
                WHERE COALESCE(is_enabled, 1) = 1
                ORDER BY store_code ASC
                """
            )
            rows = [dict(row) for row in cursor.fetchall()]
            if rows:
                return rows
            cursor.execute(
                """
                SELECT store_code, MAX(store_name) AS store_name
                FROM orders
                WHERE COALESCE(store_code, '') <> ''
                GROUP BY store_code
                ORDER BY store_code ASC
                """
            )
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    def get_store_options(self) -> list[dict]:
        options = [{"label": self.ALL_STORES, "value": self.ALL_STORES}]
        for store in self._load_stores():
            store_code = str(store.get("store_code", "") or "")
            store_name = str(store.get("store_name", "") or store_code)
            if store_code:
                options.append({"label": f"{store_name} ({store_code})", "value": store_code})
        return options

    def get_available_metric_options(self) -> list[dict]:
        return [
            {"key": "today_orders", "label": "Today Orders", "type": "int"},
            {"key": "week_orders", "label": "Rolling 7D Orders", "type": "int"},
            {"key": "today_gmv", "label": "Today GMV", "type": "money"},
            {"key": "yesterday_gmv", "label": "Yesterday GMV", "type": "money"},
            {"key": "week_gmv", "label": "Rolling 7D GMV", "type": "money"},
            {"key": "week_ad_spend", "label": "Rolling 7D Ad Spend", "type": "money"},
            {"key": "week_ad_sales", "label": "Rolling 7D Ad Sales", "type": "money"},
            {"key": "week_ad_dependency_rate", "label": "Ad Dependency Rate", "type": "percent"},
            {"key": "week_ad_sales_ratio", "label": "Ad Dependency Rate", "type": "percent"},
            {"key": "week_tacos", "label": "Rolling 7D TACOS", "type": "percent"},
            {"key": "current_available_inventory", "label": "Current Available Inventory", "type": "number"},
            {"key": "reserved_inventory", "label": "Reserved Inventory", "type": "number"},
            {"key": "walmart_inbound_inventory", "label": "Walmart Inbound Inventory", "type": "number"},
            {"key": "local_inventory", "label": "Local Inventory", "type": "number"},
            {"key": "overseas_warehouse_inventory", "label": "Overseas Warehouse Inventory", "type": "number"},
            {"key": "total_inbound_inventory", "label": "Total Inbound Inventory", "type": "number"},
            {"key": "high_stock_sku_count", "label": "High Stock SKU Count", "type": "int"},
            {"key": "sku_movement_rate", "label": "SKU Movement Rate", "type": "percent"},
            {"key": "moving_sku_count", "label": "Moving SKU Count", "type": "int"},
            {"key": "moving_sku_count_14d", "label": "14-Day Dedup Moving SKU", "type": "int"},
            {"key": "sku_movement_rate_14d", "label": "14-Day Dedup SKU Movement Rate", "type": "percent"},
            {"key": "no_movement_with_stock_sku_count", "label": "No Movement With Stock SKU Count", "type": "int"},
            {"key": "low_listing_quality_sku_count", "label": "Low Listing Quality SKU Count", "type": "int"},
            {"key": "low_profit_sku_count", "label": "Low Profit SKU Count", "type": "int"},
            {"key": "week_profit", "label": "Rolling 7D Operating Profit", "type": "money"},
            {"key": "store_count", "label": "Store Count", "type": "int"},
            {"key": "sku_count", "label": "SKU Count", "type": "int"},
        ]

    def get_available_chart_options(self) -> list[dict]:
        return [
            {"key": "gmv", "label": "GMV Trend", "type": "money", "color": "#16a34a"},
            {"key": "orders", "label": "Orders Trend", "type": "number", "color": "#0ea5e9"},
            {"key": "units", "label": "Units Trend", "type": "number", "color": "#0284c7"},
            {"key": "ad_spend", "label": "Ad Spend Trend", "type": "money", "color": "#f97316"},
            {"key": "tacos", "label": "TACOS Trend", "type": "percent", "color": "#8b5cf6"},
            {"key": "profit", "label": "Operating Profit Trend", "type": "money", "color": "#14b8a6"},
            {"key": "available_inventory", "label": "Available Inventory Trend", "type": "number", "color": "#2563eb"},
            {"key": "inbound_inventory", "label": "Inbound Inventory Trend", "type": "number", "color": "#64748b"},
        ]

    def _order_metrics(self, start_date: str, end_date: str, store_code: str = "") -> dict:
        conn = get_connection()
        try:
            self._register_sql_functions(conn)
            cursor = conn.cursor()
            cancelled = self._cancelled_sql("o")
            profit_sql = self._line_profit_sql("o", "i", "s")
            sql = f"""
                SELECT COUNT(DISTINCT o.platform_order_id) AS order_count,
                       COALESCE(SUM(COALESCE(i.item_amount, 0)), 0) AS gmv,
                       COUNT(DISTINCT CASE
                           WHEN COALESCE(i.quantity, 0) > 0 AND TRIM(COALESCE(i.sku, '')) <> ''
                           THEN TRIM(COALESCE(i.sku, ''))
                       END) AS moving_sku_count,
                       COALESCE(SUM({profit_sql}), 0) AS product_profit
                FROM orders o
                LEFT JOIN order_items i
                    ON o.store_code = i.store_code
                   AND o.platform_order_id = i.platform_order_id
                LEFT JOIN sku_master s
                    ON i.sku = s.sku
                WHERE NOT ({cancelled})
                  AND stored_est_date(o.payment_time) BETWEEN ? AND ?
            """
            params = [start_date, end_date]
            if store_code:
                sql += " AND o.store_code = ?"
                params.append(store_code)
            row = cursor.execute(sql, tuple(params)).fetchone() or {}
            return {
                "order_count": self._safe_int(row["order_count"] if row else 0),
                "gmv": round(self._safe_float(row["gmv"] if row else 0), 2),
                "moving_sku_count": self._safe_int(row["moving_sku_count"] if row else 0),
                "product_profit": round(self._safe_float(row["product_profit"] if row else 0), 2),
                # This profit already includes allocated ad_cost on each order line.
                "profit": round(self._safe_float(row["product_profit"] if row else 0), 2),
            }
        finally:
            conn.close()

    def _ad_metrics(self, start_date: str, end_date: str, store_code: str = "") -> dict:
        conn = get_connection()
        try:
            self._register_sql_functions(conn)
            cursor = conn.cursor()
            sql = AdService._deduped_ad_data_cte() + """
                SELECT COALESCE(SUM(COALESCE(ad_spend, 0)), 0) AS ad_spend,
                       COALESCE(SUM(COALESCE(ad_sales, 0)), 0) AS ad_sales
                FROM latest_ad_data
                WHERE 1 = 1
                  AND stored_est_date(report_date) BETWEEN ? AND ?
            """
            params = [start_date, end_date]
            if store_code:
                sql += " AND store_code = ?"
                params.append(store_code)
            row = cursor.execute(sql, tuple(params)).fetchone() or {}
            return {
                "ad_spend": round(self._safe_float(row["ad_spend"] if row else 0), 2),
                "ad_sales": round(self._safe_float(row["ad_sales"] if row else 0), 2),
            }
        finally:
            conn.close()

    def _active_sku_set(self, store_code: str = "") -> set[str]:
        conn = get_connection()
        active_skus: set[str] = set()
        try:
            cursor = conn.cursor()
            sql = """
                SELECT DISTINCT iw.sku AS sku
                FROM inventory_wfs iw
                LEFT JOIN sku_master sm ON iw.sku = sm.sku
                WHERE TRIM(COALESCE(iw.sku, '')) <> ''
                  AND COALESCE(sm.is_active, 1) <> 0
            """
            params = []
            if store_code:
                sql += " AND iw.store_code = ?"
                params.append(store_code)
            cursor.execute(sql, tuple(params))
            active_skus.update(str(row["sku"] or "").strip() for row in cursor.fetchall() if str(row["sku"] or "").strip())

            if not active_skus:
                sql = """
                    SELECT DISTINCT sku
                    FROM sku_master
                    WHERE TRIM(COALESCE(sku, '')) <> ''
                      AND COALESCE(is_active, 1) <> 0
                """
                params = []
                if store_code:
                    sql += " AND (COALESCE(store, '') = ? OR COALESCE(store, '') = '')"
                    params.append(store_code)
                cursor.execute(sql, tuple(params))
                active_skus.update(str(row["sku"] or "").strip() for row in cursor.fetchall() if str(row["sku"] or "").strip())
            return active_skus
        finally:
            conn.close()

    def _moving_sku_metrics(self, start_date: str, end_date: str, store_code: str = "") -> dict:
        active_skus = self._active_sku_set(store_code)
        conn = get_connection()
        try:
            self._register_sql_functions(conn)
            cursor = conn.cursor()
            cancelled = self._cancelled_sql("o")
            sql = f"""
                SELECT COUNT(DISTINCT TRIM(COALESCE(i.sku, ''))) AS moving_sku_count
                FROM orders o
                INNER JOIN order_items i
                    ON o.store_code = i.store_code
                   AND o.platform_order_id = i.platform_order_id
                WHERE TRIM(COALESCE(i.sku, '')) <> ''
                  AND COALESCE(i.quantity, 0) > 0
                  AND NOT ({cancelled})
                  AND stored_est_date(o.payment_time) BETWEEN ? AND ?
            """
            params = [start_date, end_date]
            if store_code:
                sql += " AND o.store_code = ?"
                params.append(store_code)
            if active_skus:
                placeholders = ", ".join("?" for _ in active_skus)
                sql += f" AND TRIM(COALESCE(i.sku, '')) IN ({placeholders})"
                params.extend(sorted(active_skus))
            row = cursor.execute(sql, tuple(params)).fetchone() or {}
        finally:
            conn.close()

        moving_count = self._safe_int(row["moving_sku_count"] if row else 0)
        active_count = len(active_skus) if active_skus else moving_count
        return {
            "active_sku_count": active_count,
            "moving_sku_count": moving_count,
            "moving_rate": round(moving_count / active_count, 4) if active_count > 0 else None,
        }

    def _inventory_metrics(self, store_code: str = "") -> dict:
        start_30 = self._date_text(self._today() - timedelta(days=29))
        start_7 = self._date_text(self._today() - timedelta(days=6))
        today_text = self._date_text(self._today())
        active_sku_count = len(self._active_sku_set(store_code))
        ad_cte = AdService._deduped_ad_data_cte().strip()
        if ad_cte.upper().startswith("WITH "):
            ad_cte = ad_cte[5:]

        conn = get_connection()
        try:
            self._register_sql_functions(conn)
            cursor = conn.cursor()
            inventory_columns = {str(row["name"] if isinstance(row, dict) or hasattr(row, "keys") else row[1]) for row in cursor.execute("PRAGMA table_info(inventory_wfs)")}

            def inventory_expr(*names: str, default: str = "0") -> str:
                present = [f"iw.{name}" for name in names if name in inventory_columns]
                if not present:
                    return default
                return f"COALESCE({', '.join(present + [default])})"

            available_expr = inventory_expr("available_units")
            reserved_expr = inventory_expr("reserved_units")
            inbound_expr = inventory_expr("wfs_inbound_units", "inbound_units")
            manual_inbound_expr = inventory_expr("manual_inbound_units")
            local_available_expr = inventory_expr("local_available_qty")
            overseas_expr = inventory_expr("overseas_warehouse_qty")
            first_leg_expr = inventory_expr("first_leg_inbound_qty")
            nearest_arrival_expr = inventory_expr("nearest_arrival_date", default="''")
            production_cycle_expr = inventory_expr("production_cycle_days")
            shipping_lead_expr = inventory_expr("shipping_lead_days")
            sql = f"""
                WITH sales_metrics AS (
                    SELECT oi.store_code,
                           oi.sku,
                           COALESCE(SUM(CASE
                               WHEN stored_est_date(o.payment_time) >= ? THEN COALESCE(oi.quantity, 0)
                               ELSE 0
                           END), 0) AS sales_units_7d,
                           COALESCE(SUM(CASE
                               WHEN stored_est_date(o.payment_time) >= ? THEN COALESCE(oi.item_amount, 0)
                               ELSE 0
                           END), 0) AS sales_amount_30d
                    FROM order_items oi
                    INNER JOIN orders o
                        ON oi.store_code = o.store_code
                       AND oi.platform_order_id = o.platform_order_id
                    WHERE NOT ({self._cancelled_sql("o")})
                      AND stored_est_date(o.payment_time) >= ?
                    GROUP BY oi.store_code, oi.sku
                ),
                {ad_cte},
                ad_metrics AS (
                    SELECT store_code,
                           sku,
                           COALESCE(SUM(COALESCE(ad_spend, 0)), 0) AS ad_spend_30d
                    FROM latest_ad_data
                    WHERE COALESCE(sku, '') <> ''
                      AND stored_est_date(report_date) >= ?
                    GROUP BY store_code, sku
                ),
                inventory_base AS (
                    SELECT iw.store_code,
                           iw.sku,
                           {available_expr} AS available_units,
                           {reserved_expr} AS reserved_units,
                           {inbound_expr} AS inbound_units,
                           {manual_inbound_expr} AS manual_inbound_units,
                           {local_available_expr} AS local_available_qty,
                           {overseas_expr} AS overseas_warehouse_qty,
                           {first_leg_expr} AS first_leg_inbound_qty,
                           {nearest_arrival_expr} AS nearest_arrival_date,
                           {production_cycle_expr} AS production_cycle_days,
                           {shipping_lead_expr} AS shipping_lead_days,
                           ROUND(COALESCE(sm.gross_profit_usd, 0), 2) AS unit_profit_usd,
                           ROUND(COALESCE(sm.listing_quality_score, 0), 2) AS listing_quality,
                           COALESCE(sales.sales_units_7d, 0) / 7.0 AS daily_units_7d,
                           COALESCE(sales.sales_amount_30d, 0) AS sales_amount_30d,
                           COALESCE(ad.ad_spend_30d, 0) AS ad_spend_30d
                    FROM inventory_wfs iw
                    LEFT JOIN sku_master sm
                        ON iw.sku = sm.sku
                    LEFT JOIN sales_metrics sales
                        ON iw.store_code = sales.store_code
                       AND iw.sku = sales.sku
                    LEFT JOIN ad_metrics ad
                        ON iw.store_code = ad.store_code
                       AND iw.sku = ad.sku
                    WHERE 1 = 1
                    /* inventory_store_filter */
                ),
                inventory_enriched AS (
                    SELECT ib.*,
                           (COALESCE(ib.inbound_units, 0) + COALESCE(ib.manual_inbound_units, 0) + COALESCE(ib.first_leg_inbound_qty, 0)) AS total_inbound_qty,
                           (COALESCE(ib.available_units, 0) + COALESCE(ib.inbound_units, 0) + COALESCE(ib.manual_inbound_units, 0)
                                + COALESCE(ib.local_available_qty, 0) + COALESCE(ib.overseas_warehouse_qty, 0) + COALESCE(ib.first_leg_inbound_qty, 0)) AS total_stock_qty,
                           CASE
                               WHEN COALESCE(ib.daily_units_7d, 0) > 0 THEN COALESCE(ib.available_units, 0) / COALESCE(ib.daily_units_7d, 0)
                               ELSE NULL
                           END AS available_days,
                           CASE
                               WHEN COALESCE(ib.daily_units_7d, 0) > 0 THEN
                                   (COALESCE(ib.available_units, 0) + COALESCE(ib.inbound_units, 0) + COALESCE(ib.manual_inbound_units, 0)
                                    + COALESCE(ib.local_available_qty, 0) + COALESCE(ib.overseas_warehouse_qty, 0) + COALESCE(ib.first_leg_inbound_qty, 0))
                                   / COALESCE(ib.daily_units_7d, 0)
                               ELSE NULL
                           END AS total_cover_days,
                           (COALESCE(ib.production_cycle_days, 0) + COALESCE(ib.shipping_lead_days, 0)) AS lead_days,
                           CASE
                               WHEN TRIM(COALESCE(ib.nearest_arrival_date, '')) <> ''
                                    AND date(substr(ib.nearest_arrival_date, 1, 10)) IS NOT NULL THEN
                                   julianday(date(substr(ib.nearest_arrival_date, 1, 10))) - julianday(?)
                               ELSE NULL
                           END AS arrival_days,
                           CASE
                               WHEN COALESCE(ib.sales_amount_30d, 0) > 0 THEN COALESCE(ib.ad_spend_30d, 0) / COALESCE(ib.sales_amount_30d, 0)
                               ELSE NULL
                           END AS tacos
                    FROM inventory_base ib
                ),
                inventory_flags AS (
                    SELECT ie.*,
                           CASE
                               WHEN COALESCE(ie.daily_units_7d, 0) <= 0 THEN 0
                               WHEN ie.available_days IS NULL THEN 0
                               WHEN ie.total_inbound_qty <= 0 THEN
                                   CASE
                                       WHEN ie.lead_days > 0 AND ie.available_days < ie.lead_days THEN 1
                                       ELSE 0
                                   END
                               WHEN ie.arrival_days IS NOT NULL THEN
                                   CASE
                                       WHEN ie.arrival_days > ie.available_days THEN 1
                                       ELSE 0
                                   END
                               WHEN ie.lead_days > 0 THEN
                                   CASE
                                       WHEN ie.available_days < ie.lead_days THEN 1
                                       ELSE 0
                                   END
                               ELSE 0
                           END AS arrival_warning_yes,
                           CASE
                               WHEN COALESCE(ie.daily_units_7d, 0) > 0
                                    AND COALESCE(ie.daily_units_7d, 0) < 1
                                    AND ie.total_stock_qty / COALESCE(ie.daily_units_7d, 1) > ? THEN 1
                               ELSE 0
                           END AS is_high_stock
                    FROM inventory_enriched ie
                )
                SELECT COALESCE(SUM(COALESCE(available_units, 0)), 0) AS current_available_inventory,
                       COALESCE(SUM(COALESCE(reserved_units, 0)), 0) AS reserved_inventory,
                       COALESCE(SUM(COALESCE(inbound_units, 0)), 0) AS walmart_inbound_inventory,
                       COALESCE(SUM(COALESCE(local_available_qty, 0)), 0) AS local_inventory,
                       COALESCE(SUM(COALESCE(overseas_warehouse_qty, 0)), 0) AS overseas_warehouse_inventory,
                       COALESCE(SUM(COALESCE(inbound_units, 0)), 0) AS total_inbound_inventory,
                       COALESCE(SUM(CASE
                           WHEN COALESCE(daily_units_7d, 0) <= 0 THEN 0
                           WHEN available_days IS NULL THEN 0
                           WHEN available_days > 30 AND arrival_warning_yes = 0 THEN 0
                           WHEN available_days > 15 AND arrival_warning_yes = 0 THEN 0
                           ELSE 1
                       END), 0) AS oos_risk_sku_count,
                       COALESCE(SUM(COALESCE(is_high_stock, 0)), 0) AS high_stock_sku_count,
                       COALESCE(SUM(CASE WHEN COALESCE(daily_units_7d, 0) > 0 THEN 1 ELSE 0 END), 0) AS moving_sku_count,
                       COALESCE(SUM(CASE
                           WHEN COALESCE(daily_units_7d, 0) <= 0 AND COALESCE(total_stock_qty, 0) > 0 THEN 1
                           ELSE 0
                       END), 0) AS no_movement_with_stock_sku_count,
                       COALESCE(SUM(CASE
                           WHEN tacos IS NOT NULL AND tacos >= ? THEN 1
                           ELSE 0
                       END), 0) AS high_tacos_sku_count,
                       COALESCE(SUM(CASE
                           WHEN COALESCE(daily_units_7d, 0) > 0 AND COALESCE(unit_profit_usd, 0) <= ? THEN 1
                           ELSE 0
                       END), 0) AS low_profit_sku_count,
                       COALESCE(SUM(CASE
                           WHEN COALESCE(listing_quality, 0) > 0 AND COALESCE(listing_quality, 0) < ? THEN 1
                           ELSE 0
                       END), 0) AS low_listing_quality_sku_count
                FROM inventory_flags
                WHERE 1 = 1
            """
            params = [
                start_7,
                start_30,
                start_30,
                start_30,
                today_text,
                self.inventory_service.HIGH_STOCK_DAYS_THRESHOLD,
                self.inventory_service.HIGH_TACOS_THRESHOLD,
                self.inventory_service.LOW_PROFIT_THRESHOLD,
                self.inventory_service.LOW_LISTING_QUALITY_THRESHOLD,
            ]
            if store_code:
                sql = sql.replace(
                    "/* inventory_store_filter */",
                    "AND iw.store_code = ?",
                    1,
                )
                params.insert(4, store_code)
            else:
                sql = sql.replace("/* inventory_store_filter */", "", 1)
            row = cursor.execute(sql, tuple(params)).fetchone() or {}
        finally:
            conn.close()

        metrics = {
            "current_available_inventory": round(self._safe_float(row["current_available_inventory"] if row else 0), 2),
            "reserved_inventory": round(self._safe_float(row["reserved_inventory"] if row else 0), 2),
            "walmart_inbound_inventory": round(self._safe_float(row["walmart_inbound_inventory"] if row else 0), 2),
            "local_inventory": round(self._safe_float(row["local_inventory"] if row else 0), 2),
            "overseas_warehouse_inventory": round(self._safe_float(row["overseas_warehouse_inventory"] if row else 0), 2),
            "total_inbound_inventory": round(self._safe_float(row["total_inbound_inventory"] if row else 0), 2),
            "oos_risk_sku_count": self._safe_int(row["oos_risk_sku_count"] if row else 0),
            "high_stock_sku_count": self._safe_int(row["high_stock_sku_count"] if row else 0),
            "moving_sku_count": self._safe_int(row["moving_sku_count"] if row else 0),
            "no_movement_with_stock_sku_count": self._safe_int(row["no_movement_with_stock_sku_count"] if row else 0),
            "high_tacos_sku_count": self._safe_int(row["high_tacos_sku_count"] if row else 0),
            "low_profit_sku_count": self._safe_int(row["low_profit_sku_count"] if row else 0),
            "low_listing_quality_sku_count": self._safe_int(row["low_listing_quality_sku_count"] if row else 0),
            "sku_count": active_sku_count or 0,
            "sku_movement_rate": None,
        }
        metrics["sku_movement_rate"] = (
            round(metrics["moving_sku_count"] / metrics["sku_count"], 4)
            if metrics["sku_count"] > 0
            else None
        )
        return metrics

    def _ensure_inventory_snapshot_schema(self) -> None:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS inventory_daily_snapshot (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    snapshot_date TEXT NOT NULL,
                    store_code TEXT NOT NULL DEFAULT '',
                    sku TEXT NOT NULL DEFAULT '',
                    available_units REAL DEFAULT 0,
                    inbound_units REAL DEFAULT 0,
                    total_inbound_units REAL DEFAULT 0,
                    is_oos_risk INTEGER DEFAULT 0,
                    is_high_stock INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            cursor.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_inventory_daily_snapshot_unique
                ON inventory_daily_snapshot(snapshot_date, store_code, sku)
                """
            )
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_inventory_daily_snapshot_date_store
                ON inventory_daily_snapshot(snapshot_date, store_code)
                """
            )
            conn.commit()
        finally:
            conn.close()

    def capture_inventory_daily_snapshot(self, snapshot_date: str | None = None) -> dict:
        snapshot_day = snapshot_date or self._date_text(self._today())
        self._ensure_inventory_snapshot_schema()
        try:
            rows = self.inventory_service.get_inventory_list(show_all=True)
        except Exception:
            rows = []
        now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn = get_connection()
        inserted = 0
        try:
            cursor = conn.cursor()
            for row in rows:
                sku = str(row.get("sku") or "").strip()
                if not sku:
                    continue
                store_code = str(row.get("store_code") or row.get("store") or "").strip()
                available = self._safe_float(row.get("available_units"))
                inbound = self._safe_float(row.get("wfs_inbound_units", row.get("inbound_units")))
                total_inbound = inbound
                is_high_stock = 1 if self.inventory_service.is_high_stock(row) else 0
                is_oos_risk = 1 if (
                    row.get("is_oos_risk")
                    or str(row.get("risk_level") or "") in {"Low Warning", "Medium Warning", "High Risk"}
                ) else 0
                cursor.execute(
                    """
                    INSERT INTO inventory_daily_snapshot (
                        snapshot_date, store_code, sku, available_units, inbound_units,
                        total_inbound_units, is_oos_risk, is_high_stock, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(snapshot_date, store_code, sku) DO UPDATE SET
                        available_units = excluded.available_units,
                        inbound_units = excluded.inbound_units,
                        total_inbound_units = excluded.total_inbound_units,
                        is_oos_risk = excluded.is_oos_risk,
                        is_high_stock = excluded.is_high_stock,
                        created_at = excluded.created_at
                    """,
                    (
                        snapshot_day,
                        store_code,
                        sku,
                        available,
                        inbound,
                        total_inbound,
                        is_oos_risk,
                        is_high_stock,
                        now_text,
                    ),
                )
                inserted += 1
            conn.commit()
        finally:
            conn.close()
        return {"success": True, "message": f"Inventory snapshot captured: {inserted} SKU rows.", "count": inserted}

    def _load_inventory_snapshot_metrics(self, store_code: str = "", days: int = 14) -> dict[str, dict]:
        self._ensure_inventory_snapshot_schema()
        end_day = self._today()
        start_day = end_day - timedelta(days=max(1, days) - 1)
        start_text = self._date_text(start_day)
        end_text = self._date_text(end_day)
        conn = get_connection()
        try:
            cursor = conn.cursor()
            sql = """
                SELECT snapshot_date,
                       COUNT(DISTINCT sku) AS active_sku_count,
                       SUM(COALESCE(is_oos_risk, 0)) AS oos_risk_sku_count,
                       SUM(COALESCE(is_high_stock, 0)) AS high_stock_sku_count
                FROM inventory_daily_snapshot
                WHERE snapshot_date BETWEEN ? AND ?
            """
            params = [start_text, end_text]
            if store_code:
                sql += " AND store_code = ?"
                params.append(store_code)
            sql += " GROUP BY snapshot_date"
            cursor.execute(sql, tuple(params))
            return {str(row["snapshot_date"]): dict(row) for row in cursor.fetchall()}
        finally:
            conn.close()

    def ensure_inventory_snapshot_for_today(self) -> bool:
        snapshot_day = self._date_text(self._today())
        self._ensure_inventory_snapshot_schema()
        conn = get_connection()
        try:
            cursor = conn.cursor()
            row = cursor.execute(
                """
                SELECT 1
                FROM inventory_daily_snapshot
                WHERE snapshot_date = ?
                LIMIT 1
                """,
                (snapshot_day,),
            ).fetchone()
        finally:
            conn.close()

        if row is not None:
            return False

        self.capture_inventory_daily_snapshot(snapshot_day)
        return True

    def _range_metrics(self, store_scope: str = ALL_STORES) -> dict:
        store_code = self._store_code(store_scope)
        today_date = self._today()
        today = self._date_text(today_date)
        yesterday = self._date_text(today_date - timedelta(days=1))
        week_start = self._date_text(self._rolling_7_start())
        today_orders = self._order_metrics(today, today, store_code)
        yesterday_orders = self._order_metrics(yesterday, yesterday, store_code)
        week_orders = self._order_metrics(week_start, today, store_code)
        week_ads = self._ad_metrics(week_start, today, store_code)
        inventory = self._inventory_metrics(store_code)
        movement_start = self._date_text(today_date - timedelta(days=13))
        movement = self._moving_sku_metrics(movement_start, today, store_code)
        week_tacos = week_ads["ad_spend"] / week_orders["gmv"] if week_orders["gmv"] > 0 else None
        week_ad_sales_ratio = week_ads["ad_sales"] / week_orders["gmv"] if week_orders["gmv"] > 0 else None
        store_count = len(self._load_stores()) if not store_code else 1
        inventory["sku_count"] = movement["active_sku_count"] or inventory.get("sku_count", 0)
        inventory["moving_sku_count"] = movement["moving_sku_count"]
        inventory["sku_movement_rate"] = movement["moving_rate"]
        inventory["moving_sku_count_14d"] = movement["moving_sku_count"]
        inventory["sku_movement_rate_14d"] = movement["moving_rate"]
        return {
            "store": self.ALL_STORES if not store_code else store_code,
            "today_orders": today_orders["order_count"],
            "week_orders": week_orders["order_count"],
            "today_gmv": today_orders["gmv"],
            "yesterday_gmv": yesterday_orders["gmv"],
            "week_gmv": week_orders["gmv"],
            "week_ad_spend": week_ads["ad_spend"],
            "week_ad_sales": week_ads["ad_sales"],
            "week_ad_dependency_rate": self._safe_round(week_ad_sales_ratio, 4),
            "week_ad_sales_ratio": self._safe_round(week_ad_sales_ratio, 4),
            "week_tacos": self._safe_round(week_tacos, 4),
            "week_profit": week_orders["profit"],
            "store_count": store_count,
            **inventory,
        }

    def get_dashboard_summary(self, store_scope: str = ALL_STORES) -> dict:
        return self._range_metrics(store_scope)

    def get_dashboard_trends(self, store_scope: str = ALL_STORES, days: int = 14) -> list[dict]:
        store_code = self._store_code(store_scope)
        end_day = self._today()
        start_day = end_day - timedelta(days=max(1, days) - 1)
        start_text = self._date_text(start_day)
        end_text = self._date_text(end_day)
        conn = get_connection()
        try:
            self._register_sql_functions(conn)
            cursor = conn.cursor()
            cancelled = self._cancelled_sql("o")
            profit_sql = self._line_profit_sql("o", "i", "s")
            sql = f"""
                SELECT stored_est_date(o.payment_time) AS day,
                       COUNT(DISTINCT o.platform_order_id) AS orders,
                       COALESCE(SUM(COALESCE(i.quantity, 0)), 0) AS units,
                       COALESCE(SUM(COALESCE(i.item_amount, 0)), 0) AS gmv,
                       COALESCE(SUM({profit_sql}), 0) AS product_profit,
                       COUNT(DISTINCT CASE
                           WHEN COALESCE(i.quantity, 0) > 0 AND TRIM(COALESCE(i.sku, '')) <> ''
                           THEN TRIM(COALESCE(i.sku, ''))
                       END) AS moving_sku_count
                FROM orders o
                LEFT JOIN order_items i
                    ON o.store_code = i.store_code
                   AND o.platform_order_id = i.platform_order_id
                LEFT JOIN sku_master s
                    ON i.sku = s.sku
                WHERE NOT ({cancelled})
                  AND stored_est_date(o.payment_time) BETWEEN ? AND ?
            """
            params = [start_text, end_text]
            if store_code:
                sql += " AND o.store_code = ?"
                params.append(store_code)
            sql += " GROUP BY day"
            order_rows = {
                str(row["day"] or ""): dict(row)
                for row in cursor.execute(sql, tuple(params)).fetchall()
                if str(row["day"] or "")
            }

            ad_sql = AdService._deduped_ad_data_cte() + """
                SELECT stored_est_date(report_date) AS day,
                       COALESCE(SUM(COALESCE(ad_spend, 0)), 0) AS ad_spend,
                       COALESCE(SUM(COALESCE(ad_sales, 0)), 0) AS ad_sales
                FROM latest_ad_data
                WHERE 1 = 1
                  AND stored_est_date(report_date) BETWEEN ? AND ?
            """
            ad_params = [start_text, end_text]
            if store_code:
                ad_sql += " AND store_code = ?"
                ad_params.append(store_code)
            ad_sql += " GROUP BY day"
            ad_rows = {
                str(row["day"] or ""): dict(row)
                for row in cursor.execute(ad_sql, tuple(ad_params)).fetchall()
                if str(row["day"] or "")
            }
        finally:
            conn.close()
        trends = []
        for offset in range(days):
            current = start_day + timedelta(days=offset)
            key = self._date_text(current)
            row = order_rows.get(key, {})
            ad_row = ad_rows.get(key, {})
            gmv = self._safe_round(row.get("gmv"), 2) or 0.0
            ad_spend = self._safe_round(ad_row.get("ad_spend"), 2) or 0.0
            # This profit already includes allocated ad_cost on each order line.
            profit = self._safe_float(row.get("product_profit"))
            tacos = ad_spend / gmv if gmv > 0 else None
            trends.append({
                "date": key,
                "orders": self._safe_int(row.get("orders")),
                "units": self._safe_round(row.get("units"), 2) or 0.0,
                "gmv": gmv,
                "ad_spend": ad_spend,
                "ad_sales": self._safe_round(ad_row.get("ad_sales"), 2) or 0.0,
                "tacos": self._safe_round(tacos, 4),
                "profit": self._safe_round(profit, 2) or 0.0,
                "moving_sku_count": self._safe_int(row.get("moving_sku_count")),
            })
        return trends

    def _aggregate_chart_series_by_week(self, rows: list[dict]) -> list[dict]:
        buckets: dict[str, dict] = {}
        for row in rows:
            date_text = str(row.get("date", "") or "")
            try:
                day = datetime.strptime(date_text[:10], "%Y-%m-%d").date()
            except Exception:
                continue
            week_start = day - timedelta(days=day.weekday())
            week_key = self._date_text(week_start)
            bucket = buckets.setdefault(
                week_key,
                {
                    "date": week_key,
                    "orders": 0,
                    "units": 0.0,
                    "gmv": 0.0,
                    "ad_spend": 0.0,
                    "ad_sales": 0.0,
                    "profit": 0.0,
                    "moving_sku_count": 0,
                },
            )
            for field in ("orders", "units", "gmv", "ad_spend", "ad_sales", "profit"):
                bucket[field] += self._safe_float(row.get(field))
            bucket["moving_sku_count"] = max(
                self._safe_int(bucket.get("moving_sku_count")),
                self._safe_int(row.get("moving_sku_count")),
            )

        weekly_rows = []
        for week_key in sorted(buckets):
            bucket = buckets[week_key]
            gmv = self._safe_float(bucket.get("gmv"))
            ad_spend = self._safe_float(bucket.get("ad_spend"))
            bucket["orders"] = self._safe_int(bucket.get("orders"))
            for field in ("units", "gmv", "ad_spend", "ad_sales", "profit"):
                bucket[field] = self._safe_round(bucket.get(field), 2) or 0.0
            bucket["tacos"] = self._safe_round(ad_spend / gmv, 4) if gmv > 0 else None
            weekly_rows.append(bucket)
        return weekly_rows

    def get_chart_series(self, chart_key: str, store_scope: str = ALL_STORES, days: int = 14) -> list[dict]:
        key = str(chart_key or "").strip()
        if key in {"gmv", "orders", "units", "ad_spend", "tacos", "profit"}:
            rows = self.get_dashboard_trends(store_scope=store_scope, days=days)
            return self._aggregate_chart_series_by_week(rows) if days >= 45 else rows
        if key in {"available_inventory", "inbound_inventory"}:
            # Inventory is currently a point-in-time table, not a historical snapshot table.
            # Return no series rather than fabricating a trend.
            return []
        return []

    def get_daily_metrics(self, store_scope: str = ALL_STORES, days: int = 14) -> list[dict]:
        try:
            self.ensure_inventory_snapshot_for_today()
        except Exception:
            pass
        trends = self.get_dashboard_trends(store_scope=store_scope, days=days)
        store_code = self._store_code(store_scope)
        inventory = self._inventory_metrics(store_code)
        active_sku_count = self._safe_int(self._moving_sku_metrics(
            self._date_text(self._today() - timedelta(days=max(1, days) - 1)),
            self._date_text(self._today()),
            store_code,
        ).get("active_sku_count"))
        snapshot_metrics = self._load_inventory_snapshot_metrics(store_code, days)
        rows = []
        for row in trends:
            day = str(row.get("date", "") or "")
            gmv = self._safe_float(row.get("gmv"))
            ad_spend = self._safe_float(row.get("ad_spend"))
            orders = self._safe_int(row.get("orders"))
            snapshot = snapshot_metrics.get(day, {})
            denominator = active_sku_count or self._safe_int(snapshot.get("active_sku_count")) or self._safe_int(inventory.get("sku_count"))
            moving_sku_count = self._safe_int(row.get("moving_sku_count"))
            rows.append({
                "date": day,
                "orders": orders,
                "units": self._safe_round(row.get("units"), 2) or 0.0,
                "gmv": self._safe_round(gmv, 2) or 0.0,
                "aov": self._safe_round(gmv / orders, 2) if orders > 0 else None,
                "customer_unit_price": self._safe_round(gmv / self._safe_float(row.get("units")), 2) if self._safe_float(row.get("units")) > 0 else None,
                "ad_spend": self._safe_round(ad_spend, 2) or 0.0,
                "ad_sales": self._safe_round(row.get("ad_sales"), 2) or 0.0,
                "tacos": self._safe_round(ad_spend / gmv, 4) if gmv > 0 else None,
                "ad_dependency_rate": self._safe_round(self._safe_float(row.get("ad_sales")) / gmv, 4) if gmv > 0 else None,
                "moving_sku_count": moving_sku_count,
                "moving_rate": self._safe_round(moving_sku_count / denominator, 4) if denominator > 0 else None,
                "oos_risk_sku_count": self._safe_int(snapshot.get("oos_risk_sku_count")) if snapshot else self._safe_int(inventory.get("oos_risk_sku_count")),
                "high_stock_sku_count": self._safe_int(snapshot.get("high_stock_sku_count")) if snapshot else self._safe_int(inventory.get("high_stock_sku_count")),
            })
        return sorted(rows, key=lambda item: str(item.get("date", "")), reverse=True)

    def get_dashboard_table_rows(self, store_scope: str = ALL_STORES) -> list[dict]:
        now_text = self._local_datetime_text()
        if self._store_code(store_scope):
            row = self._range_metrics(store_scope)
            store_map = {store["store_code"]: store.get("store_name") or store["store_code"] for store in self._load_stores()}
            row["store"] = store_map.get(store_scope, store_scope)
            row["last_updated_time"] = now_text
            return [row]
        rows = []
        for store in self._load_stores():
            store_code = str(store.get("store_code", "") or "")
            if not store_code:
                continue
            row = self._range_metrics(store_code)
            row["store"] = str(store.get("store_name", "") or store_code)
            row["last_updated_time"] = now_text
            rows.append(row)
        return rows

    def get_dashboard_payload(self, store_scope: str = ALL_STORES) -> dict:
        try:
            return {
                "store_options": self.get_store_options(),
                "metric_options": self.get_available_metric_options(),
                "chart_options": self.get_available_chart_options(),
                "summary": self.get_dashboard_summary(store_scope),
                "trends": self.get_dashboard_trends(store_scope=store_scope, days=14),
                "table_rows": self.get_dashboard_table_rows(store_scope),
                "daily_metrics": self.get_daily_metrics(store_scope=store_scope, days=14),
                "generated_at": self._local_datetime_text(),
                "error": "",
            }
        except Exception as exc:
            return {
                "store_options": [{"label": self.ALL_STORES, "value": self.ALL_STORES}],
                "metric_options": self.get_available_metric_options(),
                "chart_options": self.get_available_chart_options(),
                "summary": {},
                "trends": [],
                "table_rows": [],
                "daily_metrics": [],
                "generated_at": self._local_datetime_text(),
                "error": str(exc),
            }
