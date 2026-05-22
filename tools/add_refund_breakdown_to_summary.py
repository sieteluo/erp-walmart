from __future__ import annotations

from pathlib import Path

import pandas as pd
from openpyxl import load_workbook


ROOT_BASE = Path(r"D:\Lucas")
INPUT_REPORT = "monthly_report_20260430_146sku_v18.xlsx"
OUTPUT_REPORT = "monthly_report_20260430_146sku_v19.xlsx"

COL_PO = "PO号"
COL_LINE = "PO行号"
COL_STORE = "store_code"
COL_PRODUCT = "产品成本合计"
COL_FIRST = "头程合计"
COL_TAIL = "尾程成本合计"
COL_AD = "订单广告费"
COL_SEM = "SEM分摊"
COL_STORAGE = "订单仓储分摊"
COL_TAX = "订单税费分摊"
COL_REVIEW = "订单测评分摊"

NEW_HEADERS = [
    "4月退款",
    "其他月份退款",
    "4月不可售货损",
    "其他月份不可售货损",
]

NEW_NOTES = {
    "4月退款": "展示列; 退款状态时间在2026-04的退款金额",
    "其他月份退款": "展示列; 非2026-04但能匹配4月订单的退款金额",
    "4月不可售货损": "展示列; 4月退款对应订单总成本减平台佣金口径",
    "其他月份不可售货损": "展示列; 其他月份退款对应订单总成本减平台佣金口径",
}


def find_april_root() -> Path:
    return next(
        p for p in ROOT_BASE.iterdir() if "walmart" in p.name.lower() and ord(p.name[0]) == 0x56DB
    )


def norm_text(value) -> str:
    if pd.isna(value):
        return ""
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text


def money(value) -> float:
    if pd.isna(value):
        return 0.0
    text = str(value).replace("$", "").replace(",", "").strip()
    try:
        return float(text)
    except Exception:
        return 0.0


def load_refund_file(folder: Path) -> pd.DataFrame:
    refund_file = next(p for p in folder.iterdir() if p.suffix == ".xlsx" and "Return_Orders" in p.name)
    df = pd.read_excel(refund_file)
    df["po_key"] = df["PO_NO"].map(norm_text)
    df["line_key"] = df["PO_LINE_NO"].map(norm_text)
    df["refund_amount"] = df["TOTAL_REFUND_AMOUNT"].map(money)
    df["status_norm"] = (
        df["CURRENT_STATUS"].astype(str).str.extract(r"^(Refunded|Cancelled|Initiated)", expand=False).fillna("Other")
    )
    df = df[df["status_norm"] == "Refunded"].copy()
    return df


def load_order_sources() -> dict[tuple[str, str, str], dict[str, object]]:
    base = ROOT_BASE
    april_root = find_april_root()
    march_root = next(
        p for p in base.iterdir() if "walmart" in p.name.lower() and ord(p.name[0]) == 0x4E09
    )

    sources: list[tuple[str, Path]] = []

    ym_april = april_root / "YM"
    sources.extend(("WM_US_001", p) for p in ym_april.iterdir() if p.suffix == ".xlsx" and "PO_Data" in p.name)
    pel_april = april_root / "peluomoz"
    sources.extend(
        ("WM_US_002", p)
        for p in pel_april.iterdir()
        if p.suffix == ".xlsx" and p.name == "订单.xlsx"
    )

    ym_march = march_root / "YM"
    sources.extend(
        ("WM_US_001", p)
        for p in ym_march.iterdir()
        if p.suffix == ".xlsx" and p.name.startswith("orders-")
    )
    pel_march = march_root / "peluomoz"
    sources.extend(
        ("WM_US_002", p)
        for p in pel_march.iterdir()
        if p.suffix == ".xlsx" and p.name.startswith("orders-")
    )

    mapping: dict[tuple[str, str, str], dict[str, object]] = {}
    for store_code, path in sources:
        df = pd.read_excel(path)
        cols = set(df.columns)
        if {"PO#", "Line#", "Order Date"}.issubset(cols):
            po_col = "PO#"
            line_col = "Line#"
            date_col = "Order Date"
        else:
            continue
        if "Item Cost" not in cols or "Qty" not in cols:
            continue
        df["po_key"] = df[po_col].map(norm_text)
        df["line_key"] = df[line_col].map(norm_text)
        df["order_date"] = pd.to_datetime(df[date_col], errors="coerce")
        df["order_month"] = df["order_date"].dt.strftime("%Y-%m")
        df["cost_basis"] = (
            pd.to_numeric(df["Item Cost"], errors="coerce").fillna(0.0)
            * pd.to_numeric(df["Qty"], errors="coerce").fillna(0.0)
        ).round(2)
        for row in df.itertuples(index=False):
            key = (store_code, row.po_key, row.line_key)
            if not row.po_key or not row.line_key:
                continue
            existing = mapping.get(key)
            if existing is None or (
                pd.notna(row.order_date)
                and (existing.get("order_date") is None or row.order_date > existing.get("order_date"))
            ):
                mapping[key] = {
                    "order_month": row.order_month if isinstance(row.order_month, str) else "",
                    "order_date": row.order_date,
                    "cost_basis": float(row.cost_basis or 0.0),
                }
    return mapping


def build_breakdown(root: Path) -> dict[str, dict[str, float]]:
    report_path = root / INPUT_REPORT
    order_detail = pd.read_excel(report_path, sheet_name="order_profit_detail", skiprows=[1])
    for col in [COL_PRODUCT, COL_FIRST, COL_TAIL, COL_AD, COL_SEM, COL_STORAGE, COL_TAX, COL_REVIEW]:
        order_detail[col] = pd.to_numeric(order_detail[col], errors="coerce").fillna(0.0)
    order_detail["po_key"] = order_detail[COL_PO].map(norm_text)
    order_detail["line_key"] = order_detail[COL_LINE].map(norm_text)
    order_detail["unsellable_cost_basis"] = (
        order_detail[COL_PRODUCT]
        + order_detail[COL_FIRST]
        + order_detail[COL_TAIL]
        + order_detail[COL_AD]
        + order_detail[COL_SEM]
        + order_detail[COL_STORAGE]
        + order_detail[COL_TAX]
        + order_detail[COL_REVIEW]
    ).round(2)

    line_cost_map = (
        order_detail.groupby([COL_STORE, "po_key", "line_key"], dropna=False)["unsellable_cost_basis"].first().to_dict()
    )
    order_source_map = load_order_sources()

    summary: dict[str, dict[str, float]] = {
        "WM_US_001": {"april_refund": 0.0, "other_refund": 0.0, "april_unsellable": 0.0, "other_unsellable": 0.0},
        "WM_US_002": {"april_refund": 0.0, "other_refund": 0.0, "april_unsellable": 0.0, "other_unsellable": 0.0},
    }

    for store_code, folder_name in [("WM_US_001", "YM"), ("WM_US_002", "peluomoz")]:
        refund_rows = load_refund_file(root / folder_name)
        # Deduplicate same line within the same month bucket so unsellable only counts once.
        refund_rows = (
            refund_rows.groupby(["po_key", "line_key"], dropna=False)
            .agg(refund_amount=("refund_amount", "sum"))
            .reset_index()
        )
        for row in refund_rows.itertuples(index=False):
            key = (store_code, row.po_key, row.line_key)
            source = order_source_map.get(key, {})
            order_month = str(source.get("order_month") or "")
            unsellable = float(line_cost_map.get(key, float(source.get("cost_basis") or 0.0)))
            bucket = "2026-04" if order_month == "2026-04" else "other"
            if bucket == "2026-04":
                summary[store_code]["april_refund"] += float(row.refund_amount)
                summary[store_code]["april_unsellable"] += unsellable
            else:
                summary[store_code]["other_refund"] += float(row.refund_amount)
                summary[store_code]["other_unsellable"] += unsellable
    return summary


def main() -> None:
    root = find_april_root()
    input_path = root / INPUT_REPORT
    output_path = root / OUTPUT_REPORT
    summary_data = build_breakdown(root)

    wb = load_workbook(input_path)
    ws = wb["store_summary"]
    headers = [ws.cell(row=1, column=i).value for i in range(1, ws.max_column + 1)]

    if "4月退款" not in headers:
        insert_at = headers.index("不可售货损") + 2  # insert after 不可售货损
        ws.insert_cols(insert_at, amount=4)
        for offset, header in enumerate(NEW_HEADERS):
            ws.cell(row=1, column=insert_at + offset, value=header)
            ws.cell(row=2, column=insert_at + offset, value=NEW_NOTES[header])

    # Re-read headers after insertion.
    headers = [ws.cell(row=1, column=i).value for i in range(1, ws.max_column + 1)]
    header_idx = {header: idx + 1 for idx, header in enumerate(headers)}
    store_col = header_idx["store_code"]

    for row_idx in range(3, ws.max_row + 1):
        store_code = str(ws.cell(row=row_idx, column=store_col).value or "").strip()
        payload = summary_data.get(
            store_code,
            {"april_refund": 0.0, "other_refund": 0.0, "april_unsellable": 0.0, "other_unsellable": 0.0},
        )
        ws.cell(row=row_idx, column=header_idx["4月退款"], value=round(payload["april_refund"], 2))
        ws.cell(row=row_idx, column=header_idx["其他月份退款"], value=round(payload["other_refund"], 2))
        ws.cell(row=row_idx, column=header_idx["4月不可售货损"], value=round(payload["april_unsellable"], 2))
        ws.cell(row=row_idx, column=header_idx["其他月份不可售货损"], value=round(payload["other_unsellable"], 2))

    wb.save(output_path)
    print(output_path)


if __name__ == "__main__":
    main()
