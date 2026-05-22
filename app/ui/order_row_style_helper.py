from __future__ import annotations

import re
from datetime import datetime, timedelta

from PySide6.QtGui import QBrush, QColor


def safe_float(value) -> float:
    try:
        if value in ("", None):
            return 0.0
        return float(str(value).strip().replace(",", ""))
    except Exception:
        return 0.0


def contains_any(text: str, keywords: list[str]) -> bool:
    normalized = str(text or "").strip().lower()
    return any(keyword in normalized for keyword in keywords)


def parse_datetime(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def is_refund_order(row: dict) -> bool:
    refund_keywords = ["\u9000\u6b3e", "refund", "refunded", "return", "returned"]
    return (
        contains_any(row.get("order_status", ""), refund_keywords)
        or contains_any(row.get("order_type", ""), refund_keywords)
    )


def is_cancelled_order(row: dict) -> bool:
    cancelled_keywords = ["cancelled", "canceled", "\u53d6\u6d88", "\u5df2\u53d6\u6d88"]
    return contains_any(row.get("order_status", ""), cancelled_keywords)


def is_seller_fulfilled_without_tracking(row: dict) -> bool:
    if is_cancelled_order(row):
        return False
    order_type = str(row.get("order_type", "") or "").replace(" ", "").lower()
    tracking_number = str(row.get("tracking_number", "") or "").strip()
    return order_type == "sellerfulfilled" and not tracking_number


def is_order_overdue_without_tracking(row: dict, now: datetime | None = None) -> bool:
    if is_cancelled_order(row):
        return False
    order_type = str(row.get("order_type", "") or "").replace(" ", "").lower()
    if order_type == "wfsfulfilled":
        return False
    tracking_number = str(row.get("tracking_number", "") or "").strip()
    if tracking_number:
        return False
    payment_time = parse_datetime(row.get("payment_time", ""))
    if payment_time is None:
        return False
    current_time = now or datetime.utcnow()
    return current_time - payment_time > timedelta(days=2)


def is_wfs_grace_period_without_tracking(row: dict, now: datetime | None = None) -> bool:
    if is_cancelled_order(row):
        return False
    order_type = str(row.get("order_type", "") or "").replace(" ", "").lower()
    if order_type != "wfsfulfilled":
        return False
    tracking_number = str(row.get("tracking_number", "") or "").strip()
    if tracking_number:
        return False
    payment_time = parse_datetime(row.get("payment_time", ""))
    if payment_time is None:
        return False
    current_time = now or datetime.utcnow()
    return current_time - payment_time <= timedelta(days=2)


def needs_sku_cn_name(row: dict) -> bool:
    sku = str(row.get("sku", "") or "").strip()
    if not sku:
        return False
    product_name_cn = str(row.get("product_name_cn", "") or "").strip()
    if product_name_cn:
        return False
    product_name = str(row.get("product_name", "") or "").strip()
    if not product_name:
        return True
    if re.search(r"[\u4e00-\u9fff]", product_name):
        return False
    return re.search(r"\bYM[-_\s]*[A-Z0-9]+\b", product_name, flags=re.IGNORECASE) is None


def needs_sku_product_cost(row: dict) -> bool:
    sku = str(row.get("sku", "") or "").strip()
    if not sku:
        return False
    return safe_float(row.get("unit_product_cost_usd", 0)) <= 0


def apply_row_colors(order_table, row_idx: int, bg_color: str, fg_color: str) -> None:
    row_bg = QColor(bg_color)
    row_fg = QColor(fg_color)
    for col_idx in range(order_table.columnCount()):
        item = order_table.item(row_idx, col_idx)
        if item is None:
            continue
        item.setBackground(row_bg)
        item.setForeground(row_fg)


def reset_row_colors(order_table, row_idx: int) -> None:
    default_brush = QBrush()
    for col_idx in range(order_table.columnCount()):
        item = order_table.item(row_idx, col_idx)
        if item is None:
            continue
        item.setBackground(default_brush)
        item.setForeground(default_brush)


def apply_order_highlight(order_table, row_idx: int, row: dict):
    order_id_item = order_table.item(row_idx, 5)
    if order_id_item is None:
        return

    reset_row_colors(order_table, row_idx)

    tracking_number = str(row.get("tracking_number", "") or "").strip()
    estimated_profit = safe_float(row.get("estimated_profit", 0))

    if needs_sku_cn_name(row):
        apply_row_colors(order_table, row_idx, "#fecdca", "#b42318")
        return

    if needs_sku_product_cost(row):
        apply_row_colors(order_table, row_idx, "#fef3c7", "#b54708")
        return

    if estimated_profit < 0:
        order_id_item.setBackground(QColor("#d92d20"))
        order_id_item.setForeground(QColor("#ffffff"))
        return

    if is_cancelled_order(row):
        return

    if is_seller_fulfilled_without_tracking(row):
        order_id_item.setForeground(QColor("#d92d20"))
        return

    if is_refund_order(row):
        order_id_item.setForeground(QColor("#d92d20"))
        return

    if is_order_overdue_without_tracking(row):
        apply_row_colors(order_table, row_idx, "#fecdca", "#b42318")
        return

    if is_wfs_grace_period_without_tracking(row):
        return

    if not tracking_number:
        order_id_item.setForeground(QColor("#f5b301"))
