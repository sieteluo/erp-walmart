import sqlite3

from app.models.db import get_connection
from app.services.fulfillment_cost_helper import FulfillmentCostHelper
from app.ui.order_row_style_helper import (
    is_cancelled_order,
    is_order_overdue_without_tracking,
    is_refund_order,
    is_seller_fulfilled_without_tracking,
    is_wfs_grace_period_without_tracking,
    needs_sku_cn_name,
    needs_sku_product_cost,
    safe_float,
)
from app.utils.recipient_info import build_recipient_info
from app.utils.search_helper import build_multi_like_clause


class OrderService:
    SYSTEM_EXCEPTION_PREFIX = "[系统]"

    def __init__(self):
        pass

    @classmethod
    def _build_system_exception_reason(cls, row: dict) -> str:
        sku = str(row.get("sku", "") or "").strip()
        tracking_number = str(row.get("tracking_number", "") or "").strip()
        estimated_profit = safe_float(row.get("estimated_profit", 0))

        if needs_sku_cn_name(row):
            return f"SKU {sku} 缺中文名" if sku else "缺中文名"
        if needs_sku_product_cost(row):
            return f"SKU {sku} 缺采购成本" if sku else "缺采购成本"
        if estimated_profit < 0:
            return f"SKU {sku} 预估利润为负" if sku else "预估利润为负"
        if is_cancelled_order(row):
            return ""
        if is_seller_fulfilled_without_tracking(row):
            return "自发货缺少物流单号"
        if is_refund_order(row):
            return "退款订单"
        if is_order_overdue_without_tracking(row):
            return "超2天未上传物流单号"
        if is_wfs_grace_period_without_tracking(row):
            return ""
        if not tracking_number:
            return "缺少物流单号"
        return ""

    @classmethod
    def _strip_system_exception_remark(cls, remark: str) -> str:
        lines = [line.strip() for line in str(remark or "").splitlines() if line.strip()]
        kept_lines = [line for line in lines if not line.startswith(cls.SYSTEM_EXCEPTION_PREFIX)]
        return "\n".join(kept_lines).strip()

    @classmethod
    def _merge_exception_remark(cls, existing_remark: str, system_remark: str) -> str:
        manual_remark = cls._strip_system_exception_remark(existing_remark)
        system_text = f"{cls.SYSTEM_EXCEPTION_PREFIX}{system_remark}" if system_remark else ""
        if manual_remark and system_text:
            return f"{manual_remark}\n{system_text}"
        return manual_remark or system_text

    @classmethod
    def _sync_order_exceptions(cls, conn, rows: list[dict]) -> None:
        if not rows:
            return

        aggregated: dict[tuple[str, str], dict] = {}
        for row in rows:
            key = (str(row.get("store_code", "") or ""), str(row.get("platform_order_id", "") or ""))
            if not key[0] or not key[1]:
                continue
            reason = cls._build_system_exception_reason(row)
            entry = aggregated.setdefault(
                key,
                {
                    "reasons": [],
                    "existing_remark": str(row.get("exception_remark", "") or "").strip(),
                },
            )
            if reason and reason not in entry["reasons"]:
                entry["reasons"].append(reason)
            if not entry["existing_remark"]:
                entry["existing_remark"] = str(row.get("exception_remark", "") or "").strip()

        if not aggregated:
            return

        updates = []
        for (store_code, platform_order_id), entry in aggregated.items():
            system_remark = "；".join(entry["reasons"])
            merged_remark = cls._merge_exception_remark(entry["existing_remark"], system_remark)
            is_exception = 1 if system_remark else 0
            updates.append((is_exception, merged_remark, store_code, platform_order_id))

        remark_map = {
            (store_code, platform_order_id): (is_exception, remark)
            for is_exception, remark, store_code, platform_order_id in updates
        }
        for row in rows:
            key = (str(row.get("store_code", "") or ""), str(row.get("platform_order_id", "") or ""))
            if key in remark_map:
                row["is_exception"], row["exception_remark"] = remark_map[key]

        try:
            cursor = conn.cursor()
            cursor.executemany(
                """
                UPDATE orders
                SET is_exception = ?,
                    exception_remark = ?
                WHERE store_code = ? AND platform_order_id = ?
                """,
                updates,
            )
        except sqlite3.OperationalError:
            return

    @staticmethod
    def _cancelled_condition(order_alias: str = "o") -> str:
        return f"""
            (
                INSTR(COALESCE({order_alias}.order_status, ''), '\u53d6\u6d88') > 0
                OR LOWER(COALESCE({order_alias}.order_status, '')) LIKE '%cancelled%'
                OR LOWER(COALESCE({order_alias}.order_status, '')) LIKE '%canceled%'
            )
        """

    @classmethod
    def _estimated_profit_usd_sql(cls, order_alias: str = "o", item_alias: str = "i", sku_alias: str = "s") -> str:
        cancelled = cls._cancelled_condition(order_alias)
        return FulfillmentCostHelper.estimated_profit_usd_sql(cancelled, order_alias, item_alias, sku_alias)

    @classmethod
    def _estimated_margin_sql(cls, order_alias: str = "o", item_alias: str = "i", sku_alias: str = "s") -> str:
        estimated_profit = cls._estimated_profit_usd_sql(order_alias, item_alias, sku_alias)
        return f"""
            CASE
                WHEN COALESCE({item_alias}.item_amount, 0) = 0 THEN 0
                ELSE ({estimated_profit}) / COALESCE({item_alias}.item_amount, 0)
            END
        """

    @classmethod
    def _estimated_profit_rmb_sql(cls, order_alias: str = "o", item_alias: str = "i", sku_alias: str = "s") -> str:
        cancelled = cls._cancelled_condition(order_alias)
        return FulfillmentCostHelper.estimated_profit_rmb_sql(cancelled, order_alias, item_alias, sku_alias)

    @staticmethod
    def _normalize_product_id(value) -> str:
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
    def _table_columns(cursor, table_name: str) -> set[str]:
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

    def get_order_list(
        self,
        store_code: str = "",
        report_group: str = "",
        keyword: str = "",
        search_field: str = "",
        start_date: str = "",
        end_date: str = "",
        limit: int | None = None
    ) -> list[dict]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            order_columns = self._table_columns(cursor, "orders")
            recipient_select_sql = ",\n                    ".join(self._recipient_select_sql(order_columns))
            estimated_profit_sql = self._estimated_profit_usd_sql("o", "i", "s")
            estimated_profit_rmb_sql = self._estimated_profit_rmb_sql("o", "i", "s")
            estimated_margin_sql = self._estimated_margin_sql("o", "i", "s")
            line_total_cost_sql = FulfillmentCostHelper.line_total_cost_sql("o", "i", "s")

            sql = f"""
                SELECT
                    o.store_code,
                    o.store_name,
                    o.order_type,
                    o.payment_time,
                    o.ship_deadline,
                    o.ship_time,
                    o.platform_order_id,
                    i.sku,
                    COALESCE(s.product_group, '') AS product_group,
                    COALESCE(s.product_name_cn, s.product_name_en, s.product_name, i.product_name) AS product_name,
                    COALESCE(s.product_name_cn, '') AS product_name_cn,
                    s.product_id,
                    i.line_no,
                    ROUND(COALESCE(i.unit_price, 0), 2) AS unit_price,
                    ROUND(COALESCE(i.quantity, 0), 2) AS quantity,
                    ROUND(COALESCE(i.item_amount, 0), 2) AS item_amount,
                    o.shipping_method,
                    i.tracking_number,
                    ROUND(COALESCE(o.order_total_amount, 0), 2) AS order_total_amount,
                    ROUND(COALESCE(s.product_cost_usd, 0), 4) AS unit_product_cost_usd,
                    ROUND(COALESCE(i.quantity, 0) * COALESCE(s.product_cost_usd, 0), 2) AS product_cost_usd,
                    ROUND(({line_total_cost_sql}), 2) AS total_cost_usd,
                    ROUND(COALESCE(i.ad_cost, 0), 4) AS ad_cost,
                    ROUND(({estimated_profit_sql}), 2) AS estimated_profit,
                    ROUND(({estimated_margin_sql}), 2) AS estimated_margin,
                    ROUND(({estimated_profit_rmb_sql}), 2) AS net_profit_rmb,
                    COALESCE(o.is_exception, 0) AS is_exception,
                    COALESCE(o.exception_remark, '') AS exception_remark,
                    o.purchase_order_id,
                    o.customer_name,
                    ROUND(COALESCE(o.seller_tail_shipping_usd, 0), 2) AS seller_tail_shipping_usd,
                    {recipient_select_sql},
                    o.order_status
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

            if str(report_group or "").strip():
                sql += " AND COALESCE(s.product_group, '') = ?"
                params.append(str(report_group).strip())

            if keyword.strip():
                field_sql_map = {
                    "platform_order_id": ["o.platform_order_id"],
                    "purchase_order_id": ["o.purchase_order_id"],
                    "customer_name": ["o.customer_name"],
                    "recipient_info": self._recipient_search_fields(order_columns),
                    "sku": ["i.sku"],
                    "product_name": ["i.product_name", "s.product_name", "s.product_name_cn", "s.product_name_en"],
                    "product_group": ["COALESCE(s.product_group, '')"],
                    "line_no": ["i.line_no"],
                    "product_id": ["s.product_id"],
                    "tracking_number": ["i.tracking_number"],
                }

                if search_field in field_sql_map:
                    clause = build_multi_like_clause(field_sql_map[search_field], keyword, params)
                    if clause:
                        sql += f" AND {clause}"
                else:
                    clause = build_multi_like_clause(
                        [
                            "o.platform_order_id",
                            "o.purchase_order_id",
                            *self._recipient_search_fields(order_columns),
                            "i.sku",
                            "i.product_name",
                            "i.line_no",
                            "s.product_name",
                            "s.product_name_cn",
                            "s.product_name_en",
                            "COALESCE(s.product_group, '')",
                            "s.product_id",
                            "i.tracking_number",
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
                    o.payment_time DESC,
                    o.platform_order_id DESC,
                    i.id ASC
            """
            if limit is not None:
                sql += " LIMIT ?"
                params.append(limit)

            cursor.execute(sql, tuple(params))
            rows = [dict(row) for row in cursor.fetchall()]
            self._sync_order_exceptions(conn, rows)
            conn.commit()
            for row in rows:
                row["product_id"] = self._normalize_product_id(row.get("product_id"))
                row["recipient_info"] = build_recipient_info(row)
            return rows
        finally:
            conn.close()

    def get_order_items(self, store_code: str, platform_order_id: str) -> list[dict]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            estimated_profit_sql = self._estimated_profit_usd_sql("o", "i", "s")
            estimated_profit_rmb_sql = self._estimated_profit_rmb_sql("o", "i", "s")
            estimated_margin_sql = self._estimated_margin_sql("o", "i", "s")
            unit_total_cost_sql = FulfillmentCostHelper.display_unit_total_cost_sql("o", "i", "s")
            line_total_cost_sql = FulfillmentCostHelper.line_total_cost_sql("o", "i", "s")
            cursor.execute(
                f"""
                SELECT
                    i.*,
                    o.order_status,
                    o.order_type,
                    ROUND(COALESCE(o.order_total_amount, 0), 2) AS order_total_amount,
                    ROUND(COALESCE(o.seller_tail_shipping_usd, 0), 2) AS seller_tail_shipping_usd,
                    s.product_id,
                    COALESCE(s.product_name_cn, s.product_name_en, s.product_name, '') AS sku_product_name,
                    ROUND(COALESCE(s.product_cost_usd, 0), 2) AS product_cost_usd,
                    ROUND(COALESCE(s.wfs_fee_usd, 0), 2) AS wfs_fee_usd,
                    ROUND(({unit_total_cost_sql}), 2) AS total_cost_usd,
                    ROUND(COALESCE(i.quantity, 0) * COALESCE(s.product_cost_usd, 0), 2) AS line_product_cost_usd,
                    ROUND(({line_total_cost_sql}), 2) AS line_total_cost_usd,
                    ROUND(COALESCE(i.ad_cost, 0), 4) AS ad_cost,
                    ROUND(({estimated_profit_sql}), 2) AS dynamic_profit_usd,
                    ROUND(({estimated_margin_sql}), 2) AS dynamic_margin,
                    ROUND(({estimated_profit_rmb_sql}), 2) AS net_profit_rmb
                FROM order_items i
                INNER JOIN orders o
                    ON i.store_code = o.store_code
                   AND i.platform_order_id = o.platform_order_id
                LEFT JOIN sku_master s
                    ON i.sku = s.sku
                WHERE i.store_code = ? AND i.platform_order_id = ?
                ORDER BY i.id ASC
                """,
                (store_code, platform_order_id),
            )
            rows = [dict(row) for row in cursor.fetchall()]
            for row in rows:
                row["product_id"] = self._normalize_product_id(row.get("product_id"))
            return rows
        finally:
            conn.close()

    def get_order_detail(self, store_code: str, platform_order_id: str) -> dict | None:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            order_columns = self._table_columns(cursor, "orders")
            recipient_select_sql = ",\n                    ".join(self._recipient_select_sql(order_columns))
            cursor.execute(
                f"""
                SELECT
                    o.*,
                    ROUND(COALESCE(o.seller_tail_shipping_usd, 0), 2) AS seller_tail_shipping_usd,
                    {recipient_select_sql},
                    ROUND(COALESCE(o.order_total_amount, 0), 2) AS order_total_amount
                FROM orders o
                WHERE o.store_code = ? AND o.platform_order_id = ?
                """,
                (store_code, platform_order_id),
            )
            order = cursor.fetchone()
            if not order:
                return None

            estimated_profit_sql = self._estimated_profit_usd_sql("o", "i", "s")
            estimated_profit_rmb_sql = self._estimated_profit_rmb_sql("o", "i", "s")
            estimated_margin_sql = self._estimated_margin_sql("o", "i", "s")
            unit_total_cost_sql = FulfillmentCostHelper.display_unit_total_cost_sql("o", "i", "s")
            line_total_cost_sql = FulfillmentCostHelper.line_total_cost_sql("o", "i", "s")
            cursor.execute(
                f"""
                SELECT
                    i.*,
                    o.order_status,
                    o.order_type,
                    ROUND(COALESCE(o.order_total_amount, 0), 2) AS order_total_amount,
                    ROUND(COALESCE(o.seller_tail_shipping_usd, 0), 2) AS seller_tail_shipping_usd,
                    s.product_id,
                    COALESCE(s.product_name_cn, s.product_name_en, s.product_name, '') AS sku_product_name,
                    ROUND(COALESCE(s.product_cost_usd, 0), 2) AS product_cost_usd,
                    ROUND(COALESCE(s.wfs_fee_usd, 0), 2) AS wfs_fee_usd,
                    ROUND(({unit_total_cost_sql}), 2) AS total_cost_usd,
                    ROUND(COALESCE(i.quantity, 0) * COALESCE(s.product_cost_usd, 0), 2) AS line_product_cost_usd,
                    ROUND(({line_total_cost_sql}), 2) AS line_total_cost_usd,
                    ROUND(COALESCE(i.ad_cost, 0), 4) AS ad_cost,
                    ROUND(({estimated_profit_sql}), 2) AS dynamic_profit_usd,
                    ROUND(({estimated_margin_sql}), 2) AS dynamic_margin,
                    ROUND(({estimated_profit_rmb_sql}), 2) AS net_profit_rmb
                FROM order_items i
                INNER JOIN orders o
                    ON i.store_code = o.store_code
                   AND i.platform_order_id = o.platform_order_id
                LEFT JOIN sku_master s
                    ON i.sku = s.sku
                WHERE i.store_code = ? AND i.platform_order_id = ?
                ORDER BY i.id ASC
                """,
                (store_code, platform_order_id),
            )
            items = [dict(row) for row in cursor.fetchall()]
            for item in items:
                item["product_id"] = self._normalize_product_id(item.get("product_id"))

            order_data = dict(order)
            order_data["recipient_info"] = build_recipient_info(order_data)

            return {
                "order": order_data,
                "items": items,
            }
        finally:
            conn.close()
