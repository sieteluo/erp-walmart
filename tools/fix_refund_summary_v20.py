from __future__ import annotations

from pathlib import Path
import re

import pandas as pd
from openpyxl import load_workbook


ROOT_BASE = Path(r"D:\Lucas")
INPUT_REPORT = "monthly_report_20260430_146sku_v19.xlsx"
OUTPUT_REPORT = "monthly_report_20260430_146sku_v20.xlsx"

COL_STORE = "store_code"
COL_STORE_NAME = "store_name"
COL_ORDER_DATE = "订单日期"
COL_PO = "PO号"
COL_LINE = "PO行号"
COL_SKU = "SKU"
COL_QTY = "数量"
COL_ORDER_UNSELLABLE = "不可售货损"

COL_SKU_UNIT_PRODUCT = "单件产品成本"
COL_SKU_UNIT_FIRST = "单件头程"
COL_SKU_UNIT_TAIL = "单件真实WFS尾程"

COL_SUMMARY_GMV = "销售收入(GMV)"
COL_SUMMARY_PRODUCT = "产品成本"
COL_SUMMARY_FIRST = "头程"
COL_SUMMARY_TAIL = "WFS尾程"
COL_SUMMARY_COMMISSION = "平台佣金"
COL_SUMMARY_AD = "广告费"
COL_SUMMARY_REFUND = "退款"
COL_SUMMARY_UNSELLABLE = "不可售货损"
COL_SUMMARY_CUR_REFUND = "4月退款"
COL_SUMMARY_HIS_REFUND = "其他月份退款"
COL_SUMMARY_CUR_UNSELLABLE = "4月不可售货损"
COL_SUMMARY_HIS_UNSELLABLE = "其他月份不可售货损"
COL_SUMMARY_STORAGE = "仓储费"
COL_SUMMARY_TAX = "税费"
COL_SUMMARY_REVIEW = "测评成本"
COL_SUMMARY_PROFIT = "真实利润"
COL_SUMMARY_COMMISSION_PROFIT = "提成利润"

APRIL_START = pd.Timestamp("2026-04-01")
APRIL_END = pd.Timestamp("2026-04-30 23:59:59")


def find_april_root() -> Path:
    return next(
        p for p in ROOT_BASE.iterdir() if "walmart" in p.name.lower() and ord(p.name[0]) == 0x56DB
    )


def find_march_root() -> Path:
    return next(
        p for p in ROOT_BASE.iterdir() if "walmart" in p.name.lower() and ord(p.name[0]) == 0x4E09
    )


def norm_text(value) -> str:
    if pd.isna(value):
        return ""
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text


def to_num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").fillna(0.0)


def money(value) -> float:
    if pd.isna(value):
        return 0.0
    text = str(value).replace("$", "").replace(",", "").strip()
    try:
        return float(text)
    except Exception:
        return 0.0


def load_order_sources(april_root: Path, march_root: Path) -> pd.DataFrame:
    files: list[tuple[str, Path]] = []
    files.extend(("WM_US_001", p) for p in sorted((april_root / "YM").glob("PO_Data*.xlsx")))
    files.append(("WM_US_002", april_root / "peluomoz" / "订单.xlsx"))
    files.extend(("WM_US_001", p) for p in sorted((march_root / "YM").glob("orders-*.xlsx")))
    files.extend(("WM_US_002", p) for p in sorted((march_root / "peluomoz").glob("orders-*.xlsx")))

    rows: list[pd.DataFrame] = []
    for store_code, path in files:
        df = pd.read_excel(path)
        if not {"PO#", "Line#", "Order Date", "SKU", "Qty"}.issubset(df.columns):
            continue
        tmp = df[["PO#", "Line#", "Order Date", "SKU", "Qty"]].copy()
        tmp.columns = ["po", "line", "order_date", "sku", "qty"]
        tmp["store_code"] = store_code
        rows.append(tmp)

    orders = pd.concat(rows, ignore_index=True)
    orders["po_key"] = orders["po"].map(norm_text)
    orders["line_key"] = orders["line"].map(norm_text)
    orders["order_date"] = pd.to_datetime(orders["order_date"], errors="coerce")
    orders["qty"] = to_num(orders["qty"])
    orders = orders.dropna(subset=["order_date"])
    orders = orders[orders["po_key"] != ""]
    orders = orders.sort_values("order_date").drop_duplicates(
        ["store_code", "po_key", "line_key"], keep="first"
    )
    orders["order_month"] = orders["order_date"].dt.strftime("%Y-%m")
    return orders[["store_code", "po_key", "line_key", "order_date", "order_month", "sku", "qty"]].copy()


def load_refunds(folder: Path) -> pd.DataFrame:
    refund_file = next(p for p in folder.iterdir() if p.suffix == ".xlsx" and "Return_Orders" in p.name)
    df = pd.read_excel(refund_file)
    df["po_key"] = df["PO_NO"].map(norm_text)
    df["line_key"] = df["PO_LINE_NO"].map(norm_text)
    df["refund_amount"] = df["TOTAL_REFUND_AMOUNT"].map(money)
    df["status_time"] = pd.to_datetime(df["CURRENT_STATUS_TIME"], errors="coerce", utc=True).dt.tz_localize(None)
    df["status_norm"] = df["CURRENT_STATUS"].astype(str).str.lower()
    df = df[(df["status_time"] >= APRIL_START) & (df["status_time"] <= APRIL_END)]
    df = df[df["status_norm"].str.contains(r"refunded|refund now", na=False)].copy()
    df = df[(df["po_key"] != "") & (df["refund_amount"] != 0)]
    return df.drop_duplicates(["po_key", "line_key", "refund_amount", "status_time", "CURRENT_STATUS"])


def load_order_unsellable_map(report_path: Path) -> dict[tuple[str, str, str], float]:
    df = pd.read_excel(report_path, sheet_name="order_profit_detail")
    df = df.iloc[1:].copy()
    df["po_key"] = df[COL_PO].map(norm_text)
    df["line_key"] = df[COL_LINE].map(norm_text)
    df["unsellable_cost"] = to_num(df[COL_ORDER_UNSELLABLE])
    grouped = (
        df.sort_values([COL_STORE, "po_key", "line_key"])
        .drop_duplicates([COL_STORE, "po_key", "line_key"], keep="first")
    )
    return grouped.set_index([COL_STORE, "po_key", "line_key"])["unsellable_cost"].to_dict()


def load_sku_fallback_unit_costs(report_path: Path) -> dict[tuple[str, str], float]:
    df = pd.read_excel(report_path, sheet_name="sku_detail")
    df = df.iloc[1:].copy()
    df[COL_SKU_UNIT_PRODUCT] = to_num(df[COL_SKU_UNIT_PRODUCT])
    df[COL_SKU_UNIT_FIRST] = to_num(df[COL_SKU_UNIT_FIRST])
    df[COL_SKU_UNIT_TAIL] = to_num(df[COL_SKU_UNIT_TAIL])
    df["fallback_unsellable_unit"] = (
        df[COL_SKU_UNIT_PRODUCT] + df[COL_SKU_UNIT_FIRST] + df[COL_SKU_UNIT_TAIL]
    ).round(4)
    return df.set_index([COL_STORE, COL_SKU])["fallback_unsellable_unit"].to_dict()


def build_store_payload(report_path: Path, april_root: Path, march_root: Path) -> dict[str, dict[str, float]]:
    order_source = load_order_sources(april_root, march_root)
    order_map = order_source.set_index(["store_code", "po_key", "line_key"]).to_dict("index")
    order_unsellable_map = load_order_unsellable_map(report_path)
    sku_unit_fallback = load_sku_fallback_unit_costs(report_path)

    summary: dict[str, dict[str, float]] = {
        "WM_US_001": {"cur_refund": 0.0, "his_refund": 0.0, "cur_unsellable": 0.0, "his_unsellable": 0.0},
        "WM_US_002": {"cur_refund": 0.0, "his_refund": 0.0, "cur_unsellable": 0.0, "his_unsellable": 0.0},
    }

    for store_code, folder_name in [("WM_US_001", "YM"), ("WM_US_002", "peluomoz")]:
        refunds = load_refunds(april_root / folder_name)
        for row in refunds.itertuples(index=False):
            key = (store_code, row.po_key, row.line_key)
            source = order_map.get(key, {})
            order_month = str(source.get("order_month") or "")
            bucket_prefix = "cur" if order_month == "2026-04" else "his"
            summary[store_code][f"{bucket_prefix}_refund"] += float(row.refund_amount)

            if key in order_unsellable_map:
                unsellable = float(order_unsellable_map[key])
            else:
                sku = str(source.get("sku") or "").strip()
                qty = float(source.get("qty") or 0.0)
                unit_cost = float(sku_unit_fallback.get((store_code, sku), 0.0))
                unsellable = round(unit_cost * qty, 2)
            summary[store_code][f"{bucket_prefix}_unsellable"] += unsellable

    for store_code, payload in summary.items():
        for key in payload:
            payload[key] = round(float(payload[key]), 2)
        payload["refund_total"] = round(payload["cur_refund"] + payload["his_refund"], 2)
        payload["unsellable_total"] = round(payload["cur_unsellable"] + payload["his_unsellable"], 2)
    return summary


def update_summary_sheet(wb, payload_map: dict[str, dict[str, float]]) -> None:
    ws = wb["store_summary"]
    headers = [ws.cell(row=1, column=i).value for i in range(1, ws.max_column + 1)]
    if COL_SUMMARY_CUR_REFUND not in headers:
        insert_at = headers.index(COL_SUMMARY_UNSELLABLE) + 2
        ws.insert_cols(insert_at, amount=4)
        new_headers = [
            COL_SUMMARY_CUR_REFUND,
            COL_SUMMARY_HIS_REFUND,
            COL_SUMMARY_CUR_UNSELLABLE,
            COL_SUMMARY_HIS_UNSELLABLE,
        ]
        for offset, header in enumerate(new_headers):
            ws.cell(row=1, column=insert_at + offset, value=header)
    headers = [ws.cell(row=1, column=i).value for i in range(1, ws.max_column + 1)]
    idx = {header: i + 1 for i, header in enumerate(headers)}

    note_updates = {
        COL_SUMMARY_REFUND: "展示列; 2026-04实际发生退款总额, 含当月订单与历史订单",
        COL_SUMMARY_UNSELLABLE: "利润列; 2026-04所有实际退款对应不可售货损合计",
        COL_SUMMARY_CUR_REFUND: "展示列; 原订单下单时间在2026-04且退款发生在2026-04的退款金额",
        COL_SUMMARY_HIS_REFUND: "展示列; 原订单下单时间不在2026-04但退款发生在2026-04的退款金额",
        COL_SUMMARY_CUR_UNSELLABLE: "利润拆分; 当月订单当月退款对应不可售货损",
        COL_SUMMARY_HIS_UNSELLABLE: "利润拆分; 历史订单当月退款对应不可售货损, 无订单明细时按SKU产品+头程+尾程估算",
        COL_SUMMARY_PROFIT: "GMV-产品成本-头程-WFS尾程-平台佣金-广告费-不可售货损-仓储费-税费-测评成本",
    }
    for header, note in note_updates.items():
        if header in idx:
            ws.cell(row=2, column=idx[header], value=note)

    for row_idx in range(3, ws.max_row + 1):
        store_code = str(ws.cell(row=row_idx, column=idx[COL_STORE]).value or "").strip()
        if not store_code:
            continue
        payload = payload_map.get(store_code)
        if not payload:
            continue

        ws.cell(row=row_idx, column=idx[COL_SUMMARY_REFUND], value=payload["refund_total"])
        ws.cell(row=row_idx, column=idx[COL_SUMMARY_UNSELLABLE], value=payload["unsellable_total"])
        ws.cell(row=row_idx, column=idx[COL_SUMMARY_CUR_REFUND], value=payload["cur_refund"])
        ws.cell(row=row_idx, column=idx[COL_SUMMARY_HIS_REFUND], value=payload["his_refund"])
        ws.cell(row=row_idx, column=idx[COL_SUMMARY_CUR_UNSELLABLE], value=payload["cur_unsellable"])
        ws.cell(row=row_idx, column=idx[COL_SUMMARY_HIS_UNSELLABLE], value=payload["his_unsellable"])

        gmv = money(ws.cell(row=row_idx, column=idx[COL_SUMMARY_GMV]).value)
        product = money(ws.cell(row=row_idx, column=idx[COL_SUMMARY_PRODUCT]).value)
        first = money(ws.cell(row=row_idx, column=idx[COL_SUMMARY_FIRST]).value)
        tail = money(ws.cell(row=row_idx, column=idx[COL_SUMMARY_TAIL]).value)
        commission = money(ws.cell(row=row_idx, column=idx[COL_SUMMARY_COMMISSION]).value)
        ad = money(ws.cell(row=row_idx, column=idx[COL_SUMMARY_AD]).value)
        storage = money(ws.cell(row=row_idx, column=idx[COL_SUMMARY_STORAGE]).value)
        tax = money(ws.cell(row=row_idx, column=idx[COL_SUMMARY_TAX]).value)
        review = money(ws.cell(row=row_idx, column=idx[COL_SUMMARY_REVIEW]).value)
        profit = round(
            gmv - product - first - tail - commission - ad - payload["unsellable_total"] - storage - tax - review,
            2,
        )
        ws.cell(row=row_idx, column=idx[COL_SUMMARY_PROFIT], value=profit)
        if COL_SUMMARY_COMMISSION_PROFIT in idx:
            ws.cell(row=row_idx, column=idx[COL_SUMMARY_COMMISSION_PROFIT], value=profit)


def main() -> None:
    april_root = find_april_root()
    march_root = find_march_root()
    input_path = april_root / INPUT_REPORT
    output_path = april_root / OUTPUT_REPORT
    payload_map = build_store_payload(input_path, april_root, march_root)

    wb = load_workbook(input_path)
    update_summary_sheet(wb, payload_map)
    wb.save(output_path)

    for store_code, payload in payload_map.items():
        print(
            store_code,
            payload["refund_total"],
            payload["unsellable_total"],
            payload["cur_refund"],
            payload["his_refund"],
            payload["cur_unsellable"],
            payload["his_unsellable"],
        )
    print(output_path)


if __name__ == "__main__":
    main()
