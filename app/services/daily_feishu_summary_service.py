from __future__ import annotations

from datetime import date, datetime, timedelta

from app.services.alert_service import AlertService
from app.services.dashboard_service import DashboardService
from app.services.inventory_service import InventoryService
from app.services.order_service import OrderService
from app.services.report_service import ReportService
from app.services.store_service import StoreService
from app.ui.order_row_style_helper import is_cancelled_order


class DailyFeishuSummaryService:
    def __init__(self) -> None:
        self.store_service = StoreService()
        self.dashboard_service = DashboardService()
        self.inventory_service = InventoryService()
        self.order_service = OrderService()
        self.report_service = ReportService()
        self.alert_service = AlertService()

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
    def _safe_percent(value) -> str:
        if value in ("", None):
            return "-"
        try:
            return f"{float(value):.2%}"
        except Exception:
            return "-"

    @staticmethod
    def _safe_money(value) -> str:
        return f"${DailyFeishuSummaryService._safe_float(value):,.2f}"

    @staticmethod
    def _safe_number(value) -> str:
        number = DailyFeishuSummaryService._safe_float(value)
        if abs(number - round(number)) < 1e-9:
            return str(int(round(number)))
        return f"{number:.2f}"

    @staticmethod
    def _business_date(anchor_date: date | None = None) -> date:
        current = anchor_date or date.today()
        return current - timedelta(days=1)

    def _resolve_stores(self, store_codes: list[str] | None = None) -> list[dict]:
        stores = list(self.store_service.get_store_list() or [])
        if not store_codes:
            return stores
        selected = {str(code or "").strip() for code in store_codes if str(code or "").strip()}
        return [store for store in stores if str(store.get("store_code", "") or "") in selected]

    def _load_oos_risk_rows(self, store_code: str, limit: int = 5) -> list[dict]:
        rows = self.inventory_service.get_inventory_list(store_code=store_code, show_all=True)
        risk_rows = [
            row for row in rows
            if row.get("is_oos_risk") or str(row.get("risk_level", "") or "").strip() in {"Low Warning", "Medium Warning", "High Risk"}
        ]
        result = []
        for row in risk_rows[:max(1, limit)]:
            result.append({
                "sku": str(row.get("sku", "") or "").strip(),
                "report_group": str(row.get("product_group", "") or "").strip() or "Unassigned",
                "product_name_cn": str(row.get("product_name_cn", "") or "").strip() or "未维护中文名",
                "risk_level": str(row.get("risk_level", "") or "").strip(),
            })
        return result

    def _load_loss_orders(self, store_code: str, business_date: str) -> list[dict]:
        rows = self.order_service.get_order_list(
            store_code=store_code,
            start_date=business_date,
            end_date=business_date,
        )
        order_profit_map: dict[str, float] = {}
        for row in rows:
            if is_cancelled_order(row):
                continue
            order_id = str(row.get("platform_order_id", "") or "").strip()
            if not order_id:
                continue
            order_profit_map.setdefault(order_id, 0.0)
            order_profit_map[order_id] += self._safe_float(row.get("estimated_profit"))
        result = [
            {"platform_order_id": order_id, "order_profit": round(order_profit, 2)}
            for order_id, order_profit in order_profit_map.items()
            if order_profit < 0
        ]
        result.sort(key=lambda item: (self._safe_float(item.get("order_profit")), str(item.get("platform_order_id", ""))))
        return result

    def _build_store_summary(self, store: dict, anchor_date: date) -> dict:
        store_code = str(store.get("store_code", "") or "")
        store_name = str(store.get("store_name", "") or store_code)
        daily_payload = self.report_service.get_report_payload(
            store_code=store_code,
            store_name=store_name,
            report_type="daily_yesterday",
            anchor_date=anchor_date,
        )
        current_summary = self.dashboard_service.get_dashboard_summary(store_scope=store_code)
        alerts_payload = self.alert_service.get_alert_payload(store_scope=store_code, limit=3)
        metrics = dict(daily_payload.get("metrics", {}) or {})
        business_date = str(daily_payload.get("period_start") or self._business_date(anchor_date).strftime("%Y-%m-%d"))
        loss_orders = self._load_loss_orders(store_code=store_code, business_date=business_date)
        oos_risk_rows = self._load_oos_risk_rows(store_code=store_code, limit=5)
        order_count = self._safe_int(metrics.get("order_count"))
        sales_amount = self._safe_float(metrics.get("sales_amount"))
        summary = {
            "store_code": store_code,
            "store_name": store_name,
            "business_date": business_date,
            "yesterday_orders": order_count,
            "yesterday_gmv": sales_amount,
            "yesterday_aov": round(sales_amount / order_count, 2) if order_count > 0 else 0.0,
            "yesterday_item_qty": self._safe_float(metrics.get("item_qty")),
            "yesterday_active_sku_count": self._safe_int(metrics.get("active_sku_count")),
            "yesterday_exception_order_count": self._safe_int(metrics.get("exception_order_count")),
            "yesterday_cancelled_order_count": self._safe_int(metrics.get("cancelled_order_count")),
            "week_orders": self._safe_int(current_summary.get("week_orders")),
            "week_gmv": self._safe_float(current_summary.get("week_gmv")),
            "week_ad_spend": self._safe_float(current_summary.get("week_ad_spend")),
            "week_ad_sales": self._safe_float(current_summary.get("week_ad_sales")),
            "week_tacos": current_summary.get("week_tacos"),
            "current_available_inventory": self._safe_float(current_summary.get("current_available_inventory")),
            "total_inbound_inventory": self._safe_float(current_summary.get("total_inbound_inventory")),
            "oos_risk_sku_count": self._safe_int(current_summary.get("oos_risk_sku_count")),
            "high_stock_sku_count": self._safe_int(current_summary.get("high_stock_sku_count")),
            "no_movement_with_stock_sku_count": self._safe_int(current_summary.get("no_movement_with_stock_sku_count")),
            "moving_sku_count": self._safe_int(current_summary.get("moving_sku_count")),
            "sku_count": self._safe_int(current_summary.get("sku_count")),
            "alerts": list(alerts_payload.get("alerts", []) or []),
            "top_skus": list(daily_payload.get("top_skus", []) or []),
            "loss_orders": loss_orders,
            "loss_order_count": len(loss_orders),
            "oos_risk_rows": oos_risk_rows,
        }
        return summary

    def build_summary_payload(self, anchor_date: date | None = None, store_codes: list[str] | None = None) -> dict:
        current_anchor = anchor_date or date.today()
        stores = self._resolve_stores(store_codes)
        store_summaries = [self._build_store_summary(store, current_anchor) for store in stores]
        business_date_text = self._business_date(current_anchor).strftime("%Y-%m-%d")
        totals = {
            "store_count": len(store_summaries),
            "orders": sum(self._safe_int(store.get("yesterday_orders")) for store in store_summaries),
            "gmv": round(sum(self._safe_float(store.get("yesterday_gmv")) for store in store_summaries), 2),
            "exception_order_count": sum(self._safe_int(store.get("yesterday_exception_order_count")) for store in store_summaries),
            "cancelled_order_count": sum(self._safe_int(store.get("yesterday_cancelled_order_count")) for store in store_summaries),
            "current_available_inventory": round(sum(self._safe_float(store.get("current_available_inventory")) for store in store_summaries), 2),
            "total_inbound_inventory": round(sum(self._safe_float(store.get("total_inbound_inventory")) for store in store_summaries), 2),
            "oos_risk_sku_count": sum(self._safe_int(store.get("oos_risk_sku_count")) for store in store_summaries),
            "high_stock_sku_count": sum(self._safe_int(store.get("high_stock_sku_count")) for store in store_summaries),
            "no_movement_with_stock_sku_count": sum(self._safe_int(store.get("no_movement_with_stock_sku_count")) for store in store_summaries),
            "loss_order_count": sum(self._safe_int(store.get("loss_order_count")) for store in store_summaries),
        }
        return {
            "business_date": business_date_text,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "stores": store_summaries,
            "totals": totals,
        }

    def build_message(self, payload: dict) -> str:
        business_date = str(payload.get("business_date", "") or "")
        totals = dict(payload.get("totals", {}) or {})
        stores = list(payload.get("stores", []) or [])
        lines = [
            f"Walmart 店铺每日摘要 | {business_date}",
            "",
            "整体情况",
            f"- 店铺数: {self._safe_int(totals.get('store_count'))}",
            f"- 昨日订单: {self._safe_int(totals.get('orders'))}",
            f"- 昨日GMV: {self._safe_money(totals.get('gmv'))}",
            f"- 昨日异常订单: {self._safe_int(totals.get('exception_order_count'))}",
            f"- 昨日亏损订单: {self._safe_int(totals.get('loss_order_count'))}",
            f"- 当前可售库存: {self._safe_number(totals.get('current_available_inventory'))}",
            f"- 当前在途库存: {self._safe_number(totals.get('total_inbound_inventory'))}",
            f"- 当前断货风险SKU: {self._safe_int(totals.get('oos_risk_sku_count'))}",
            "",
        ]

        for store in stores:
            lines.extend(
                [
                    f"{store['store_name']} ({store['store_code']})",
                    f"- 昨日订单 {self._safe_int(store.get('yesterday_orders'))} | GMV {self._safe_money(store.get('yesterday_gmv'))}",
                    f"- 客单价 {self._safe_money(store.get('yesterday_aov'))} | 出货件数 {self._safe_number(store.get('yesterday_item_qty'))} | 动销SKU {self._safe_int(store.get('yesterday_active_sku_count'))}",
                    f"- 近7天订单 {self._safe_int(store.get('week_orders'))} | 近7天GMV {self._safe_money(store.get('week_gmv'))} | 近7天TACOS {self._safe_percent(store.get('week_tacos'))}",
                    f"- 当前可售 {self._safe_number(store.get('current_available_inventory'))} | 在途 {self._safe_number(store.get('total_inbound_inventory'))} | 断货风险SKU {self._safe_int(store.get('oos_risk_sku_count'))}",
                    f"- 异常订单 {self._safe_int(store.get('yesterday_exception_order_count'))} | 高库存SKU {self._safe_int(store.get('high_stock_sku_count'))} | 有库存不动销SKU {self._safe_int(store.get('no_movement_with_stock_sku_count'))}",
                ]
            )

            loss_orders = list(store.get("loss_orders", []) or [])
            if loss_orders:
                loss_bits = [f"{item.get('platform_order_id')}({self._safe_money(item.get('order_profit'))})" for item in loss_orders[:10]]
                lines.append(f"- 亏损订单: {len(loss_orders)} 单 | 订单号: {', '.join(loss_bits)}")
            else:
                lines.append("- 亏损订单: 无")

            alerts = list(store.get("alerts", []) or [])
            if alerts:
                alert_titles = "；".join(str(item.get("title", "") or "").strip() for item in alerts[:2] if str(item.get("title", "") or "").strip())
                if alert_titles:
                    lines.append(f"- 今日关注: {alert_titles}")

            oos_risk_rows = list(store.get("oos_risk_rows", []) or [])
            if oos_risk_rows:
                risk_bits = [
                    f"[{item.get('report_group')}] {item.get('product_name_cn')} ({item.get('sku')})"
                    for item in oos_risk_rows
                ]
                lines.append(f"- 断货风险SKU明细: {'；'.join(risk_bits)}")

            top_skus = list(store.get("top_skus", []) or [])
            if top_skus:
                top_item = top_skus[0]
                lines.append(
                    "- 销售Top1: "
                    f"{str(top_item.get('sku', '') or '').strip()} "
                    f"{str(top_item.get('product_name', '') or '').strip()} "
                    f"| 销售额 {self._safe_money(top_item.get('sales_amount'))}"
                )
            lines.append("")

        lines.append(f"生成时间: {payload.get('generated_at', '')}")
        return "\n".join(lines).strip()
