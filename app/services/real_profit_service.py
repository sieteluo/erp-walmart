from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import openpyxl

from app.models.db import get_connection
from app.services.walmart_order_api_service import WalmartOrderApiService


@dataclass
class ShippingPlanRow:
    workbook_name: str
    sheet_name: str
    sku: str
    quantity: float
    pack_size: float
    box_count: float


class RealProfitService:
    WFS_FEE_DESCRIPTION = "wfs fulfillment fee"
    RECON_REPORT_VERSION = "v1"
    RECON_BUFFER_DAYS = 21

    def __init__(self) -> None:
        self.api_service = WalmartOrderApiService()

    @staticmethod
    def _safe_float(value) -> float:
        try:
            if value in ("", None):
                return 0.0
            return float(str(value).strip().replace(",", ""))
        except Exception:
            return 0.0

    @staticmethod
    def _safe_str(value) -> str:
        if value is None:
            return ""
        text = str(value).strip()
        return "" if text.lower() in {"none", "nan", "nat"} else text

    @staticmethod
    def _parse_date_text(value: str) -> date:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()

    @staticmethod
    def _parse_recon_date_text(value: str) -> date | None:
        raw = str(value or "").strip()
        if not raw:
            return None
        try:
            return datetime.strptime(raw, "%m%d%Y").date()
        except Exception:
            return None

    def _load_group_order_rows(self, store_code: str, report_group: str, start_date: str, end_date: str) -> list[dict]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT
                    i.sku AS sku,
                    COALESCE(s.product_group, '') AS product_group,
                    COALESCE(s.product_cost_usd, 0) AS product_cost_usd,
                    COALESCE(s.first_leg_usd, 0) AS estimated_first_leg_usd,
                    COALESCE(i.ad_cost, 0) AS ad_cost,
                    COALESCE(i.quantity, 0) AS quantity,
                    COALESCE(i.item_amount, 0) AS item_amount,
                    COALESCE(o.purchase_order_id, '') AS purchase_order_id,
                    COALESCE(o.platform_order_id, '') AS customer_order_id,
                    COALESCE(o.payment_time, '') AS payment_time
                FROM order_items i
                JOIN orders o
                  ON o.store_code = i.store_code
                 AND o.platform_order_id = i.platform_order_id
                LEFT JOIN sku_master s
                  ON s.sku = i.sku
                WHERE o.store_code = ?
                  AND COALESCE(s.product_group, '') = ?
                  AND substr(COALESCE(o.payment_time, ''), 1, 10) >= ?
                  AND substr(COALESCE(o.payment_time, ''), 1, 10) <= ?
                ORDER BY COALESCE(o.payment_time, '') ASC, i.sku ASC
                """,
                (store_code, report_group, start_date, end_date),
            )
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    def _load_shipping_plan_rows(self, shipping_dir: str | Path, skus: set[str]) -> dict[str, list[ShippingPlanRow]]:
        shipping_path = Path(shipping_dir)
        result: dict[str, list[ShippingPlanRow]] = {}
        if not shipping_path.exists():
            return result

        for workbook_path in sorted(shipping_path.glob("*发货计划*.xlsx")):
            wb = openpyxl.load_workbook(workbook_path, read_only=True, data_only=True)
            try:
                for sheet_name in wb.sheetnames:
                    ws = wb[sheet_name]
                    for row in ws.iter_rows(min_row=4, values_only=True):
                        sku = self._safe_str(row[1] if len(row) > 1 else "")
                        if not sku or sku not in skus:
                            continue
                        quantity = self._safe_float(row[4] if len(row) > 4 else 0)
                        pack_size = self._safe_float(row[5] if len(row) > 5 else 0)
                        box_count = self._safe_float(row[10] if len(row) > 10 else 0)
                        result.setdefault(sku, []).append(
                            ShippingPlanRow(
                                workbook_name=workbook_path.name,
                                sheet_name=sheet_name,
                                sku=sku,
                                quantity=quantity,
                                pack_size=pack_size,
                                box_count=box_count,
                            )
                        )
            finally:
                wb.close()
        return result

    def _select_recon_report_dates(self, config: dict, start_date: str, end_date: str) -> list[str]:
        start_day = self._parse_date_text(start_date)
        end_day = self._parse_date_text(end_date)
        end_with_buffer = end_day + timedelta(days=self.RECON_BUFFER_DAYS)
        available = self.api_service.fetch_recon_report_dates(config, report_version=self.RECON_REPORT_VERSION)
        selected = []
        for value in available:
            recon_day = self._parse_recon_date_text(value)
            if recon_day is None:
                continue
            if start_day <= recon_day <= end_with_buffer:
                selected.append(value)
        return sorted(set(selected))

    def _load_recon_rows_for_purchase_orders(
        self,
        store_code: str,
        purchase_order_ids: set[str],
        start_date: str,
        end_date: str,
        progress_callback=None,
    ) -> list[dict]:
        if not purchase_order_ids:
            return []

        config = self.api_service.get_store_config(store_code)
        report_dates = self._select_recon_report_dates(config, start_date, end_date)
        matched_rows: list[dict] = []
        for report_date in report_dates:
            rows = self.api_service.fetch_recon_report_rows(
                config=config,
                report_date=report_date,
                report_version=self.RECON_REPORT_VERSION,
                progress_callback=progress_callback,
            )
            for row in rows:
                purchase_order_id = self._safe_str(row.get("Purchase Order #"))
                if purchase_order_id and purchase_order_id in purchase_order_ids:
                    payload = dict(row)
                    payload["_report_date"] = report_date
                    matched_rows.append(payload)
        return matched_rows

    def compute_group_month_real_profit(
        self,
        store_code: str,
        report_group: str,
        start_date: str,
        end_date: str,
        shipping_dir: str | Path = "shipping",
        progress_callback=None,
    ) -> dict:
        order_rows = self._load_group_order_rows(store_code, report_group, start_date, end_date)
        if not order_rows:
            return {
                "store_code": store_code,
                "report_group": report_group,
                "start_date": start_date,
                "end_date": end_date,
                "sku_rows": [],
                "summary": {},
                "missing_first_leg_freight": [],
                "recon_report_dates": [],
                "matched_purchase_order_count": 0,
                "matched_recon_row_count": 0,
            }

        sku_summary: dict[str, dict] = {}
        purchase_order_ids: set[str] = set()
        for row in order_rows:
            sku = self._safe_str(row.get("sku"))
            purchase_order_id = self._safe_str(row.get("purchase_order_id"))
            if purchase_order_id:
                purchase_order_ids.add(purchase_order_id)
            bucket = sku_summary.setdefault(
                sku,
                {
                    "sku": sku,
                    "units_sold": 0.0,
                    "sales_amount": 0.0,
                    "ad_cost_total": 0.0,
                    "product_cost_total": 0.0,
                    "estimated_first_leg_total": 0.0,
                    "real_commission_total": 0.0,
                    "real_wfs_fee_total": 0.0,
                    "real_wfs_fee_unit": 0.0,
                },
            )
            quantity = self._safe_float(row.get("quantity"))
            bucket["units_sold"] += quantity
            bucket["sales_amount"] += self._safe_float(row.get("item_amount"))
            bucket["ad_cost_total"] += self._safe_float(row.get("ad_cost"))
            bucket["product_cost_total"] += quantity * self._safe_float(row.get("product_cost_usd"))
            bucket["estimated_first_leg_total"] += quantity * self._safe_float(row.get("estimated_first_leg_usd"))

        recon_rows = self._load_recon_rows_for_purchase_orders(
            store_code=store_code,
            purchase_order_ids=purchase_order_ids,
            start_date=start_date,
            end_date=end_date,
            progress_callback=progress_callback,
        )
        recon_report_dates = sorted({self._safe_str(row.get("_report_date")) for row in recon_rows if self._safe_str(row.get("_report_date"))})
        for row in recon_rows:
            sku = self._safe_str(row.get("Partner Item Id"))
            if not sku or sku not in sku_summary:
                continue
            amount_type = self._safe_str(row.get("Amount Type")).lower()
            description = self._safe_str(row.get("Transaction Description")).lower()
            amount = abs(self._safe_float(row.get("Amount")))
            if amount_type == "commission on product":
                sku_summary[sku]["real_commission_total"] += amount
            if self.WFS_FEE_DESCRIPTION in description:
                sku_summary[sku]["real_wfs_fee_total"] += amount

        for sku, bucket in sku_summary.items():
            units_sold = self._safe_float(bucket.get("units_sold"))
            bucket["real_commission_total"] = round(self._safe_float(bucket.get("real_commission_total")), 4)
            bucket["real_wfs_fee_total"] = round(self._safe_float(bucket.get("real_wfs_fee_total")), 4)
            bucket["real_wfs_fee_unit"] = round(bucket["real_wfs_fee_total"] / units_sold, 4) if units_sold > 0 else 0.0
            bucket["estimated_first_leg_total"] = round(self._safe_float(bucket.get("estimated_first_leg_total")), 4)
            bucket["product_cost_total"] = round(self._safe_float(bucket.get("product_cost_total")), 4)
            bucket["sales_amount"] = round(self._safe_float(bucket.get("sales_amount")), 4)
            bucket["ad_cost_total"] = round(self._safe_float(bucket.get("ad_cost_total")), 4)
            bucket["provisional_profit_with_estimated_first_leg"] = round(
                bucket["sales_amount"]
                - bucket["product_cost_total"]
                - bucket["estimated_first_leg_total"]
                - bucket["real_commission_total"]
                - bucket["real_wfs_fee_total"]
                - bucket["ad_cost_total"],
                4,
            )

        shipping_plan_rows = self._load_shipping_plan_rows(shipping_dir=shipping_dir, skus=set(sku_summary.keys()))
        missing_first_leg_freight = []
        for sku, bucket in sku_summary.items():
            if shipping_plan_rows.get(sku):
                bucket["shipping_plan_candidates"] = [
                    {
                        "workbook_name": item.workbook_name,
                        "sheet_name": item.sheet_name,
                        "quantity": item.quantity,
                        "pack_size": item.pack_size,
                        "box_count": item.box_count,
                        "requires_total_freight_input": True,
                    }
                    for item in shipping_plan_rows[sku]
                ]
                missing_first_leg_freight.append(
                    {
                        "sku": sku,
                        "message": "Missing shipment total freight; cannot convert box allocation into unit first-leg cost yet.",
                        "shipping_plan_candidates": bucket["shipping_plan_candidates"],
                    }
                )
            else:
                bucket["shipping_plan_candidates"] = []
                missing_first_leg_freight.append(
                    {
                        "sku": sku,
                        "message": "No matching shipping plan row found for this SKU.",
                        "shipping_plan_candidates": [],
                    }
                )

        summary = {
            "sku_count": len(sku_summary),
            "units_sold": round(sum(self._safe_float(item.get("units_sold")) for item in sku_summary.values()), 4),
            "sales_amount": round(sum(self._safe_float(item.get("sales_amount")) for item in sku_summary.values()), 4),
            "product_cost_total": round(sum(self._safe_float(item.get("product_cost_total")) for item in sku_summary.values()), 4),
            "estimated_first_leg_total": round(sum(self._safe_float(item.get("estimated_first_leg_total")) for item in sku_summary.values()), 4),
            "real_commission_total": round(sum(self._safe_float(item.get("real_commission_total")) for item in sku_summary.values()), 4),
            "real_wfs_fee_total": round(sum(self._safe_float(item.get("real_wfs_fee_total")) for item in sku_summary.values()), 4),
            "ad_cost_total": round(sum(self._safe_float(item.get("ad_cost_total")) for item in sku_summary.values()), 4),
            "provisional_profit_with_estimated_first_leg": round(sum(self._safe_float(item.get("provisional_profit_with_estimated_first_leg")) for item in sku_summary.values()), 4),
        }

        return {
            "store_code": store_code,
            "report_group": report_group,
            "start_date": start_date,
            "end_date": end_date,
            "sku_rows": sorted(sku_summary.values(), key=lambda item: (-self._safe_float(item.get("units_sold")), item.get("sku", ""))),
            "summary": summary,
            "missing_first_leg_freight": missing_first_leg_freight,
            "recon_report_dates": recon_report_dates,
            "matched_purchase_order_count": len(purchase_order_ids),
            "matched_recon_row_count": len(recon_rows),
        }
