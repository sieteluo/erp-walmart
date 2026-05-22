from __future__ import annotations

from datetime import date, datetime, timedelta

from app.models.db import get_connection
from app.services.ad_service import AdService
from app.services.fulfillment_cost_helper import FulfillmentCostHelper


class ReportService:
    REFUND_KEYWORDS = ("\u9000\u6b3e", "refund", "refunded", "return", "returned")
    CANCELLED_KEYWORDS = ("cancelled", "canceled", "\u53d6\u6d88")
    HIGH_SALES_GROUP = "\u9ad8\u9500\u91cf"
    MEDIUM_SALES_GROUP = "\u4e2d\u9500\u91cf"
    LOW_SALES_GROUP = "\u4f4e\u9500\u91cf"

    def __init__(self) -> None:
        self.ad_service = AdService()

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

    @staticmethod
    def _contains_refund(text: str) -> bool:
        value = str(text or "").strip().lower()
        return any(keyword in value for keyword in ReportService.REFUND_KEYWORDS)

    @staticmethod
    def _contains_cancelled(text: str) -> bool:
        value = str(text or "").strip().lower()
        return any(keyword in value for keyword in ReportService.CANCELLED_KEYWORDS)

    @staticmethod
    def _cancelled_sql(order_alias: str = "o") -> str:
        return f"""
            (
                INSTR(COALESCE({order_alias}.order_status, ''), '\u53d6\u6d88') > 0
                OR LOWER(COALESCE({order_alias}.order_status, '')) LIKE '%cancelled%'
                OR LOWER(COALESCE({order_alias}.order_status, '')) LIKE '%canceled%'
            )
        """

    @classmethod
    def _estimated_profit_usd_sql(cls, order_alias: str = "o", item_alias: str = "i", sku_alias: str = "s") -> str:
        cancelled = cls._cancelled_sql(order_alias)
        return FulfillmentCostHelper.estimated_profit_usd_sql(cancelled, order_alias, item_alias, sku_alias)

    @classmethod
    def _estimated_profit_rmb_sql(cls, order_alias: str = "o", item_alias: str = "i", sku_alias: str = "s") -> str:
        cancelled = cls._cancelled_sql(order_alias)
        return FulfillmentCostHelper.estimated_profit_rmb_sql(cancelled, order_alias, item_alias, sku_alias)

    @staticmethod
    def _build_report_title(report_type: str, start_dt: datetime, end_dt: datetime) -> str:
        start_text = start_dt.strftime("%Y-%m-%d")
        end_text = end_dt.strftime("%Y-%m-%d")
        if report_type == "daily":
            return f"\u4eca\u65e5\u65e5\u62a5\uff08{start_text}\uff09"
        if report_type == "daily_yesterday":
            return f"\u6628\u65e5\u65e5\u62a5\uff08{start_text}\uff09"
        if report_type == "weekly_current":
            return f"\u5468\u62a5\uff08{start_text} \u81f3 {end_text}\uff09"
        if report_type == "weekly_previous":
            return f"\u4e0a\u5468\u5468\u62a5\uff08{start_text} \u81f3 {end_text}\uff09"
        return f"\u6708\u62a5\uff08{start_dt.strftime('%Y-%m')}\uff09"

    @staticmethod
    def _get_report_type_label(report_type: str) -> str:
        mapping = {
            "daily": "\u4eca\u65e5\u65e5\u62a5",
            "daily_yesterday": "\u6628\u65e5\u65e5\u62a5",
            "weekly_current": "\u5468\u62a5",
            "weekly_previous": "\u4e0a\u5468\u5468\u62a5",
            "monthly_previous": "\u6708\u62a5",
        }
        return mapping.get(report_type, str(report_type))

    @staticmethod
    def _format_datetime_range(report_type: str, anchor_date: date) -> tuple[datetime, datetime]:
        if report_type == "daily":
            target_date = anchor_date
            return datetime.combine(target_date, datetime.min.time()), datetime.combine(target_date, datetime.max.time())

        if report_type == "daily_yesterday":
            target_date = anchor_date - timedelta(days=1)
            return datetime.combine(target_date, datetime.min.time()), datetime.combine(target_date, datetime.max.time())

        if report_type == "weekly_current":
            start_date = anchor_date - timedelta(days=anchor_date.weekday())
            end_date = anchor_date
            return datetime.combine(start_date, datetime.min.time()), datetime.combine(end_date, datetime.max.time())

        if report_type == "weekly_previous":
            current_week_start = anchor_date - timedelta(days=anchor_date.weekday())
            start_date = current_week_start - timedelta(days=7)
            end_date = current_week_start - timedelta(days=1)
            return datetime.combine(start_date, datetime.min.time()), datetime.combine(end_date, datetime.max.time())

        current_month_start = anchor_date.replace(day=1)
        if current_month_start.month == 1:
            start_date = current_month_start.replace(year=current_month_start.year - 1, month=12, day=1)
        else:
            start_date = current_month_start.replace(month=current_month_start.month - 1, day=1)
        if start_date.month == 12:
            next_month = start_date.replace(year=start_date.year + 1, month=1, day=1)
        else:
            next_month = start_date.replace(month=start_date.month + 1, day=1)
        end_date = next_month - timedelta(days=1)
        return datetime.combine(start_date, datetime.min.time()), datetime.combine(end_date, datetime.max.time())

    @staticmethod
    def _get_store_clause(store_code: str, alias: str = "o") -> tuple[str, list]:
        if store_code:
            return f" AND {alias}.store_code = ?", [store_code]
        return "", []

    @staticmethod
    def _get_inventory_store_clause(store_code: str) -> tuple[str, list]:
        if store_code:
            return " AND store_code = ?", [store_code]
        return "", []

    @staticmethod
    def _derive_ad_decision_counts(rows: list[dict]) -> dict:
        counts = {
            "stop_count": 0,
            "no_conversion_count": 0,
            "unmatched_ad_sku_count": 0,
            "natural_order_sku_count": 0,
        }
        for row in rows:
            ad_spend = float(row.get("total_ad_spend", 0) or 0)
            order_count = int(float(row.get("total_order_count", 0) or 0))
            matched_by = str(row.get("matched_by", "") or "").strip().lower()
            if ad_spend > 0 and order_count == 0:
                if ad_spend > 1:
                    counts["stop_count"] += 1
                else:
                    counts["no_conversion_count"] += 1
            elif ad_spend == 0 and order_count > 0:
                counts["natural_order_sku_count"] += 1
            elif ad_spend > 0 and not matched_by:
                counts["unmatched_ad_sku_count"] += 1
        return counts

    def get_report_payload(self, store_code: str, store_name: str, report_type: str, anchor_date: date) -> dict:
        report_type_label = self._get_report_type_label(report_type)
        start_dt, end_dt = self._format_datetime_range(report_type, anchor_date)
        period_start = start_dt.strftime("%Y-%m-%d")
        period_end = end_dt.strftime("%Y-%m-%d")

        conn = get_connection()
        try:
            cursor = conn.cursor()
            order_clause, order_params = self._get_store_clause(store_code, "o")
            inventory_clause, inventory_params = self._get_inventory_store_clause(store_code)
            estimated_profit_usd_sql = self._estimated_profit_usd_sql("o", "i", "s")
            cancelled_sql = self._cancelled_sql("o")

            cursor.execute(
                f"""
                SELECT
                    COUNT(*) AS order_count,
                    COUNT(CASE WHEN COALESCE(is_exception, 0) = 1 THEN 1 END) AS exception_order_count,
                    COUNT(CASE WHEN {cancelled_sql} THEN 1 END) AS cancelled_order_count
                FROM orders o
                WHERE DATE(COALESCE(payment_time, '')) >= ?
                  AND DATE(COALESCE(payment_time, '')) <= ?
                  {order_clause}
                """,
                [period_start, period_end, *order_params],
            )
            order_summary = dict(cursor.fetchone())

            cursor.execute(
                f"""
                SELECT
                    ROUND(COALESCE(SUM(i.quantity), 0), 2) AS item_qty,
                    COUNT(DISTINCT CASE WHEN COALESCE(TRIM(i.sku), '') <> '' THEN i.sku END) AS active_sku_count,
                    ROUND(COALESCE(SUM(COALESCE(i.item_amount, 0)), 0), 2) AS sales_amount,
                    ROUND(COALESCE(SUM({estimated_profit_usd_sql}), 0), 2) AS estimated_gross_profit
                FROM orders o
                LEFT JOIN order_items i
                    ON o.store_code = i.store_code
                   AND o.platform_order_id = i.platform_order_id
                LEFT JOIN sku_master s
                    ON i.sku = s.sku
                WHERE DATE(COALESCE(o.payment_time, '')) >= ?
                  AND DATE(COALESCE(o.payment_time, '')) <= ?
                  {order_clause}
                """,
                [period_start, period_end, *order_params],
            )
            item_summary = dict(cursor.fetchone())

            cursor.execute(
                f"""
                SELECT
                    ROUND(COALESCE(SUM(CASE WHEN {cancelled_sql} THEN 0 ELSE COALESCE(i.quantity, 0) * COALESCE(s.product_cost_usd, 0) END), 0), 2) AS goods_cost_total,
                    ROUND(COALESCE(SUM(CASE WHEN {cancelled_sql} THEN 0 ELSE COALESCE(i.quantity, 0) * COALESCE(s.first_leg_usd, 0) END), 0), 2) AS first_leg_total,
                    ROUND(COALESCE(SUM(CASE WHEN {cancelled_sql} THEN 0 ELSE COALESCE(i.item_amount, 0) * COALESCE(s.platform_commission_rate, 0) END), 0), 2) AS commission_total,
                    ROUND(COALESCE(SUM(CASE WHEN {cancelled_sql} OR {FulfillmentCostHelper.seller_fulfilled_condition('o')} THEN 0 ELSE COALESCE(i.quantity, 0) * COALESCE(s.wfs_fee_usd, 0) END), 0), 2) AS wfs_fee_total,
                    ROUND(COALESCE(SUM(CASE WHEN {cancelled_sql} OR NOT ({FulfillmentCostHelper.seller_fulfilled_condition('o')}) THEN 0 ELSE
                        CASE
                            WHEN COALESCE(o.seller_tail_shipping_usd, 0) > 0
                             AND COALESCE(o.order_total_amount, 0) <> 0 THEN
                                COALESCE(o.seller_tail_shipping_usd, 0) * COALESCE(i.item_amount, 0) / COALESCE(o.order_total_amount, 0)
                            ELSE COALESCE(i.quantity, 0) * COALESCE(s.seller_tail_shipping_usd, 0)
                        END
                    END), 0), 2) AS seller_tail_shipping_total,
                    ROUND(COALESCE(SUM(CASE WHEN {cancelled_sql} THEN 0 ELSE COALESCE(i.ad_cost, 0) END), 0), 2) AS allocated_ad_cost_total
                FROM orders o
                LEFT JOIN order_items i
                    ON o.store_code = i.store_code
                   AND o.platform_order_id = i.platform_order_id
                LEFT JOIN sku_master s
                    ON i.sku = s.sku
                WHERE DATE(COALESCE(o.payment_time, '')) >= ?
                  AND DATE(COALESCE(o.payment_time, '')) <= ?
                  {order_clause}
                """,
                [period_start, period_end, *order_params],
            )
            cost_summary = dict(cursor.fetchone())

            cursor.execute(
                f"""
                SELECT
                    o.platform_order_id,
                    o.order_status,
                    o.order_type,
                    ROUND(COALESCE(SUM(i.item_amount), 0), 2) AS refund_order_amount
                FROM orders o
                LEFT JOIN order_items i
                    ON o.store_code = i.store_code
                   AND o.platform_order_id = i.platform_order_id
                WHERE DATE(COALESCE(o.payment_time, '')) >= ?
                  AND DATE(COALESCE(o.payment_time, '')) <= ?
                  {order_clause}
                GROUP BY o.platform_order_id, o.order_status, o.order_type
                """,
                [period_start, period_end, *order_params],
            )
            refund_rows = [dict(row) for row in cursor.fetchall()]
            refund_orders = [
                row for row in refund_rows
                if self._contains_refund(row.get("order_status", "")) or self._contains_refund(row.get("order_type", ""))
            ]

            cursor.execute(
                f"""
                SELECT
                    COALESCE(i.sku, '') AS sku,
                    COALESCE(s.product_name_cn, s.product_name_en, s.product_name, i.product_name, '') AS product_name,
                    ROUND(COALESCE(SUM(i.item_amount), 0), 2) AS sales_amount,
                    ROUND(COALESCE(SUM(i.quantity), 0), 2) AS quantity,
                    ROUND(COALESCE(SUM(COALESCE(i.ad_cost, 0)), 0), 2) AS ad_cost,
                    ROUND(COALESCE(SUM({estimated_profit_usd_sql}), 0), 2) AS profit_after_ad
                FROM orders o
                LEFT JOIN order_items i
                    ON o.store_code = i.store_code
                   AND o.platform_order_id = i.platform_order_id
                LEFT JOIN sku_master s
                    ON i.sku = s.sku
                WHERE DATE(COALESCE(o.payment_time, '')) >= ?
                  AND DATE(COALESCE(o.payment_time, '')) <= ?
                  {order_clause}
                GROUP BY COALESCE(i.sku, ''), COALESCE(s.product_name_cn, s.product_name_en, s.product_name, i.product_name, '')
                ORDER BY sales_amount DESC, quantity DESC
                LIMIT 5
                """,
                [period_start, period_end, *order_params],
            )
            top_skus = [dict(row) for row in cursor.fetchall() if str(dict(row).get("sku", "")).strip()]

            cursor.execute(
                f"""
                SELECT
                    COUNT(*) AS inventory_sku_count,
                    COUNT(CASE WHEN sales_group = ? THEN 1 END) AS high_sales_count,
                    COUNT(CASE WHEN sales_group = ? THEN 1 END) AS medium_sales_count,
                    COUNT(CASE WHEN sales_group = ? THEN 1 END) AS low_sales_count,
                    COUNT(CASE WHEN COALESCE(total_available_qty, 0) <= 0 THEN 1 END) AS zero_stock_count,
                    ROUND(COALESCE(SUM(total_available_qty), 0), 2) AS total_available_qty_sum,
                    ROUND(COALESCE(SUM(COALESCE(wfs_inbound_units, inbound_units, 0)), 0), 2) AS total_inbound_units_sum,
                    ROUND(COALESCE(SUM(daily_units_sold), 0), 2) AS total_daily_units_sold_sum,
                    COUNT(CASE WHEN COALESCE(daily_units_sold, 0) > 0 AND (
                        CASE
                            WHEN sales_group = ? THEN 30 * COALESCE(daily_units_sold, 0)
                            WHEN sales_group = ? THEN 45 * COALESCE(daily_units_sold, 0)
                            WHEN sales_group = ? THEN 60 * COALESCE(daily_units_sold, 0)
                            ELSE 0
                        END
                    ) > COALESCE(total_available_qty, 0) + COALESCE(COALESCE(wfs_inbound_units, inbound_units, 0), 0) THEN 1 END) AS warning_count,
                    COUNT(CASE WHEN COALESCE(product_name_cn, '') = '' THEN 1 END) AS missing_name_count
                FROM inventory_wfs
                WHERE 1 = 1
                  {inventory_clause}
                """,
                [
                    self.HIGH_SALES_GROUP,
                    self.MEDIUM_SALES_GROUP,
                    self.LOW_SALES_GROUP,
                    self.HIGH_SALES_GROUP,
                    self.MEDIUM_SALES_GROUP,
                    self.LOW_SALES_GROUP,
                    *inventory_params,
                ],
            )
            inventory_summary = dict(cursor.fetchone())

            cursor.execute(
                f"""
                SELECT
                    sku,
                    COALESCE(product_name_cn, '') AS product_name_cn,
                    sales_group,
                    ROUND(COALESCE(daily_units_sold, 0), 2) AS daily_units_sold,
                    ROUND(COALESCE(total_available_qty, 0), 2) AS total_available_qty,
                    ROUND(COALESCE(wfs_inbound_units, inbound_units, 0), 2) AS inbound_units,
                    ROUND(
                        CASE
                            WHEN sales_group = ? THEN MAX(0, 30 * COALESCE(daily_units_sold, 0) - COALESCE(total_available_qty, 0) - COALESCE(COALESCE(wfs_inbound_units, inbound_units, 0), 0))
                            WHEN sales_group = ? THEN MAX(0, 45 * COALESCE(daily_units_sold, 0) - COALESCE(total_available_qty, 0) - COALESCE(COALESCE(wfs_inbound_units, inbound_units, 0), 0))
                            WHEN sales_group = ? THEN MAX(0, 60 * COALESCE(daily_units_sold, 0) - COALESCE(total_available_qty, 0) - COALESCE(COALESCE(wfs_inbound_units, inbound_units, 0), 0))
                            ELSE 0
                        END,
                        2
                    ) AS warning_gap
                FROM inventory_wfs
                WHERE 1 = 1
                  {inventory_clause}
                ORDER BY warning_gap DESC, daily_units_sold DESC
                LIMIT 5
                """,
                [
                    self.HIGH_SALES_GROUP,
                    self.MEDIUM_SALES_GROUP,
                    self.LOW_SALES_GROUP,
                    *inventory_params,
                ],
            )
            warning_skus = []
            for row in cursor.fetchall():
                item = dict(row)
                if self._safe_float(item.get("warning_gap")) > 0:
                    warning_skus.append(item)

            cursor.execute(
                self.ad_service._deduped_ad_data_cte() + f"""
                SELECT
                    ROUND(COALESCE(SUM(ad_spend), 0), 2) AS total_ad_spend,
                    ROUND(COALESCE(SUM(ad_sales), 0), 2) AS total_ad_sales,
                    ROUND(COALESCE(SUM(ad_orders), 0), 2) AS total_ad_orders,
                    ROUND(COALESCE(SUM(impressions), 0), 0) AS total_impressions,
                    ROUND(COALESCE(SUM(clicks), 0), 0) AS total_clicks,
                    COUNT(DISTINCT CASE WHEN COALESCE(TRIM(sku), '') <> '' THEN sku ELSE item_id END) AS ad_sku_count
                FROM latest_ad_data
                WHERE report_date >= ?
                  AND report_date <= ?
                  {inventory_clause}
                """,
                [period_start, period_end, *inventory_params],
            )
            ad_summary = dict(cursor.fetchone())
        finally:
            conn.close()

        ad_decision_rows = self.ad_service.get_ad_summary_rows(
            store_code=store_code,
            start_date=period_start,
            end_date=period_end,
            sku_keyword="",
            item_id_keyword="",
            abnormal_only=False,
        )
        ad_decision_counts = self._derive_ad_decision_counts(ad_decision_rows)

        sales_amount = self._safe_float(item_summary.get("sales_amount"))
        estimated_gross_profit = self._safe_float(item_summary.get("estimated_gross_profit"))
        estimated_margin = round((estimated_gross_profit / sales_amount), 4) if sales_amount else 0.0
        refund_amount = round(sum(self._safe_float(row.get("refund_order_amount")) for row in refund_orders), 2)
        cancelled_order_count = self._safe_int(order_summary.get("cancelled_order_count"))
        order_count = self._safe_int(order_summary.get("order_count"))
        cancellation_rate = round((cancelled_order_count / order_count), 4) if order_count else 0.0
        total_impressions = self._safe_float(ad_summary.get("total_impressions"))
        total_clicks = self._safe_float(ad_summary.get("total_clicks"))
        ad_spend = self._safe_float(ad_summary.get("total_ad_spend"))
        ad_sales = self._safe_float(ad_summary.get("total_ad_sales"))
        ad_orders = self._safe_float(ad_summary.get("total_ad_orders"))
        ctr = round((total_clicks / total_impressions), 4) if total_impressions else 0.0
        cvr = round((ad_orders / total_clicks), 4) if total_clicks else 0.0
        acos = round((ad_spend / ad_sales), 4) if ad_sales else 0.0
        tacos = round((ad_spend / sales_amount), 4) if sales_amount else 0.0
        total_daily_units = self._safe_float(inventory_summary.get("total_daily_units_sold_sum"))
        turnover_days = round(self._safe_float(inventory_summary.get("total_available_qty_sum")) / total_daily_units, 2) if total_daily_units > 0 else 0.0

        metrics = {
            "order_count": order_count,
            "sales_amount": sales_amount,
            "item_qty": self._safe_float(item_summary.get("item_qty")),
            "active_sku_count": self._safe_int(item_summary.get("active_sku_count")),
            "estimated_gross_profit": estimated_gross_profit,
            "estimated_margin": estimated_margin,
            "goods_cost_total": self._safe_float(cost_summary.get("goods_cost_total")),
            "first_leg_total": self._safe_float(cost_summary.get("first_leg_total")),
            "commission_total": self._safe_float(cost_summary.get("commission_total")),
            "wfs_fee_total": self._safe_float(cost_summary.get("wfs_fee_total")),
            "seller_tail_shipping_total": self._safe_float(cost_summary.get("seller_tail_shipping_total")),
            "allocated_ad_cost_total": self._safe_float(cost_summary.get("allocated_ad_cost_total")),
            "refund_order_count": len(refund_orders),
            "refund_amount": refund_amount,
            "exception_order_count": self._safe_int(order_summary.get("exception_order_count")),
            "cancelled_order_count": cancelled_order_count,
            "cancellation_rate": cancellation_rate,
            "inventory_sku_count": self._safe_int(inventory_summary.get("inventory_sku_count")),
            "inventory_warning_count": self._safe_int(inventory_summary.get("warning_count")),
            "missing_name_count": self._safe_int(inventory_summary.get("missing_name_count")),
            "zero_stock_count": self._safe_int(inventory_summary.get("zero_stock_count")),
            "high_sales_count": self._safe_int(inventory_summary.get("high_sales_count")),
            "medium_sales_count": self._safe_int(inventory_summary.get("medium_sales_count")),
            "low_sales_count": self._safe_int(inventory_summary.get("low_sales_count")),
            "total_available_qty": self._safe_float(inventory_summary.get("total_available_qty_sum")),
            "total_inbound_units": self._safe_float(inventory_summary.get("total_inbound_units_sum")),
            "turnover_days": turnover_days,
            "ad_spend": ad_spend,
            "ad_sales": ad_sales,
            "ad_orders": ad_orders,
            "ad_sku_count": self._safe_int(ad_summary.get("ad_sku_count")),
            "impressions": total_impressions,
            "clicks": total_clicks,
            "ctr": ctr,
            "cvr": cvr,
            "acos": acos,
            "tacos": tacos,
            "ad_stop_count": ad_decision_counts["stop_count"],
            "ad_no_conversion_count": ad_decision_counts["no_conversion_count"],
            "ad_unmatched_sku_count": ad_decision_counts["unmatched_ad_sku_count"],
            "ad_natural_order_sku_count": ad_decision_counts["natural_order_sku_count"],
        }

        return {
            "store_code": store_code,
            "store_name": store_name or "\u5168\u90e8\u5e97\u94fa",
            "report_type": report_type_label,
            "report_type_key": report_type,
            "report_title": self._build_report_title(report_type, start_dt, end_dt),
            "period_start": period_start,
            "period_end": period_end,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "metrics": metrics,
            "top_skus": top_skus,
            "warning_skus": warning_skus,
        }

    def build_report_context_text(self, payload: dict) -> str:
        metrics = payload["metrics"]
        lines = [
            payload["report_title"],
            "",
            f"\u5e97\u94fa\uff1a{payload['store_name']}",
            f"\u62a5\u8868\u7c7b\u578b\uff1a{payload['report_type']}",
            f"\u7edf\u8ba1\u533a\u95f4\uff1a{payload['period_start']} \u81f3 {payload['period_end']}",
            f"\u751f\u6210\u65f6\u95f4\uff1a{payload['generated_at']}",
            "",
            "\u6838\u5fc3\u7ecf\u8425\u6570\u636e\uff1a",
            f"- \u8ba2\u5355\u6570\uff1a{metrics['order_count']}",
            f"- \u9500\u552e\u989d\uff08USD\uff09\uff1a{metrics['sales_amount']:.2f}",
            f"- \u51fa\u8d27\u4ef6\u6570\uff1a{metrics['item_qty']:.2f}",
            f"- \u52a8\u9500SKU\u6570\uff1a{metrics['active_sku_count']}",
            f"- \u9884\u4f30\u6bdb\u5229\u6da6\uff08USD\uff09\uff1a{metrics['estimated_gross_profit']:.2f}",
            f"- \u9884\u4f30\u6bdb\u5229\u6da6\u7387\uff1a{metrics['estimated_margin']:.2%}",
            "",
            "\u6210\u672c\u62c6\u89e3\u5c42\uff1a",
            f"- \u5546\u54c1\u603b\u6210\u672c\uff08USD\uff09\uff1a{metrics['goods_cost_total']:.2f}",
            f"- \u5934\u7a0b\uff08USD\uff09\uff1a{metrics['first_leg_total']:.2f}",
            f"- \u5e73\u53f0\u4f63\u91d1\uff08USD\uff09\uff1a{metrics['commission_total']:.2f}",
            f"- WFS\u8d39\u7528\uff08USD\uff09\uff1a{metrics['wfs_fee_total']:.2f}",
            f"- \u81ea\u53d1\u8d27\u5c3e\u7a0b\uff08USD\uff09\uff1a{metrics['seller_tail_shipping_total']:.2f}",
            f"- \u5e73\u53f0\u5e7f\u544a\u82b1\u8d39\uff08USD\uff09\uff1a{metrics['ad_spend']:.2f}",
            f"- \u5df2\u5206\u644a\u5e7f\u544a\u8d39\uff08USD\uff09\uff1a{metrics['allocated_ad_cost_total']:.2f}",
            f"- \u9000\u6b3e\u8ba2\u5355\u6570\uff1a{metrics['refund_order_count']}",
            f"- \u9000\u6b3e\u76f8\u5173\u91d1\u989d\uff08USD\uff09\uff1a{metrics['refund_amount']:.2f}",
            "",
            "\u6d41\u91cf\u8f6c\u5316\u5c42\uff1a",
            f"- \u66dd\u5149\uff1a{metrics['impressions']:.0f}",
            f"- \u70b9\u51fb\uff1a{metrics['clicks']:.0f}",
            f"- \u5e7f\u544a\u8ba2\u5355\u6570\uff1a{metrics['ad_orders']:.2f}",
            f"- \u5e7f\u544aCTR\uff1a{metrics['ctr']:.2%}",
            f"- \u5e7f\u544aCVR\uff1a{metrics['cvr']:.2%}",
            "",
            "\u5c65\u7ea6\u8d28\u91cf\u5c42\uff1a",
            f"- \u5f02\u5e38\u8ba2\u5355\u6570\uff1a{metrics['exception_order_count']}",
            f"- \u53d6\u6d88\u8ba2\u5355\u6570\uff1a{metrics['cancelled_order_count']}",
            f"- \u53d6\u6d88\u7387\uff1a{metrics['cancellation_rate']:.2%}",
            "",
            "\u5e7f\u544a\u51b3\u7b56\u5c42\uff1a",
            f"- \u5e7f\u544a\u82b1\u8d39\uff08USD\uff09\uff1a{metrics['ad_spend']:.2f}",
            f"- \u5e7f\u544a\u9500\u552e\u989d\uff08USD\uff09\uff1a{metrics['ad_sales']:.2f}",
            f"- \u5e7f\u544a\u8ba2\u5355\u6570\uff1a{metrics['ad_orders']:.2f}",
            f"- \u6574\u4f53ACOS\uff1a{metrics['acos']:.2%}",
            f"- \u6574\u4f53TACOS\uff1a{metrics['tacos']:.2%}",
            f"- \u6709\u5e7f\u544a\u6570\u636eSKU\u6570\uff1a{metrics['ad_sku_count']}",
            f"- \u81ea\u7136\u5355SKU\u6570\uff1a{metrics['ad_natural_order_sku_count']}",
            "",
            "\u5e93\u5b58\u5c42\uff1a",
            f"- \u5e93\u5b58SKU\u6570\uff1a{metrics['inventory_sku_count']}",
            f"- \u53ef\u552e\u5e93\u5b58\uff1a{metrics['total_available_qty']:.2f}",
            f"- \u5728\u9014\uff1a{metrics['total_inbound_units']:.2f}",
            f"- \u5468\u8f6c\u5929\u6570\uff1a{metrics['turnover_days']:.2f}",
            f"- \u5e93\u5b58\u9884\u8b66SKU\u6570\uff1a{metrics['inventory_warning_count']}",
            f"- \u7f3a\u4e2d\u6587\u540dSKU\u6570\uff1a{metrics['missing_name_count']}",
            f"- \u96f6\u5e93\u5b58SKU\u6570\uff1a{metrics['zero_stock_count']}",
            f"- \u9ad8\u9500\u91cfSKU\u6570\uff1a{metrics['high_sales_count']}",
            f"- \u4e2d\u9500\u91cfSKU\u6570\uff1a{metrics['medium_sales_count']}",
            f"- \u4f4e\u9500\u91cfSKU\u6570\uff1a{metrics['low_sales_count']}",
            "",
            "\u9500\u552eTOP SKU\uff1a",
        ]

        if payload["top_skus"]:
            for idx, item in enumerate(payload["top_skus"], start=1):
                lines.append(
                    f"{idx}. SKU {item['sku']} | {item['product_name']} | \u9500\u552e\u989d(USD) {self._safe_float(item['sales_amount']):.2f} | "
                    f"\u9500\u91cf {self._safe_float(item['quantity']):.2f} | \u5e7f\u544a\u8d39(USD) {self._safe_float(item['ad_cost']):.2f} | "
                    f"\u6263\u5e7f\u544a\u5229\u6da6(USD) {self._safe_float(item['profit_after_ad']):.2f}"
                )
        else:
            lines.append("\u65e0")

        lines.append("")
        lines.append("\u5e93\u5b58\u9884\u8b66TOP SKU\uff1a")
        if payload["warning_skus"]:
            for idx, item in enumerate(payload["warning_skus"], start=1):
                lines.append(
                    f"{idx}. SKU {item['sku']} | {item['product_name_cn']} | \u5206\u7ec4 {item['sales_group']} | "
                    f"\u65e5\u9500\u91cf {self._safe_float(item['daily_units_sold']):.2f} | \u53ef\u552e {self._safe_float(item['total_available_qty']):.2f} | "
                    f"\u5728\u9014 {self._safe_float(item['inbound_units']):.2f} | \u7f3a\u53e3 {self._safe_float(item['warning_gap']):.2f}"
                )
        else:
            lines.append("\u65e0")

        return "\n".join(lines)
