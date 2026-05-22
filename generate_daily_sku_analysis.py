from __future__ import annotations

import argparse
import csv
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from app.utils.export_filename import build_spreadsheet_path
from config.settings import BACKUP_DIR, DB_PATH, REPORT_DIR


def safe_float(value) -> float:
    try:
        if value in ("", None):
            return 0.0
        return float(str(value).replace(",", "").replace("$", "").replace("%", "").strip())
    except Exception:
        return 0.0


def safe_int(value) -> int:
    try:
        return int(float(value or 0))
    except Exception:
        return 0


def normalize_sku(value) -> str:
    return str(value or "").strip().upper()


def day_text(value) -> str:
    if not value:
        return ""
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    text = str(value).strip()
    if not text:
        return ""
    return text[:10].replace("/", "-")


def daterange(start_day: date, end_day: date):
    current = start_day
    while current <= end_day:
        yield current
        current += timedelta(days=1)


def pct_change(current: float, baseline: float) -> float | None:
    if abs(baseline) < 1e-9:
        return None
    return (current - baseline) / baseline


def fmt_money(value: float) -> str:
    return f"{value:,.2f}"


def fmt_pct(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:.1%}"


def fmt_num(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:,.2f}"


def write_sheet(ws, rows: list[dict], columns: list[str]) -> None:
    ws.append(columns)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for row in rows:
        ws.append([row.get(col, "") for col in columns])
    ws.freeze_panes = "A2"
    widths = {}
    for col_idx, col in enumerate(columns, start=1):
        width = len(col) + 2
        for row_idx in range(2, ws.max_row + 1):
            value = ws.cell(row_idx, col_idx).value
            width = min(max(width, len(str(value or "")) + 2), 36)
        widths[col_idx] = width
    for col_idx, width in widths.items():
        ws.column_dimensions[get_column_letter(col_idx)].width = width


@dataclass
class ReportContext:
    target_day: date
    db_path: Path
    report_dir: Path
    backup_dir: Path

    @property
    def day(self) -> str:
        return self.target_day.strftime("%Y-%m-%d")

    @property
    def prev_7_start(self) -> date:
        return self.target_day - timedelta(days=7)

    @property
    def prev_7_end(self) -> date:
        return self.target_day - timedelta(days=1)

    @property
    def month_start(self) -> date:
        return self.target_day.replace(day=1)

    @property
    def month_prev_end(self) -> date:
        return self.target_day - timedelta(days=1)


class DailySkuAnalyzer:
    CANCELLED_WORDS = ("cancelled", "canceled", "取消")
    BACKUP_RE = re.compile(r"(?P<date>\d{8})_(?P<time>\d{6})_sync_wfs_inventory_(?P<store>WM_US_\d{3})\.db$")

    def __init__(self, ctx: ReportContext) -> None:
        self.ctx = ctx
        self.conn = sqlite3.connect(str(ctx.db_path))
        self.conn.row_factory = sqlite3.Row
        self.store_names = self._load_store_names()
        self.sku_info = self._load_sku_info()

    def close(self) -> None:
        self.conn.close()

    def _load_store_names(self) -> dict[str, str]:
        rows = self.conn.execute(
            "SELECT store_code, store_name FROM stores WHERE COALESCE(is_enabled, 1) <> 0"
        ).fetchall()
        return {str(r["store_code"]): str(r["store_name"]) for r in rows}

    def _load_sku_info(self) -> dict[tuple[str, str], dict]:
        info: dict[tuple[str, str], dict] = {}
        sql = """
            SELECT
                iw.store_code,
                iw.sku,
                COALESCE(iw.item_id, sm.product_id, '') AS item_id,
                COALESCE(iw.product_name_cn, sm.product_name_cn, sm.product_name_en, sm.product_name, '') AS product_name
            FROM inventory_wfs iw
            LEFT JOIN sku_master sm ON iw.sku = sm.sku
            UNION
            SELECT
                o.store_code,
                i.sku,
                COALESCE(sm.product_id, '') AS item_id,
                COALESCE(sm.product_name_cn, sm.product_name_en, sm.product_name, i.product_name, '') AS product_name
            FROM orders o
            JOIN order_items i
              ON o.store_code = i.store_code
             AND o.platform_order_id = i.platform_order_id
            LEFT JOIN sku_master sm ON i.sku = sm.sku
            WHERE TRIM(COALESCE(i.sku, '')) <> ''
        """
        for row in self.conn.execute(sql).fetchall():
            sku = normalize_sku(row["sku"])
            store_code = str(row["store_code"] or "")
            if not store_code or not sku:
                continue
            info[(store_code, sku)] = {
                "item_id": str(row["item_id"] or ""),
                "product_name": str(row["product_name"] or ""),
            }
        return info

    def _is_cancelled(self, status: str) -> bool:
        text = str(status or "").lower()
        return any(word in text for word in self.CANCELLED_WORDS)

    def load_sales_daily(self) -> dict[tuple[str, str, str], dict]:
        start_day = self.ctx.month_start.strftime("%Y-%m-%d")
        end_day = self.ctx.day
        sql = """
            SELECT
                o.store_code,
                o.store_name,
                o.platform_order_id,
                o.order_status,
                DATE(o.payment_time) AS day,
                i.sku,
                COALESCE(sm.product_id, '') AS item_id,
                COALESCE(sm.product_name_cn, sm.product_name_en, sm.product_name, i.product_name, '') AS product_name,
                COALESCE(i.quantity, 0) AS quantity,
                COALESCE(i.item_amount, 0) AS item_amount
            FROM orders o
            JOIN order_items i
              ON o.store_code = i.store_code
             AND o.platform_order_id = i.platform_order_id
            LEFT JOIN sku_master sm ON i.sku = sm.sku
            WHERE DATE(o.payment_time) >= ?
              AND DATE(o.payment_time) <= ?
              AND TRIM(COALESCE(i.sku, '')) <> ''
        """
        result: dict[tuple[str, str, str], dict] = {}
        seen_orders: dict[tuple[str, str, str], set[str]] = defaultdict(set)
        for row in self.conn.execute(sql, (start_day, end_day)).fetchall():
            if self._is_cancelled(row["order_status"]):
                continue
            sku = normalize_sku(row["sku"])
            if not sku:
                continue
            day = day_text(row["day"])
            key = (str(row["store_code"]), sku, day)
            bucket = result.setdefault(
                key,
                {
                    "store_code": str(row["store_code"]),
                    "store_name": str(row["store_name"]),
                    "sku": sku,
                    "item_id": str(row["item_id"] or ""),
                    "product_name": str(row["product_name"] or ""),
                    "day": day,
                    "orders": 0,
                    "units": 0.0,
                    "gmv": 0.0,
                },
            )
            order_id = str(row["platform_order_id"] or "")
            if order_id and order_id not in seen_orders[key]:
                seen_orders[key].add(order_id)
                bucket["orders"] += 1
            bucket["units"] += safe_float(row["quantity"])
            bucket["gmv"] += safe_float(row["item_amount"])
        return result

    def load_refund_daily(self) -> dict[tuple[str, str, str], dict]:
        start_day = self.ctx.month_start.strftime("%Y-%m-%d")
        end_day = self.ctx.day
        sql = """
            SELECT
                store_code,
                store_name,
                DATE(return_order_date) AS day,
                sku,
                COALESCE(product_name, '') AS product_name,
                COUNT(DISTINCT return_order_id) AS refund_orders,
                ROUND(COALESCE(SUM(quantity), 0), 2) AS refund_units,
                ROUND(COALESCE(SUM(total_refund_amount), 0), 2) AS refund_amount
            FROM return_order_reasons
            WHERE DATE(return_order_date) >= ?
              AND DATE(return_order_date) <= ?
              AND TRIM(COALESCE(sku, '')) <> ''
            GROUP BY store_code, store_name, DATE(return_order_date), sku, COALESCE(product_name, '')
        """
        result = {}
        for row in self.conn.execute(sql, (start_day, end_day)).fetchall():
            sku = normalize_sku(row["sku"])
            day = day_text(row["day"])
            result[(str(row["store_code"]), sku, day)] = {
                "store_code": str(row["store_code"]),
                "store_name": str(row["store_name"]),
                "sku": sku,
                "product_name": str(row["product_name"] or ""),
                "day": day,
                "refund_orders": safe_int(row["refund_orders"]),
                "refund_units": safe_float(row["refund_units"]),
                "refund_amount": safe_float(row["refund_amount"]),
            }
        return result

    def load_ad_daily(self) -> tuple[dict[tuple[str, str, str], dict], str]:
        max_date_row = self.conn.execute(
            "SELECT MAX(report_date) AS max_day FROM ad_data WHERE report_date <= ?",
            (self.ctx.day,),
        ).fetchone()
        ad_latest_day = day_text(max_date_row["max_day"])
        start_day = self.ctx.month_start.strftime("%Y-%m-%d")
        sql = """
            SELECT
                store_code,
                MAX(store_name) AS store_name,
                report_date AS day,
                COALESCE(sku, '') AS sku,
                COALESCE(item_id, '') AS item_id,
                ROUND(COALESCE(SUM(impressions), 0), 2) AS impressions,
                ROUND(COALESCE(SUM(clicks), 0), 2) AS clicks,
                ROUND(COALESCE(SUM(ad_spend), 0), 2) AS ad_spend,
                ROUND(COALESCE(SUM(ad_sales), 0), 2) AS ad_sales,
                ROUND(COALESCE(SUM(ad_orders), 0), 2) AS ad_orders
            FROM ad_data
            WHERE report_date >= ?
              AND report_date <= ?
            GROUP BY store_code, report_date, COALESCE(sku, ''), COALESCE(item_id, '')
        """
        result = {}
        for row in self.conn.execute(sql, (start_day, ad_latest_day)).fetchall():
            sku = normalize_sku(row["sku"]) or normalize_sku(row["item_id"])
            if not sku:
                continue
            day = day_text(row["day"])
            clicks = safe_float(row["clicks"])
            impressions = safe_float(row["impressions"])
            ad_orders = safe_float(row["ad_orders"])
            result[(str(row["store_code"]), sku, day)] = {
                "store_code": str(row["store_code"]),
                "store_name": str(row["store_name"]),
                "sku": sku,
                "item_id": str(row["item_id"] or ""),
                "product_name": "",
                "day": day,
                "impressions": impressions,
                "clicks": clicks,
                "ad_spend": safe_float(row["ad_spend"]),
                "ad_sales": safe_float(row["ad_sales"]),
                "ad_orders": ad_orders,
                "ctr": clicks / impressions if impressions else 0.0,
                "cvr": ad_orders / clicks if clicks else 0.0,
                "acos": safe_float(row["ad_spend"]) / safe_float(row["ad_sales"]) if safe_float(row["ad_sales"]) else None,
            }
        return result, ad_latest_day

    def _inventory_backup_files(self) -> dict[tuple[str, str], Path]:
        latest_by_day_store: dict[tuple[str, str], tuple[str, Path]] = {}
        for path in self.ctx.backup_dir.glob("*sync_wfs_inventory_*.db"):
            match = self.BACKUP_RE.match(path.name)
            if not match:
                continue
            day = datetime.strptime(match.group("date"), "%Y%m%d").date()
            if day > self.ctx.target_day:
                continue
            store_code = match.group("store")
            key = (day.strftime("%Y-%m-%d"), store_code)
            sort_key = f"{match.group('date')}_{match.group('time')}"
            prev = latest_by_day_store.get(key)
            if prev is None or sort_key > prev[0]:
                latest_by_day_store[key] = (sort_key, path)
        return {key: value[1] for key, value in latest_by_day_store.items()}

    def load_inventory_daily(self) -> tuple[dict[tuple[str, str, str], dict], str]:
        result: dict[tuple[str, str, str], dict] = {}
        backups = self._inventory_backup_files()
        month_snapshot_start = ""
        for (day, store_code), path in sorted(backups.items()):
            if day < self.ctx.month_start.strftime("%Y-%m-%d"):
                continue
            if not month_snapshot_start:
                month_snapshot_start = day
            snap_conn = sqlite3.connect(str(path))
            snap_conn.row_factory = sqlite3.Row
            try:
                rows = snap_conn.execute(
                    """
                    SELECT
                        store_code,
                        store_name,
                        sku,
                        COALESCE(item_id, '') AS item_id,
                        COALESCE(product_name_cn, '') AS product_name,
                        COALESCE(total_available_qty, available_units, 0) AS available_qty,
                        COALESCE(inbound_units, 0) AS inbound_units,
                        COALESCE(days_of_supply, 0) AS cover_days
                    FROM inventory_wfs
                    WHERE TRIM(COALESCE(sku, '')) <> ''
                    """
                ).fetchall()
                for row in rows:
                    sku = normalize_sku(row["sku"])
                    if not sku:
                        continue
                    result[(store_code, sku, day)] = {
                        "store_code": store_code,
                        "store_name": str(row["store_name"] or self.store_names.get(store_code, store_code)),
                        "sku": sku,
                        "item_id": str(row["item_id"] or ""),
                        "product_name": str(row["product_name"] or ""),
                        "day": day,
                        "available_qty": safe_float(row["available_qty"]),
                        "inbound_units": safe_float(row["inbound_units"]),
                        "cover_days": safe_float(row["cover_days"]),
                    }
            finally:
                snap_conn.close()
        return result, month_snapshot_start

    def _avg_metric(self, rows_by_day: dict[str, dict], days: list[date], field: str) -> float:
        if not days:
            return 0.0
        total = 0.0
        for d in days:
            row = rows_by_day.get(d.strftime("%Y-%m-%d"))
            total += safe_float(row.get(field) if row else 0)
        return total / len(days)

    def _avg_metric_existing_days(self, rows_by_day: dict[str, dict], days: list[date], field: str) -> tuple[float, int]:
        values = []
        for d in days:
            row = rows_by_day.get(d.strftime("%Y-%m-%d"))
            if row is None:
                continue
            values.append(safe_float(row.get(field)))
        if not values:
            return 0.0, 0
        return sum(values) / len(values), len(values)

    def build_detail_rows(self) -> tuple[list[dict], dict]:
        sales_daily = self.load_sales_daily()
        refund_daily = self.load_refund_daily()
        ad_daily, ad_latest_day = self.load_ad_daily()
        inventory_daily, inventory_month_start = self.load_inventory_daily()

        target_text = self.ctx.day
        prev_7_days = list(daterange(self.ctx.prev_7_start, self.ctx.prev_7_end))
        month_prev_days = list(daterange(self.ctx.month_start, self.ctx.month_prev_end))
        ad_target = ad_latest_day
        ad_target_dt = datetime.strptime(ad_target, "%Y-%m-%d").date() if ad_target else None
        ad_prev_7_days = list(daterange(ad_target_dt - timedelta(days=7), ad_target_dt - timedelta(days=1))) if ad_target_dt else []
        ad_month_prev_days = list(daterange(self.ctx.month_start, ad_target_dt - timedelta(days=1))) if ad_target_dt and ad_target_dt > self.ctx.month_start else []

        inventory_target_dt = self.ctx.target_day
        inv_prev_7_days = list(daterange(inventory_target_dt - timedelta(days=7), inventory_target_dt - timedelta(days=1)))
        inv_month_days = []
        if inventory_month_start:
            inv_month_days = list(daterange(datetime.strptime(inventory_month_start, "%Y-%m-%d").date(), inventory_target_dt - timedelta(days=1)))

        all_keys = set()
        for store_code, sku, _ in list(sales_daily) + list(refund_daily) + list(ad_daily) + list(inventory_daily):
            all_keys.add((store_code, sku))

        detail_rows: list[dict] = []
        summary_meta = {
            "sales_target_day": target_text,
            "refund_target_day": target_text,
            "ad_target_day": ad_target,
            "inventory_target_day": target_text,
            "inventory_month_start": inventory_month_start,
        }

        for store_code, sku in sorted(all_keys):
            info = self.sku_info.get((store_code, sku), {})
            sales_rows = {
                day: row for (s, k, day), row in sales_daily.items() if s == store_code and k == sku
            }
            refund_rows = {
                day: row for (s, k, day), row in refund_daily.items() if s == store_code and k == sku
            }
            ad_rows = {
                day: row for (s, k, day), row in ad_daily.items() if s == store_code and k == sku
            }
            inventory_rows = {
                day: row for (s, k, day), row in inventory_daily.items() if s == store_code and k == sku
            }

            sales_today = sales_rows.get(target_text, {})
            refunds_today = refund_rows.get(target_text, {})
            ad_today = ad_rows.get(ad_target, {}) if ad_target else {}
            inv_today = inventory_rows.get(target_text, {})

            gmv_today = safe_float(sales_today.get("gmv"))
            orders_today = safe_int(sales_today.get("orders"))
            units_today = safe_float(sales_today.get("units"))
            refund_amt_today = safe_float(refunds_today.get("refund_amount"))
            refund_orders_today = safe_int(refunds_today.get("refund_orders"))
            ad_spend_today = safe_float(ad_today.get("ad_spend"))
            ad_sales_today = safe_float(ad_today.get("ad_sales"))
            available_today = safe_float(inv_today.get("available_qty"))
            inbound_today = safe_float(inv_today.get("inbound_units"))
            cover_today = safe_float(inv_today.get("cover_days"))

            gmv_7d_avg = self._avg_metric(sales_rows, prev_7_days, "gmv")
            orders_7d_avg = self._avg_metric(sales_rows, prev_7_days, "orders")
            units_7d_avg = self._avg_metric(sales_rows, prev_7_days, "units")
            refund_7d_avg = self._avg_metric(refund_rows, prev_7_days, "refund_amount")
            refund_orders_7d_avg = self._avg_metric(refund_rows, prev_7_days, "refund_orders")
            ad_spend_7d_avg = self._avg_metric(ad_rows, ad_prev_7_days, "ad_spend")
            ad_sales_7d_avg = self._avg_metric(ad_rows, ad_prev_7_days, "ad_sales")
            inv_avail_7d_avg, inv_7d_days = self._avg_metric_existing_days(inventory_rows, inv_prev_7_days, "available_qty")
            inv_inbound_7d_avg, _ = self._avg_metric_existing_days(inventory_rows, inv_prev_7_days, "inbound_units")

            gmv_mtd_avg = self._avg_metric(sales_rows, month_prev_days, "gmv")
            orders_mtd_avg = self._avg_metric(sales_rows, month_prev_days, "orders")
            units_mtd_avg = self._avg_metric(sales_rows, month_prev_days, "units")
            refund_mtd_avg = self._avg_metric(refund_rows, month_prev_days, "refund_amount")
            ad_spend_mtd_avg = self._avg_metric(ad_rows, ad_month_prev_days, "ad_spend")
            ad_sales_mtd_avg = self._avg_metric(ad_rows, ad_month_prev_days, "ad_sales")
            inv_avail_mtd_avg, inv_mtd_days = self._avg_metric_existing_days(inventory_rows, inv_month_days, "available_qty")

            refund_rate_today = refund_amt_today / gmv_today if gmv_today else None
            tacos_today = ad_spend_today / gmv_today if gmv_today else None
            acos_today = ad_spend_today / ad_sales_today if ad_sales_today else None

            flags = []
            if gmv_today >= 100 and gmv_today > gmv_7d_avg * 1.3 and gmv_today > gmv_mtd_avg * 1.3:
                flags.append("销售放量")
            if gmv_7d_avg >= 50 and gmv_today < gmv_7d_avg * 0.7:
                flags.append("销售下滑")
            if refund_amt_today > 0:
                flags.append("当日退款")
            if ad_spend_today >= 5 and ad_sales_today <= 0:
                flags.append("广告空烧")
            elif acos_today is not None and acos_today >= 0.45 and ad_spend_today >= 5:
                flags.append("广告高ACOS")
            if available_today <= 0 and gmv_7d_avg > 0:
                flags.append("缺货")
            elif 0 < cover_today <= 14:
                flags.append("低库存")

            detail_rows.append(
                {
                    "store_code": store_code,
                    "store_name": self.store_names.get(store_code, store_code),
                    "sku": sku,
                    "item_id": str(info.get("item_id") or sales_today.get("item_id") or ad_today.get("item_id") or inv_today.get("item_id") or ""),
                    "product_name": str(info.get("product_name") or sales_today.get("product_name") or ad_today.get("product_name") or refunds_today.get("product_name") or inv_today.get("product_name") or ""),
                    "gmv_today": round(gmv_today, 2),
                    "orders_today": orders_today,
                    "units_today": round(units_today, 2),
                    "gmv_vs_7d_avg": round(gmv_7d_avg, 2),
                    "gmv_vs_mtd_avg": round(gmv_mtd_avg, 2),
                    "gmv_change_vs_7d": pct_change(gmv_today, gmv_7d_avg),
                    "gmv_change_vs_mtd": pct_change(gmv_today, gmv_mtd_avg),
                    "orders_vs_7d_avg": round(orders_7d_avg, 2),
                    "orders_vs_mtd_avg": round(orders_mtd_avg, 2),
                    "units_vs_7d_avg": round(units_7d_avg, 2),
                    "units_vs_mtd_avg": round(units_mtd_avg, 2),
                    "refund_amount_today": round(refund_amt_today, 2),
                    "refund_orders_today": refund_orders_today,
                    "refund_vs_7d_avg": round(refund_7d_avg, 2),
                    "refund_orders_vs_7d_avg": round(refund_orders_7d_avg, 2),
                    "refund_vs_mtd_avg": round(refund_mtd_avg, 2),
                    "refund_rate_today": refund_rate_today,
                    "ad_ref_day": ad_target,
                    "ad_spend_ref_day": round(ad_spend_today, 2),
                    "ad_sales_ref_day": round(ad_sales_today, 2),
                    "ad_orders_ref_day": round(safe_float(ad_today.get("ad_orders")), 2),
                    "impressions_ref_day": round(safe_float(ad_today.get("impressions")), 2),
                    "clicks_ref_day": round(safe_float(ad_today.get("clicks")), 2),
                    "ctr_ref_day": safe_float(ad_today.get("ctr")),
                    "cvr_ref_day": safe_float(ad_today.get("cvr")),
                    "acos_ref_day": acos_today,
                    "tacos_ref_day": tacos_today,
                    "ad_spend_vs_7d_avg": round(ad_spend_7d_avg, 2),
                    "ad_sales_vs_7d_avg": round(ad_sales_7d_avg, 2),
                    "ad_spend_vs_mtd_avg": round(ad_spend_mtd_avg, 2),
                    "ad_sales_vs_mtd_avg": round(ad_sales_mtd_avg, 2),
                    "available_qty_today": round(available_today, 2),
                    "inbound_units_today": round(inbound_today, 2),
                    "cover_days_today": round(cover_today, 2),
                    "available_vs_7d_avg": round(inv_avail_7d_avg, 2),
                    "inbound_vs_7d_avg": round(inv_inbound_7d_avg, 2),
                    "available_vs_mtd_avg": round(inv_avail_mtd_avg, 2),
                    "inventory_7d_obs_days": inv_7d_days,
                    "inventory_mtd_obs_days": inv_mtd_days,
                    "flags": "；".join(flags),
                }
            )
        return detail_rows, summary_meta

    def build_summary_rows(self, detail_rows: list[dict], summary_meta: dict) -> list[dict]:
        rows = []
        for store_code in sorted({row["store_code"] for row in detail_rows} | set(self.store_names)):
            store_rows = [row for row in detail_rows if row["store_code"] == store_code]
            if not store_rows:
                continue
            gmv_today = sum(safe_float(row["gmv_today"]) for row in store_rows)
            gmv_7d = sum(safe_float(row["gmv_vs_7d_avg"]) for row in store_rows)
            gmv_mtd = sum(safe_float(row["gmv_vs_mtd_avg"]) for row in store_rows)
            orders_today = sum(safe_float(row["orders_today"]) for row in store_rows)
            orders_7d = sum(safe_float(row["orders_vs_7d_avg"]) for row in store_rows)
            refund_today = sum(safe_float(row["refund_amount_today"]) for row in store_rows)
            ad_spend_today = sum(safe_float(row["ad_spend_ref_day"]) for row in store_rows)
            ad_sales_today = sum(safe_float(row["ad_sales_ref_day"]) for row in store_rows)
            available_today = sum(safe_float(row["available_qty_today"]) for row in store_rows)
            inbound_today = sum(safe_float(row["inbound_units_today"]) for row in store_rows)
            rows.append(
                {
                    "store_code": store_code,
                    "store_name": self.store_names.get(store_code, store_code),
                    "sales_day": summary_meta["sales_target_day"],
                    "ad_ref_day": summary_meta["ad_target_day"],
                    "inventory_day": summary_meta["inventory_target_day"],
                    "gmv_today": round(gmv_today, 2),
                    "gmv_7d_avg_total": round(gmv_7d, 2),
                    "gmv_mtd_avg_total": round(gmv_mtd, 2),
                    "gmv_change_vs_7d": pct_change(gmv_today, gmv_7d),
                    "gmv_change_vs_mtd": pct_change(gmv_today, gmv_mtd),
                    "orders_today": round(orders_today, 2),
                    "orders_7d_avg_total": round(orders_7d, 2),
                    "orders_change_vs_7d": pct_change(orders_today, orders_7d),
                    "refund_today": round(refund_today, 2),
                    "refund_rate_today": refund_today / gmv_today if gmv_today else None,
                    "ad_spend_ref_day": round(ad_spend_today, 2),
                    "ad_sales_ref_day": round(ad_sales_today, 2),
                    "acos_ref_day": ad_spend_today / ad_sales_today if ad_sales_today else None,
                    "tacos_ref_day": ad_spend_today / gmv_today if gmv_today else None,
                    "available_qty_today": round(available_today, 2),
                    "inbound_units_today": round(inbound_today, 2),
                    "active_sku_count": sum(1 for row in store_rows if safe_float(row["gmv_today"]) > 0),
                    "refund_sku_count": sum(1 for row in store_rows if safe_float(row["refund_amount_today"]) > 0),
                    "ad_sku_count": sum(1 for row in store_rows if safe_float(row["ad_spend_ref_day"]) > 0 or safe_float(row["ad_sales_ref_day"]) > 0),
                    "low_stock_sku_count": sum(1 for row in store_rows if "低库存" in str(row["flags"]) or "缺货" in str(row["flags"])),
                }
            )
        return rows

    def build_markdown(self, detail_rows: list[dict], summary_rows: list[dict], summary_meta: dict) -> str:
        all_rows = detail_rows
        total_gmv = sum(safe_float(r["gmv_today"]) for r in all_rows)
        total_gmv_7d = sum(safe_float(r["gmv_vs_7d_avg"]) for r in all_rows)
        total_gmv_mtd = sum(safe_float(r["gmv_vs_mtd_avg"]) for r in all_rows)
        total_refund = sum(safe_float(r["refund_amount_today"]) for r in all_rows)
        total_ad_spend = sum(safe_float(r["ad_spend_ref_day"]) for r in all_rows)
        total_ad_sales = sum(safe_float(r["ad_sales_ref_day"]) for r in all_rows)
        total_available = sum(safe_float(r["available_qty_today"]) for r in all_rows)
        total_inbound = sum(safe_float(r["inbound_units_today"]) for r in all_rows)

        sales_drop_rows = sorted(
            [r for r in all_rows if safe_float(r["gmv_vs_7d_avg"]) >= 50 and pct_change(safe_float(r["gmv_today"]), safe_float(r["gmv_vs_7d_avg"])) is not None],
            key=lambda r: pct_change(safe_float(r["gmv_today"]), safe_float(r["gmv_vs_7d_avg"])) or 0,
        )[:10]
        sales_growth_rows = sorted(
            [r for r in all_rows if safe_float(r["gmv_today"]) >= 50 and pct_change(safe_float(r["gmv_today"]), safe_float(r["gmv_vs_7d_avg"])) is not None],
            key=lambda r: pct_change(safe_float(r["gmv_today"]), safe_float(r["gmv_vs_7d_avg"])) or 0,
            reverse=True,
        )[:10]
        refund_rows = sorted([r for r in all_rows if safe_float(r["refund_amount_today"]) > 0], key=lambda r: safe_float(r["refund_amount_today"]), reverse=True)[:10]
        ad_rows = sorted(
            [r for r in all_rows if safe_float(r["ad_spend_ref_day"]) >= 5],
            key=lambda r: (999 if r["acos_ref_day"] is None else safe_float(r["acos_ref_day"]), safe_float(r["ad_spend_ref_day"])),
            reverse=True,
        )[:10]
        stock_rows = sorted(
            [r for r in all_rows if safe_float(r["available_qty_today"]) <= 0 or (0 < safe_float(r["cover_days_today"]) <= 14)],
            key=lambda r: (safe_float(r["cover_days_today"]) if safe_float(r["cover_days_today"]) > 0 else -1, -safe_float(r["gmv_vs_7d_avg"])),
        )[:10]

        lines = [
            f"# 4月25日 SKU维度经营分析",
            "",
            f"- 销售日：`{summary_meta['sales_target_day']}`",
            f"- 退款日：`{summary_meta['refund_target_day']}`",
            f"- 广告参考日：`{summary_meta['ad_target_day'] or '无可用广告日'}`",
            f"- 库存快照日：`{summary_meta['inventory_target_day']}`",
            f"- 库存月度趋势可回溯起点：`{summary_meta['inventory_month_start'] or '无月内快照'}`",
            "",
            "## 全店总览",
            "",
            f"- GMV：`{fmt_money(total_gmv)}`，较前7天日均 `{fmt_pct(pct_change(total_gmv, total_gmv_7d))}`，较月内日均 `{fmt_pct(pct_change(total_gmv, total_gmv_mtd))}`",
            f"- 退款金额：`{fmt_money(total_refund)}`，退款占GMV比 `{'-' if total_gmv == 0 else fmt_pct(total_refund / total_gmv)}`",
            f"- 广告花费：`{fmt_money(total_ad_spend)}`，广告销售额：`{fmt_money(total_ad_sales)}`，整体ACOS `{'-' if total_ad_sales == 0 else fmt_pct(total_ad_spend / total_ad_sales)}`，TACOS `{'-' if total_gmv == 0 else fmt_pct(total_ad_spend / total_gmv)}`",
            f"- 可售库存：`{fmt_num(total_available)}`，在途：`{fmt_num(total_inbound)}`",
            "",
            "## 店铺小结",
            "",
            "| 店铺 | GMV | vs前7天 | vs月均 | 退款 | 广告花费 | 广告销售 | 可售库存 | 低库存SKU |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for row in summary_rows:
            lines.append(
                f"| {row['store_name']} | {fmt_money(safe_float(row['gmv_today']))} | {fmt_pct(row['gmv_change_vs_7d'])} | {fmt_pct(row['gmv_change_vs_mtd'])} | "
                f"{fmt_money(safe_float(row['refund_today']))} | {fmt_money(safe_float(row['ad_spend_ref_day']))} | {fmt_money(safe_float(row['ad_sales_ref_day']))} | "
                f"{fmt_num(safe_float(row['available_qty_today']))} | {safe_int(row['low_stock_sku_count'])} |"
            )

        def append_rank_section(title: str, rows: list[dict], builder):
            lines.extend(["", f"## {title}", ""])
            if not rows:
                lines.append("- 无")
                return
            for idx, row in enumerate(rows, start=1):
                lines.append(f"{idx}. {builder(row)}")

        append_rank_section(
            "销售下滑SKU",
            sales_drop_rows,
            lambda r: f"{r['store_name']} | `{r['sku']}` | 当日GMV `{fmt_money(safe_float(r['gmv_today']))}`，前7天日均 `{fmt_money(safe_float(r['gmv_vs_7d_avg']))}`，变化 `{fmt_pct(r['gmv_change_vs_7d'])}` | {r['flags'] or '无标签'}",
        )
        append_rank_section(
            "销售增长SKU",
            sales_growth_rows,
            lambda r: f"{r['store_name']} | `{r['sku']}` | 当日GMV `{fmt_money(safe_float(r['gmv_today']))}`，前7天日均 `{fmt_money(safe_float(r['gmv_vs_7d_avg']))}`，变化 `{fmt_pct(r['gmv_change_vs_7d'])}` | {r['flags'] or '无标签'}",
        )
        append_rank_section(
            "退款关注SKU",
            refund_rows,
            lambda r: f"{r['store_name']} | `{r['sku']}` | 当日退款 `{fmt_money(safe_float(r['refund_amount_today']))}`，退款单量 `{safe_int(r['refund_orders_today'])}`，前7天日均退款 `{fmt_money(safe_float(r['refund_vs_7d_avg']))}`",
        )
        append_rank_section(
            "广告低效SKU",
            ad_rows,
            lambda r: f"{r['store_name']} | `{r['sku']}` | 花费 `{fmt_money(safe_float(r['ad_spend_ref_day']))}`，广告销售 `{fmt_money(safe_float(r['ad_sales_ref_day']))}`，ACOS `{fmt_pct(r['acos_ref_day'])}` | {r['flags'] or '无标签'}",
        )
        append_rank_section(
            "库存风险SKU",
            stock_rows,
            lambda r: f"{r['store_name']} | `{r['sku']}` | 可售 `{fmt_num(safe_float(r['available_qty_today']))}`，在途 `{fmt_num(safe_float(r['inbound_units_today']))}`，覆盖天数 `{fmt_num(safe_float(r['cover_days_today']))}`，前7天日均GMV `{fmt_money(safe_float(r['gmv_vs_7d_avg']))}` | {r['flags'] or '无标签'}",
        )

        lines.extend(
            [
                "",
                "## 口径说明",
                "",
                "- 销售、退款按 2026-04-25 当日口径统计。",
                f"- 广告按数据库可用的最新归因日 `{summary_meta['ad_target_day'] or '无'}` 统计，并与其前7天及4月月内日均比较。",
                f"- 库存按 2026-04-25 当日最后一次同步备份统计；月内库存趋势仅能回溯到 `{summary_meta['inventory_month_start'] or '无可用快照'}`。",
                "- 前7天对比均为不含4月25日的前7个自然日日均值；月度对比均为4月1日至4月24日日均值。",
            ]
        )
        return "\n".join(lines)

    def export(self) -> tuple[Path, Path]:
        detail_rows, meta = self.build_detail_rows()
        summary_rows = self.build_summary_rows(detail_rows, meta)
        report_text = self.build_markdown(detail_rows, summary_rows, meta)

        self.ctx.report_dir.mkdir(parents=True, exist_ok=True)
        sku_count = len({str(row.get("sku", "")).strip() for row in detail_rows if str(row.get("sku", "")).strip()})
        xlsx_path = build_spreadsheet_path(self.ctx.report_dir, "sku_analysis", self.ctx.target_day, sku_count)
        md_path = xlsx_path.with_suffix(".md")
        md_path.write_text(report_text, encoding="utf-8")

        wb = Workbook()
        ws = wb.active
        ws.title = "summary"
        write_sheet(ws, summary_rows, list(summary_rows[0].keys()) if summary_rows else ["store_code"])
        detail_ws = wb.create_sheet("sku_detail")
        write_sheet(detail_ws, detail_rows, list(detail_rows[0].keys()) if detail_rows else ["store_code", "sku"])
        wb.save(xlsx_path)
        return md_path, xlsx_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Walmart daily SKU analysis report.")
    parser.add_argument("--date", default="2026-04-25", help="Target day in YYYY-MM-DD format.")
    args = parser.parse_args()

    target_day = datetime.strptime(args.date, "%Y-%m-%d").date()
    ctx = ReportContext(
        target_day=target_day,
        db_path=DB_PATH,
        report_dir=REPORT_DIR,
        backup_dir=BACKUP_DIR,
    )
    analyzer = DailySkuAnalyzer(ctx)
    try:
        md_path, xlsx_path = analyzer.export()
    finally:
        analyzer.close()
    print(md_path)
    print(xlsx_path)


if __name__ == "__main__":
    main()
