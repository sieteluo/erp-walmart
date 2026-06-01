from datetime import datetime

import pandas as pd

from app.models.db import get_connection
from app.services.fulfillment_cost_helper import FulfillmentCostHelper
from app.ui.display_name_map import field_label
from app.utils.export_filename import build_spreadsheet_path
from app.utils.recipient_info import build_recipient_info
from app.utils.search_helper import build_multi_like_clause
from config.settings import EXPORT_DIR


class ExportService:
    ORDER_HEADER_MAP_ZH = {}
    INVENTORY_HEADER_MAP_ZH = {}
    SKU_HEADER_MAP_ZH = {}


    @staticmethod
    def _normalize_identifier(value) -> str:
        text = str(value or "").strip()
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
    def _auto_fit_columns(ws, column_widths: dict[str, int]) -> None:
        for col_letter, width in column_widths.items():
            ws.column_dimensions[col_letter].width = width

    @staticmethod
    def _normalize_header_language(header_language: str) -> str:
        language = str(header_language or "en").strip().lower()
        return "zh" if language in {"zh", "cn", "zh_cn", "zh-cn"} else "en"

    @staticmethod
    def _blank_if_none(value):
        return "" if value is None else value

    @staticmethod
    def _safe_float(value) -> float:
        try:
            if value in ("", None):
                return 0.0
            return float(str(value).strip().replace(",", ""))
        except Exception:
            return 0.0

    @classmethod
    def _net_profit_usd_from_row(cls, row: dict) -> float:
        exchange_rate = cls._safe_float(row.get("exchange_rate")) or 6.6
        return round(cls._safe_float(row.get("net_profit_rmb")) / exchange_rate, 2)

    @staticmethod
    def _sku_count(rows) -> int:
        if isinstance(rows, pd.DataFrame):
            if "sku" not in rows.columns:
                return 0
            values = rows["sku"].tolist()
        else:
            values = [row.get("sku", "") for row in rows]
        return len({str(value).strip() for value in values if str(value or "").strip()})

    @staticmethod
    def _business_date_from_filter(start_date: str = "", end_date: str = ""):
        date_text = str(end_date or start_date or "").strip()
        return date_text or datetime.now()

    @staticmethod
    def _table_columns(conn, table_name: str) -> set[str]:
        cursor = conn.cursor()
        cursor.execute(f"PRAGMA table_info({table_name})")
        return {str(row[1]) for row in cursor.fetchall()}

    @staticmethod
    def _optional_order_expr(order_columns: set[str], candidates: list[str], alias: str) -> str:
        for column in candidates:
            if column in order_columns:
                return f"o.{column} AS {alias}"
        return f"'' AS {alias}"

    @classmethod
    def _recipient_select_sql(cls, order_columns: set[str]) -> list[str]:
        return [
            cls._optional_order_expr(order_columns, ["recipient_phone", "customer_phone", "phone", "buyer_phone"], "recipient_phone"),
            cls._optional_order_expr(order_columns, ["address1", "address_1", "shipping_address1", "ship_address1"], "address1"),
            cls._optional_order_expr(order_columns, ["address2", "address_2", "shipping_address2", "ship_address2"], "address2"),
            cls._optional_order_expr(order_columns, ["city", "shipping_city", "ship_city"], "city"),
            cls._optional_order_expr(order_columns, ["state", "province", "shipping_state", "ship_state"], "state"),
            cls._optional_order_expr(order_columns, ["postal_code", "zip_code", "postcode", "shipping_postal_code"], "postal_code"),
            cls._optional_order_expr(order_columns, ["country", "shipping_country", "ship_country"], "country"),
        ]

    @classmethod
    def _recipient_search_fields(cls, order_columns: set[str]) -> list[str]:
        fields = ["o.customer_name"]
        for candidates in (
            ["recipient_phone", "customer_phone", "phone", "buyer_phone"],
            ["address1", "address_1", "shipping_address1", "ship_address1"],
            ["address2", "address_2", "shipping_address2", "ship_address2"],
            ["city", "shipping_city", "ship_city"],
            ["state", "province", "shipping_state", "ship_state"],
            ["postal_code", "zip_code", "postcode", "shipping_postal_code"],
            ["country", "shipping_country", "ship_country"],
        ):
            for column in candidates:
                if column in order_columns:
                    fields.append(f"o.{column}")
                    break
        return fields

    def _apply_header_language(
        self,
        df: pd.DataFrame,
        header_map_zh: dict[str, str],
        header_language: str,
    ) -> pd.DataFrame:
        language = self._normalize_header_language(header_language)
        if language == "zh":
            return df.rename(columns={column: field_label(str(column), str(column)) for column in df.columns})
        return df

    def export_standard_orders(
        self,
        store_code: str = "",
        keyword: str = "",
        start_date: str = "",
        end_date: str = "",
        header_language: str = "zh",
    ) -> str:
        conn = get_connection()
        try:
            order_columns = self._table_columns(conn, "orders")
            recipient_select_sql = ",\n                    ".join(self._recipient_select_sql(order_columns))
            cancelled_sql = """
                (
                    INSTR(COALESCE(o.order_status, ''), '取消') > 0
                    OR LOWER(COALESCE(o.order_status, '')) LIKE '%cancelled%'
                    OR LOWER(COALESCE(o.order_status, '')) LIKE '%canceled%'
                )
            """
            line_total_cost_sql = FulfillmentCostHelper.line_total_cost_sql("o", "i", "s")
            unit_total_cost_sql = FulfillmentCostHelper.display_unit_total_cost_sql("o", "i", "s")
            estimated_profit_sql = FulfillmentCostHelper.estimated_profit_usd_sql(cancelled_sql, "o", "i", "s")
            sql = f"""
                SELECT
                    o.store_name AS store_name,
                    o.order_type AS order_type,
                    o.payment_time AS payment_time,
                    o.ship_deadline AS ship_deadline,
                    o.ship_time AS ship_time,
                    o.platform_order_id AS platform_order_id,
                    o.purchase_order_id AS purchase_order_id,
                    o.customer_name AS customer_name,
                    {recipient_select_sql},
                    i.sku AS sku,
                    COALESCE(s.product_name_cn, s.product_name_en, s.product_name, i.product_name) AS product_name,
                    s.product_id AS product_id,
                    i.line_no AS line_no,
                    ROUND(COALESCE(i.unit_price, 0), 2) AS unit_price,
                    ROUND(COALESCE(i.quantity, 0), 2) AS quantity,
                    ROUND(COALESCE(i.item_amount, 0), 2) AS item_amount,
                    o.shipping_method AS shipping_method,
                    i.tracking_number AS tracking_number,
                    ROUND(COALESCE(o.order_total_amount, 0), 2) AS order_total_amount,
                    ROUND(COALESCE(o.seller_tail_shipping_usd, 0), 2) AS seller_tail_shipping_usd,
                    ROUND(COALESCE(s.product_cost_usd, 0), 2) AS product_cost_usd,
                    ROUND(COALESCE(s.wfs_fee_usd, 0), 2) AS wfs_fee_usd,
                    ROUND(({unit_total_cost_sql}), 2) AS total_cost_usd,
                    ROUND(({estimated_profit_sql}), 2) AS estimated_gross_profit_usd,
                    ROUND(
                        CASE
                            WHEN COALESCE(i.item_amount, 0) = 0 THEN 0
                            ELSE (({estimated_profit_sql})) / COALESCE(i.item_amount, 0)
                        END,
                        4
                    ) AS estimated_gross_margin,
                    ROUND(
                        CASE
                            WHEN ({line_total_cost_sql}) > 0 THEN
                                ({estimated_profit_sql})
                            ELSE COALESCE(s.net_profit_rmb, 0) * COALESCE(i.quantity, 0) / COALESCE(NULLIF(s.exchange_rate, 0), 7)
                        END,
                        2
                    ) AS net_profit_usd
                FROM orders o
                LEFT JOIN order_items i
                    ON o.store_code = i.store_code
                   AND o.platform_order_id = i.platform_order_id
                LEFT JOIN sku_master s
                    ON i.sku = s.sku
                WHERE 1 = 1
            """
            params = []

            if store_code:
                sql += " AND o.store_code = ?"
                params.append(store_code)

            if keyword.strip():
                clause = build_multi_like_clause(
                    [
                        "o.platform_order_id",
                        "o.purchase_order_id",
                        *self._recipient_search_fields(order_columns),
                        "i.sku",
                        "i.product_name",
                        "s.product_name",
                        "s.product_name_cn",
                        "s.product_name_en",
                        "s.product_id",
                    ],
                    keyword,
                    params,
                )
                if clause:
                    sql += f" AND {clause}"

            if start_date.strip():
                sql += " AND o.payment_time >= ?"
                params.append(f"{start_date.strip()} 00:00:00")

            if end_date.strip():
                sql += " AND o.payment_time <= ?"
                params.append(f"{end_date.strip()} 23:59:59")

            sql += """
                ORDER BY
                    o.store_name ASC,
                    o.payment_time DESC,
                    o.platform_order_id DESC,
                    i.id ASC
            """

            df = pd.read_sql_query(sql, conn, params=params)
            df["product_id"] = df["product_id"].map(self._normalize_identifier)
            recipient_info = df.apply(lambda row: build_recipient_info(row.to_dict()), axis=1)
            insert_at = df.columns.get_loc("customer_name") + 1 if "customer_name" in df.columns else len(df.columns)
            df.insert(insert_at, "recipient_info", recipient_info)
            df = self._apply_header_language(df, self.ORDER_HEADER_MAP_ZH, header_language)

            output_path = build_spreadsheet_path(
                EXPORT_DIR,
                "standard_orders",
                self._business_date_from_filter(start_date, end_date),
                self._sku_count(df),
            )

            with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
                df.to_excel(writer, index=False, sheet_name="standard_orders")
                ws = writer.sheets["standard_orders"]
                column_widths = {
                    "A": 18, "B": 14, "C": 20, "D": 20, "E": 20, "F": 20, "G": 20,
                    "H": 18, "I": 30, "J": 16, "K": 16, "L": 12, "M": 10, "N": 14,
                    "O": 16, "P": 24, "Q": 14, "R": 14, "S": 14, "T": 18, "U": 14, "V": 14,
                }
                self._auto_fit_columns(ws, column_widths)

            return str(output_path)
        finally:
            conn.close()

    def export_inventory_warning_skus(
        self,
        rows: list[dict],
        store_code: str = "",
        sales_group: str = "",
        keyword: str = "",
        header_language: str = "zh",
    ) -> str:
        export_rows = []
        for row in rows:
            export_rows.append(
                {
                    "store_name": row.get("store_name", ""),
                      "sku": row.get("sku", ""),
                      "item_id": self._normalize_identifier(row.get("item_id", "")),
                      "product_name_cn": row.get("product_name_cn", ""),
                      "sales_units_7d": row.get("sales_units_7d", 0),
                      "daily_units_7d": row.get("daily_units_7d", 0),
                      "available_units": row.get("available_units", 0),
                      "reserved_units": row.get("reserved_units", 0),
                      "inbound_units": row.get("inbound_units", 0),
                      "local_available_qty": row.get("local_available_qty", 0),
                      "overseas_warehouse_qty": row.get("overseas_warehouse_qty", 0),
                      "first_leg_inbound_qty": row.get("first_leg_inbound_qty", 0),
                      "total_inbound_qty": row.get("total_inbound_qty", 0),
                      "available_days": self._blank_if_none(row.get("available_days")),
                      "total_cover_days": self._blank_if_none(row.get("total_cover_days")),
                      "nearest_arrival_date": row.get("nearest_arrival_date", ""),
                      "final_arrival_date": row.get("final_arrival_date", ""),
                      "tacos": self._blank_if_none(row.get("tacos")),
                      "unit_profit_usd": row.get("unit_profit_usd", 0),
                      "listing_quality": row.get("listing_quality", 0),
                      "movement_group": row.get("movement_group", ""),
                      "inventory_turnover_days": self._blank_if_none(row.get("inventory_turnover_days")),
                      "production_cycle_days": row.get("production_cycle_days", 0),
                      "shipping_lead_days": row.get("shipping_lead_days", 0),
                      "arrival_warning": row.get("arrival_warning", ""),
                      "risk_level": row.get("risk_level", ""),
                      "product_group": row.get("product_group", ""),
                      "launch_date": row.get("launch_date", ""),
                      "remark": row.get("remark", ""),
                      "sales_units_30d": row.get("sales_units_30d", 0),
                      "sales_amount_30d": row.get("sales_amount_30d", 0),
                }
            )

        df = pd.DataFrame(export_rows)
        df = self._apply_header_language(df, self.INVENTORY_HEADER_MAP_ZH, header_language)

        output_path = build_spreadsheet_path(EXPORT_DIR, "inventory_report", datetime.now(), self._sku_count(export_rows))

        with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="inventory_warning")
            ws = writer.sheets["inventory_warning"]
            column_widths = {
                "A": 18, "B": 18, "C": 16, "D": 34, "E": 12, "F": 12, "G": 12,
                "H": 10, "I": 10, "J": 12, "K": 12, "L": 12, "M": 12, "N": 12,
                "O": 14, "P": 10, "Q": 10, "R": 12, "S": 20, "T": 12,
            }
            self._auto_fit_columns(ws, column_widths)

        return str(output_path)

    def export_inventory_rows(
        self,
        rows: list[dict],
        store_code: str = "",
        sales_group: str = "",
        keyword: str = "",
        header_language: str = "zh",
    ) -> str:
        export_rows = []
        for row in rows:
            export_rows.append(
                {
                    "store_name": row.get("store_name", ""),
                      "sku": row.get("sku", ""),
                      "item_id": self._normalize_identifier(row.get("item_id", "")),
                      "product_name_cn": row.get("product_name_cn", ""),
                      "sales_units_7d": row.get("sales_units_7d", 0),
                      "daily_units_7d": row.get("daily_units_7d", 0),
                      "available_units": row.get("available_units", 0),
                      "reserved_units": row.get("reserved_units", 0),
                      "inbound_units": row.get("inbound_units", 0),
                      "local_available_qty": row.get("local_available_qty", 0),
                      "overseas_warehouse_qty": row.get("overseas_warehouse_qty", 0),
                      "first_leg_inbound_qty": row.get("first_leg_inbound_qty", 0),
                      "total_inbound_qty": row.get("total_inbound_qty", 0),
                      "available_days": self._blank_if_none(row.get("available_days")),
                      "total_cover_days": self._blank_if_none(row.get("total_cover_days")),
                      "nearest_arrival_date": row.get("nearest_arrival_date", ""),
                      "final_arrival_date": row.get("final_arrival_date", ""),
                      "tacos": self._blank_if_none(row.get("tacos")),
                      "unit_profit_usd": row.get("unit_profit_usd", 0),
                      "listing_quality": row.get("listing_quality", 0),
                      "movement_group": row.get("movement_group", ""),
                      "inventory_turnover_days": self._blank_if_none(row.get("inventory_turnover_days")),
                      "production_cycle_days": row.get("production_cycle_days", 0),
                      "shipping_lead_days": row.get("shipping_lead_days", 0),
                      "arrival_warning": row.get("arrival_warning", ""),
                      "risk_level": row.get("risk_level", ""),
                      "product_group": row.get("product_group", ""),
                      "launch_date": row.get("launch_date", ""),
                      "remark": row.get("remark", ""),
                      "sales_units_30d": row.get("sales_units_30d", 0),
                      "sales_amount_30d": row.get("sales_amount_30d", 0),
                }
            )

        df = pd.DataFrame(export_rows)
        df = self._apply_header_language(df, self.INVENTORY_HEADER_MAP_ZH, header_language)

        output_path = build_spreadsheet_path(EXPORT_DIR, "inventory_report", datetime.now(), self._sku_count(export_rows))

        with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="inventory_filtered")
            ws = writer.sheets["inventory_filtered"]
            column_widths = {
                "A": 18, "B": 18, "C": 16, "D": 34, "E": 12, "F": 12, "G": 12,
                "H": 10, "I": 10, "J": 12, "K": 12, "L": 12, "M": 12, "N": 12,
                "O": 14, "P": 10, "Q": 10, "R": 12, "S": 20, "T": 12,
            }
            self._auto_fit_columns(ws, column_widths)

        return str(output_path)

    def export_sku_master(
        self,
        keyword: str = "",
        active_only: bool = False,
        header_language: str = "zh",
    ) -> str:
        conn = get_connection()
        try:
            sql = """
                SELECT
                    COALESCE(sm.store, '') AS store,
                    sm.sku AS sku,
                    COALESCE(sm.parent_sku, '') AS parent_sku,
                    sm.product_id AS product_id,
                    COALESCE(sm.warehouse_code, '') AS warehouse_code,
                    COALESCE(sm.primary_category_path, '') AS primary_category_path,
                    COALESCE(sm.product_name_en, '') AS product_name_en,
                    COALESCE(sm.product_name_cn, '') AS product_name_cn,
                    COALESCE(sm.product_group, '') AS product_group,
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
                    ROUND(COALESCE(sm.exchange_rate, 0), 4) AS exchange_rate,
                    ROUND(COALESCE(sm.sale_price_usd, 0), 2) AS sale_price_usd,
                    sm.volume AS volume,
                    ROUND(COALESCE(sm.weight_kg, 0), 4) AS weight_kg,
                    ROUND(COALESCE(sm.product_cost_rmb, 0), 2) AS product_cost_rmb,
                    ROUND(COALESCE(sm.product_cost_usd, 0), 2) AS product_cost_usd,
                    ROUND(COALESCE(sm.first_leg_usd, 0), 2) AS first_leg_usd,
                    ROUND(COALESCE(sm.platform_commission_rate, 0), 4) AS platform_commission_rate,
                    ROUND(COALESCE(sm.monthly_storage_usd, 0), 2) AS monthly_storage_usd,
                    ROUND(COALESCE(sm.transaction_fee_usd, 0), 2) AS transaction_fee_usd,
                    ROUND(COALESCE(sm.base_cost_usd, 0), 2) AS base_cost_usd,
                    ROUND(COALESCE(sm.wfs_fee_usd, 0), 2) AS wfs_fee_usd,
                    ROUND(COALESCE(sm.seller_tail_shipping_usd, 0), 2) AS seller_tail_shipping_usd,
                    ROUND(COALESCE(sm.wfs_total_cost_usd, COALESCE(sm.total_cost_usd, 0)), 2) AS wfs_total_cost_usd,
                    ROUND(COALESCE(sm.seller_total_cost_usd, 0), 2) AS seller_total_cost_usd,
                    ROUND(COALESCE(sm.tax_usd, 0), 2) AS tax_usd,
                    ROUND(COALESCE(sm.total_cost_usd, 0), 2) AS total_cost_usd,
                    ROUND(COALESCE(sm.gross_profit_usd, 0), 2) AS gross_profit_usd,
                    COALESCE(sm.offer_start_date, '') AS offer_start_date,
                    COALESCE(sm.reviews_count, 0) AS reviews_count,
                    ROUND(COALESCE(sm.average_rating, 0), 2) AS average_rating,
                    COALESCE(sm.primary_image_url, '') AS primary_image_url,
                    COALESCE(sm.item_page_url, '') AS item_page_url,
                    ROUND(COALESCE(sm.platform_gross_margin, 0), 4) AS platform_gross_margin,
                    ROUND(COALESCE(sm.gross_profit_rmb, 0), 2) AS gross_profit_rmb,
                    ROUND(COALESCE(sm.ad_rate, 0), 4) AS ad_rate,
                    ROUND(COALESCE(sm.return_rate, 0), 4) AS return_rate,
                    ROUND(COALESCE(sm.net_margin, 0), 4) AS net_margin,
                    ROUND(COALESCE(sm.net_profit_rmb, 0) / COALESCE(NULLIF(sm.exchange_rate, 0), 7), 2) AS net_profit_usd,
                    CASE WHEN COALESCE(sm.is_active, 1) = 1 THEN 'Active' ELSE 'Inactive' END AS is_active_text,
                    sm.updated_at AS updated_at
                FROM sku_master sm
                WHERE 1 = 1
            """
            params = []

            if active_only:
                sql += " AND COALESCE(sm.is_active, 1) = 1"

            if keyword.strip():
                clause = build_multi_like_clause(
                    [
                        "sm.sku",
                        "sm.product_id",
                        "COALESCE(sm.warehouse_code, '')",
                        "COALESCE(sm.product_name, '')",
                        "COALESCE(sm.product_name_en, '')",
                        "COALESCE(sm.product_name_cn, '')",
                        "COALESCE(sm.product_group, '')",
                    ],
                    keyword,
                    params,
                )
                if clause:
                    sql += f" AND {clause}"

            sql += " ORDER BY COALESCE(sm.updated_at, '') DESC, sm.sku ASC"

            df = pd.read_sql_query(sql, conn, params=params)
            df["product_id"] = df["product_id"].map(self._normalize_identifier)
            df = self._apply_header_language(df, self.SKU_HEADER_MAP_ZH, header_language)

            output_path = build_spreadsheet_path(EXPORT_DIR, "sku_analysis", datetime.now(), self._sku_count(df))

            with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
                df.to_excel(writer, index=False, sheet_name="sku_master")
                ws = writer.sheets["sku_master"]
                ws.freeze_panes = "A2"
                ws.auto_filter.ref = ws.dimensions
                column_widths = {
                    "A": 16, "B": 18, "C": 18, "D": 16, "E": 18, "F": 34, "G": 24,
                    "H": 24, "I": 18, "J": 18, "K": 18, "L": 10, "M": 12, "N": 14,
                    "O": 12, "P": 14, "Q": 14, "R": 12, "S": 14, "T": 14, "U": 12,
                    "V": 12, "W": 10, "X": 12, "Y": 12, "Z": 12, "AA": 12, "AB": 12,
                    "AC": 12, "AD": 18, "AE": 12, "AF": 44, "AG": 52, "AH": 12,
                    "AI": 12, "AJ": 20, "AK": 20,
                }
                self._auto_fit_columns(ws, column_widths)

            return str(output_path)
        finally:
            conn.close()

    def export_sku_rows(
        self,
        rows: list[dict],
        header_language: str = "zh",
    ) -> str:
        export_rows = []
        for row in rows:
            export_rows.append(
                {
                    "store": row.get("store", ""),
                    "sku": row.get("sku", ""),
                    "parent_sku": row.get("parent_sku", ""),
                    "product_id": self._normalize_identifier(row.get("product_id", "")),
                    "warehouse_code": row.get("warehouse_code", ""),
                    "primary_category_path": row.get("primary_category_path", ""),
                    "product_name_en": row.get("product_name_en", ""),
                    "product_name_cn": row.get("product_name_cn", ""),
                    "product_group": row.get("product_group", ""),
                    "total_available_qty": row.get("total_available_qty", 0),
                    "total_inbound_units": row.get("total_inbound_units", 0),
                    "listing_quality_score": row.get("listing_quality_score", 0),
                    "listing_quality_updated_at": row.get("listing_quality_updated_at", ""),
                    "latest_order_id": row.get("latest_order_id", ""),
                    "latest_order_time": row.get("latest_order_time", ""),
                    "sale_price_usd": row.get("sale_price_usd", 0),
                    "product_cost_usd": row.get("product_cost_usd", 0),
                    "base_cost_usd": row.get("base_cost_usd", 0),
                    "seller_tail_shipping_usd": row.get("seller_tail_shipping_usd", 0),
                    "wfs_total_cost_usd": row.get("wfs_total_cost_usd", 0),
                    "seller_total_cost_usd": row.get("seller_total_cost_usd", 0),
                    "total_cost_usd": row.get("total_cost_usd", 0),
                    "gross_profit_usd": row.get("gross_profit_usd", 0),
                    "offer_start_date": row.get("offer_start_date", ""),
                    "reviews_count": row.get("reviews_count", 0),
                    "average_rating": row.get("average_rating", 0),
                    "primary_image_url": row.get("primary_image_url", ""),
                    "item_page_url": row.get("item_page_url", ""),
                    "platform_gross_margin": row.get("platform_gross_margin", 0),
                    "net_profit_usd": self._net_profit_usd_from_row(row),
                    "is_active_text": "Active" if int(row.get("is_active", 1) or 1) == 1 else "Inactive",
                }
            )

        df = pd.DataFrame(export_rows)
        df = self._apply_header_language(df, self.SKU_HEADER_MAP_ZH, header_language)

        output_path = build_spreadsheet_path(EXPORT_DIR, "sku_analysis", datetime.now(), self._sku_count(export_rows))

        with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="sku_filtered")
            ws = writer.sheets["sku_filtered"]
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            column_widths = {
                "A": 16, "B": 18, "C": 18, "D": 16, "E": 18, "F": 34,
                "G": 24, "H": 24, "I": 18, "J": 16, "K": 12, "L": 18,
                "M": 20, "N": 18, "O": 20, "P": 14, "Q": 14, "R": 14,
                "S": 14, "T": 12, "U": 12, "V": 12, "W": 44, "X": 52,
                "Y": 18, "Z": 14, "AA": 12, "AB": 12,
            }
            self._auto_fit_columns(ws, column_widths)

        return str(output_path)
