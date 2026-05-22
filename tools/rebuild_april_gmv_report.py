from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd


ROOT_BASE = Path(r"D:\Lucas")
APRIL_FOLDER_PREFIX_CODEPOINT = 0x56DB  # 四
SOURCE_FILENAME = "monthly_report_20260430_146sku_v8.xlsx"
TARGET_FILENAME = "monthly_report_20260430_146sku_v9.xlsx"
US002_TARGET_FILENAME = "monthly_report_20260430_26sku_v2.xlsx"

STORE_GMV = {
    "WM_US_001": 88250.83,
    "WM_US_002": 7797.21,
}

COL_ORDER_NO = "\u8ba2\u5355\u53f7"
COL_PO_NO = "PO\u53f7"
COL_PO_LINE_NO = "PO\u884c\u53f7"
COL_ORDER_DATE = "\u8ba2\u5355\u65e5\u671f"
COL_FULFILLMENT = "Fulfillment\u7c7b\u578b"
COL_SKU_NAME_CN = "SKU\u4e2d\u6587\u54c1\u540d"
COL_QTY = "\u6570\u91cf"
COL_GMV = "GMV\u6536\u5165"
COL_UNIT_PRODUCT_COST = "\u5355\u4ef6\u4ea7\u54c1\u6210\u672c"
COL_PRODUCT_COST = "\u4ea7\u54c1\u6210\u672c\u5408\u8ba1"
COL_UNIT_FIRST_LEG = "\u5355\u4ef6\u5934\u7a0b"
COL_FIRST_LEG = "\u5934\u7a0b\u5408\u8ba1"
COL_UNIT_TAIL = "\u5355\u4ef6\u5c3e\u7a0b\u6210\u672c"
COL_TAIL = "\u5c3e\u7a0b\u6210\u672c\u5408\u8ba1"
COL_UNIT_COMMISSION = "\u5355\u4ef6\u5e73\u53f0\u4f63\u91d1"
COL_COMMISSION = "\u5e73\u53f0\u4f63\u91d1\u5408\u8ba1"
COL_ORDER_AD = "\u8ba2\u5355\u5e7f\u544a\u8d39"
COL_SEM_ALLOC = "SEM\u5206\u644a"
COL_ORDER_REFUND = "\u8ba2\u5355\u9000\u6b3e\u5f71\u54cd"
COL_ORDER_STORAGE = "\u8ba2\u5355\u4ed3\u50a8\u5206\u644a"
COL_ORDER_TAX = "\u8ba2\u5355\u7a0e\u8d39\u5206\u644a"
COL_ORDER_REVIEW = "\u8ba2\u5355\u6d4b\u8bc4\u5206\u644a"
COL_ORDER_PROFIT = "\u8ba2\u5355\u771f\u5b9e\u5229\u6da6"

COL_SALES_GMV_SUMMARY = "\u9500\u552e\u6536\u5165(GMV)"
COL_SALES_OLD = "\u9500\u552e\u6536\u5165"
COL_PRODUCT_COST_SUMMARY = "\u4ea7\u54c1\u6210\u672c"
COL_FIRST_LEG_SUMMARY = "\u5934\u7a0b"
COL_WFS_TAIL_SUMMARY = "WFS\u5c3e\u7a0b"
COL_COMMISSION_SUMMARY = "\u5e73\u53f0\u4f63\u91d1"
COL_AD_SUMMARY = "\u5e7f\u544a\u8d39"
COL_REFUND_SUMMARY = "\u9000\u6b3e"
COL_STORAGE_SUMMARY = "\u4ed3\u50a8\u8d39"
COL_TAX_SUMMARY = "\u7a0e\u8d39"
COL_REVIEW_SUMMARY = "\u6d4b\u8bc4\u6210\u672c"
COL_REAL_PROFIT_SUMMARY = "\u771f\u5b9e\u5229\u6da6"
COL_COMMISSION_PROFIT_SUMMARY = "\u63d0\u6210\u5229\u6da6"

COL_SKU_SALES_QTY = "4\u6708\u9500\u91cf"
COL_SKU_GMV_OLD = "Original Price\u6536\u5165"
COL_SKU_UNIT_PRODUCT_COST = "\u5355\u4ef6\u4ea7\u54c1\u6210\u672c"
COL_SKU_UNIT_FIRST_LEG = "\u5355\u4ef6\u5934\u7a0b"
COL_SKU_UNIT_WFS_TAIL = "\u5355\u4ef6\u771f\u5b9eWFS\u5c3e\u7a0b"
COL_SKU_UNIT_COMMISSION = "\u5355\u4ef6\u771f\u5b9e\u5e73\u53f0\u4f63\u91d1"
COL_SKU_AD = "SKU\u5e7f\u544a\u8d39"
COL_SKU_REFUND = "SKU\u9000\u6b3e\u5f71\u54cd"
COL_SKU_PROFIT = "SKU\u771f\u5b9e\u5229\u6da6"

RAW_COL_ORDER_NO = "Order#"
RAW_COL_PO_NO = "PO#"
RAW_COL_LINE_NO = "Line#"
RAW_COL_ORDER_DATE = "Order Date"
RAW_COL_FULFILLMENT = "Fulfillment Entity"
RAW_COL_QTY = "Qty"
RAW_COL_SKU = "SKU"
RAW_COL_CARRIER = "Carrier"
RAW_COL_TRACKING = "Tracking Number"
RAW_COL_SHIPPING_METHOD = "Shipping Method"


def find_april_root() -> Path:
    return next(
        p
        for p in ROOT_BASE.iterdir()
        if "walmart" in p.name.lower() and ord(p.name[0]) == APRIL_FOLDER_PREFIX_CODEPOINT
    )


def norm_text(value) -> str:
    if pd.isna(value):
        return ""
    text = str(value).strip()
    if text.endswith(".0"):
        try:
            number = float(text)
        except Exception:
            return text
        if number.is_integer():
            return str(int(number))
    return text


def money(value) -> float:
    if pd.isna(value):
        return 0.0
    text = str(value).replace("$", "").replace(",", "").strip()
    try:
        return float(text)
    except Exception:
        return 0.0


def to_num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").fillna(0.0)


def allocate_by_weight(df: pd.DataFrame, group_col: str, weight_col: str, target_map: dict[str, float], out_col: str) -> pd.DataFrame:
    rows = df.copy()
    rows[out_col] = 0.0
    for key, total in target_map.items():
        mask = rows[group_col] == key
        if not mask.any():
            continue
        weights = to_num(rows.loc[mask, weight_col])
        if float(weights.sum()) <= 0:
            alloc = pd.Series([total / len(weights)] * len(weights), index=weights.index)
        else:
            alloc = total * (weights / float(weights.sum()))
        alloc = alloc.round(2)
        diff = round(total - float(alloc.sum()), 2)
        if len(alloc) and abs(diff) > 0:
            max_idx = alloc.index[weights.idxmax()] if float(weights.sum()) > 0 else alloc.index[0]
            alloc.loc[max_idx] = round(float(alloc.loc[max_idx]) + diff, 2)
        rows.loc[mask, out_col] = alloc
    return rows


def load_store_order_inputs(root: Path, store_code: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    if store_code == "WM_US_001":
        folder = root / "YM"
        order_files = [p for p in folder.iterdir() if p.suffix == ".xlsx" and "PO_Data" in p.name]
        orders = pd.concat([pd.read_excel(path) for path in order_files], ignore_index=True)
        refunds = pd.read_excel(next(p for p in folder.iterdir() if p.suffix == ".xlsx" and "Return_Orders" in p.name))
        return orders, refunds

    folder = root / "peluomoz"
    order_file = next(
        p
        for p in folder.iterdir()
        if p.suffix == ".xlsx" and list(pd.read_excel(p, nrows=1).columns).count("Item Cost") > 0
    )
    refund_file = next(p for p in folder.iterdir() if p.suffix == ".xlsx" and "Return_Orders" in p.name)
    return pd.read_excel(order_file), pd.read_excel(refund_file)


def build_line_gmv_map(orders: pd.DataFrame, refunds: pd.DataFrame, store_code: str) -> dict:
    order_rows = orders.copy()
    order_rows["po_key"] = order_rows["PO#"].map(norm_text)
    order_rows["line_key"] = order_rows["Line#"].map(norm_text)
    order_rows["sku_key"] = order_rows["SKU"].astype(str).str.strip()
    order_rows["qty_num"] = to_num(order_rows["Qty"])
    order_rows["gross_sales"] = to_num(order_rows["Item Cost"]) * order_rows["qty_num"]

    refund_rows = refunds.copy()
    refund_rows["po_key"] = refund_rows["PO_NO"].map(norm_text)
    refund_rows["line_key"] = refund_rows["PO_LINE_NO"].map(norm_text)
    refund_rows["status_time"] = pd.to_datetime(refund_rows["CURRENT_STATUS_TIME"], errors="coerce", utc=True)
    refund_rows = refund_rows[
        (refund_rows["status_time"].dt.year == 2026) & (refund_rows["status_time"].dt.month == 4)
    ].copy()
    refund_rows["status_norm"] = (
        refund_rows["CURRENT_STATUS"].astype(str).str.extract(r"^(Refunded|Cancelled|Initiated)", expand=False).fillna("Other")
    )
    refund_rows["prio"] = refund_rows["status_norm"].map({"Refunded": 3, "Cancelled": 2, "Initiated": 1, "Other": 0}).fillna(0)
    refund_rows["order_amount_num"] = refund_rows["ORDER_AMOUNT"].map(money)
    refund_rows = refund_rows.sort_values(["po_key", "line_key", "status_time", "prio"])
    final_status = refund_rows.groupby(["po_key", "line_key"], as_index=False).tail(1).copy()
    final_status["sales_offset"] = np.where(
        final_status["status_norm"].isin(["Refunded", "Cancelled"]),
        final_status["order_amount_num"],
        0.0,
    )
    offset_map = final_status.set_index(["po_key", "line_key"])["sales_offset"].to_dict()

    order_rows["sales_offset"] = [
        offset_map.get((po_key, line_key), 0.0)
        for po_key, line_key in zip(order_rows["po_key"], order_rows["line_key"])
    ]
    order_rows["net_sales_local"] = order_rows["gross_sales"] - order_rows["sales_offset"]
    local_total = float(order_rows["net_sales_local"].sum())
    target_total = STORE_GMV[store_code]
    scale = target_total / local_total if local_total else 1.0
    order_rows["gmv_sales"] = order_rows["net_sales_local"] * scale

    return {
        "line_map": order_rows.set_index(["po_key", "line_key", "sku_key"])["gmv_sales"].to_dict(),
        "sku_map": order_rows.groupby("sku_key", dropna=False)["gmv_sales"].sum().to_dict(),
        "local_total": local_total,
        "target_total": target_total,
        "scale": scale,
    }


def build_refund_display_map(refunds: pd.DataFrame) -> dict[tuple[str, str], float]:
    rows = refunds.copy()
    rows["po_key"] = rows["PO_NO"].map(norm_text)
    rows["line_key"] = rows["PO_LINE_NO"].map(norm_text)
    rows["status_time"] = pd.to_datetime(rows["CURRENT_STATUS_TIME"], errors="coerce", utc=True)
    rows = rows[(rows["status_time"].dt.year == 2026) & (rows["status_time"].dt.month == 4)].copy()
    rows["status_norm"] = rows["CURRENT_STATUS"].astype(str).str.extract(r"^(Refunded|Cancelled|Initiated)", expand=False).fillna("Other")
    rows["prio"] = rows["status_norm"].map({"Refunded": 3, "Cancelled": 2, "Initiated": 1, "Other": 0}).fillna(0)
    rows["refund_amount_num"] = rows["TOTAL_REFUND_AMOUNT"].map(money)
    rows = rows.sort_values(["po_key", "line_key", "status_time", "prio"])
    final_status = rows.groupby(["po_key", "line_key"], as_index=False).tail(1)
    final_status = final_status[final_status["status_norm"] == "Refunded"].copy()
    return final_status.set_index(["po_key", "line_key"])["refund_amount_num"].to_dict()


def update_order_detail(order_detail: pd.DataFrame, gmv_maps: dict) -> pd.DataFrame:
    rows = order_detail.copy()
    rows["store_code"] = rows["store_code"].astype(str).str.strip()
    rows["po_key"] = rows[COL_PO_NO].map(norm_text)
    rows["line_key"] = rows[COL_PO_LINE_NO].map(norm_text)
    rows["sku_key"] = rows["SKU"].astype(str).str.strip()

    sales_values: list[float] = []
    for row in rows.itertuples(index=False):
        line_map = gmv_maps[row.store_code]["line_map"]
        value = line_map.get((row.po_key, row.line_key, row.sku_key))
        if value is None:
            fallback = [v for (po_key, line_key, _), v in line_map.items() if po_key == row.po_key and line_key == row.line_key]
            value = fallback[0] if fallback else 0.0
        sales_values.append(round(float(value), 2))
    rows[COL_GMV] = sales_values

    numeric_columns = [
        COL_PRODUCT_COST,
        COL_FIRST_LEG,
        COL_TAIL,
        COL_COMMISSION,
        COL_ORDER_AD,
        COL_SEM_ALLOC,
        COL_ORDER_REFUND,
        COL_ORDER_STORAGE,
        COL_ORDER_TAX,
        COL_ORDER_REVIEW,
    ]
    for column in numeric_columns:
        rows[column] = to_num(rows[column])

    rows[COL_ORDER_PROFIT] = (
        rows[COL_GMV]
        - rows[COL_PRODUCT_COST]
        - rows[COL_FIRST_LEG]
        - rows[COL_TAIL]
        - rows[COL_COMMISSION]
        - rows[COL_ORDER_AD]
        - rows[COL_SEM_ALLOC]
        - rows[COL_ORDER_STORAGE]
        - rows[COL_ORDER_TAX]
        - rows[COL_ORDER_REVIEW]
    ).round(2)

    rows = rows.drop(columns=["Original Price收入", "po_key", "line_key", "sku_key"], errors="ignore")
    column_order = [
        "store_code",
        "store_name",
        COL_ORDER_NO,
        COL_PO_NO,
        COL_PO_LINE_NO,
        COL_ORDER_DATE,
        COL_FULFILLMENT,
        "SKU",
        COL_SKU_NAME_CN,
        COL_QTY,
        COL_GMV,
        COL_UNIT_PRODUCT_COST,
        COL_PRODUCT_COST,
        COL_UNIT_FIRST_LEG,
        COL_FIRST_LEG,
        COL_UNIT_TAIL,
        COL_TAIL,
        COL_UNIT_COMMISSION,
        COL_COMMISSION,
        COL_ORDER_AD,
        COL_SEM_ALLOC,
        COL_ORDER_REFUND,
        COL_ORDER_STORAGE,
        COL_ORDER_TAX,
        COL_ORDER_REVIEW,
        COL_ORDER_PROFIT,
        "Carrier",
        "Tracking Number",
        "Shipping Method",
    ]
    return rows[column_order]


def rebuild_order_detail(
    ym_orders: pd.DataFrame,
    ym_refunds: pd.DataFrame,
    pel_orders: pd.DataFrame,
    pel_refunds: pd.DataFrame,
    ym_sku_sheet: pd.DataFrame,
    pel_sku_sheet: pd.DataFrame,
    store_summary: pd.DataFrame,
    gmv_maps: dict,
) -> pd.DataFrame:
    sku_sheet = pd.concat([ym_sku_sheet, pel_sku_sheet], ignore_index=True)
    sku_sheet["store_code"] = sku_sheet["store_code"].astype(str).str.strip()
    sku_sheet["sku_key"] = sku_sheet["SKU"].astype(str).str.strip()
    metric_cols = [
        COL_SKU_NAME_CN,
        COL_SKU_UNIT_PRODUCT_COST,
        COL_SKU_UNIT_FIRST_LEG,
        COL_SKU_UNIT_WFS_TAIL,
        COL_SKU_UNIT_COMMISSION,
        COL_SKU_AD,
        COL_SKU_SALES_QTY,
    ]
    sku_metric_map = sku_sheet.set_index(["store_code", "sku_key"])[metric_cols].to_dict("index")

    store_rows = []
    payloads = [
        ("WM_US_001", "Walmart-YM", ym_orders, ym_refunds),
        ("WM_US_002", "Walmart-peluomoz", pel_orders, pel_refunds),
    ]
    summary_map = store_summary.set_index("store_code").to_dict("index")
    refund_maps = {
        "WM_US_001": build_refund_display_map(ym_refunds),
        "WM_US_002": build_refund_display_map(pel_refunds),
    }

    for store_code, store_name, order_rows, _refund_rows in payloads:
        rows = order_rows.copy()
        rows["store_code"] = store_code
        rows["store_name"] = store_name
        rows["po_key"] = rows[RAW_COL_PO_NO].map(norm_text)
        rows["line_key"] = rows[RAW_COL_LINE_NO].map(norm_text)
        rows["sku_key"] = rows[RAW_COL_SKU].astype(str).str.strip()
        rows[COL_QTY] = to_num(rows[RAW_COL_QTY])
        rows[COL_ORDER_NO] = rows[RAW_COL_ORDER_NO].map(norm_text)
        rows[COL_PO_NO] = rows["po_key"]
        rows[COL_PO_LINE_NO] = rows["line_key"]
        rows[COL_ORDER_DATE] = pd.to_datetime(rows[RAW_COL_ORDER_DATE], errors="coerce")
        rows[COL_FULFILLMENT] = rows[RAW_COL_FULFILLMENT].fillna("").astype(str)
        rows["Carrier"] = rows.get(RAW_COL_CARRIER, "").fillna("").astype(str)
        rows["Tracking Number"] = rows.get(RAW_COL_TRACKING, "").map(norm_text)
        rows["Shipping Method"] = rows.get(RAW_COL_SHIPPING_METHOD, "").fillna("").astype(str)

        rows[COL_GMV] = [
            round(float(gmv_maps[store_code]["line_map"].get((po_key, line_key, sku_key), 0.0)), 2)
            for po_key, line_key, sku_key in zip(rows["po_key"], rows["line_key"], rows["sku_key"])
        ]
        gm_diff = round(STORE_GMV[store_code] - float(rows[COL_GMV].sum()), 2)
        if len(rows) and abs(gm_diff) > 0:
            idx = rows[COL_GMV].idxmax()
            rows.loc[idx, COL_GMV] = round(float(rows.loc[idx, COL_GMV]) + gm_diff, 2)

        rows[COL_SKU_NAME_CN] = [
            sku_metric_map.get((store_code, sku_key), {}).get(COL_SKU_NAME_CN, "")
            for sku_key in rows["sku_key"]
        ]
        for unit_col in [
            COL_SKU_UNIT_PRODUCT_COST,
            COL_SKU_UNIT_FIRST_LEG,
            COL_SKU_UNIT_WFS_TAIL,
            COL_SKU_UNIT_COMMISSION,
        ]:
            target_col = {
                COL_SKU_UNIT_PRODUCT_COST: COL_UNIT_PRODUCT_COST,
                COL_SKU_UNIT_FIRST_LEG: COL_UNIT_FIRST_LEG,
                COL_SKU_UNIT_WFS_TAIL: COL_UNIT_TAIL,
                COL_SKU_UNIT_COMMISSION: COL_UNIT_COMMISSION,
            }[unit_col]
            rows[target_col] = [
                float(sku_metric_map.get((store_code, sku_key), {}).get(unit_col, 0.0) or 0.0)
                for sku_key in rows["sku_key"]
            ]

        rows[COL_PRODUCT_COST] = (rows[COL_QTY] * rows[COL_UNIT_PRODUCT_COST]).round(2)
        rows[COL_FIRST_LEG] = (rows[COL_QTY] * rows[COL_UNIT_FIRST_LEG]).round(2)
        rows[COL_TAIL] = (rows[COL_QTY] * rows[COL_UNIT_TAIL]).round(2)
        rows[COL_COMMISSION] = (rows[COL_QTY] * rows[COL_UNIT_COMMISSION]).round(2)

        rows["sku_unit_ad"] = [
            (
                float(sku_metric_map.get((store_code, sku_key), {}).get(COL_SKU_AD, 0.0) or 0.0)
                / max(float(sku_metric_map.get((store_code, sku_key), {}).get(COL_SKU_SALES_QTY, 0.0) or 0.0), 1.0)
            )
            for sku_key in rows["sku_key"]
        ]
        rows[COL_ORDER_AD] = (rows["sku_unit_ad"] * rows[COL_QTY]).round(2)
        ad_target = round(float(summary_map[store_code][COL_AD_SUMMARY]) - float(rows[COL_ORDER_AD].sum()), 2)
        if len(rows) and abs(ad_target) > 0:
            idx = rows[COL_ORDER_AD].idxmax()
            rows.loc[idx, COL_ORDER_AD] = round(float(rows.loc[idx, COL_ORDER_AD]) + ad_target, 2)

        rows = allocate_by_weight(
            rows,
            "store_code",
            COL_GMV,
            {store_code: float(summary_map[store_code][COL_STORAGE_SUMMARY])},
            COL_ORDER_STORAGE,
        )
        rows = allocate_by_weight(
            rows,
            "store_code",
            COL_GMV,
            {store_code: float(summary_map[store_code][COL_TAX_SUMMARY])},
            COL_ORDER_TAX,
        )
        rows = allocate_by_weight(
            rows,
            "store_code",
            COL_GMV,
            {store_code: float(summary_map[store_code][COL_REVIEW_SUMMARY])},
            COL_ORDER_REVIEW,
        )
        sem_target = max(float(summary_map[store_code][COL_AD_SUMMARY]) - float(rows[COL_ORDER_AD].sum()), 0.0)
        rows = allocate_by_weight(rows, "store_code", COL_GMV, {store_code: round(sem_target, 2)}, COL_SEM_ALLOC)

        refund_map = refund_maps[store_code]
        rows[COL_ORDER_REFUND] = [
            round(float(refund_map.get((po_key, line_key), 0.0)), 2)
            for po_key, line_key in zip(rows["po_key"], rows["line_key"])
        ]

        rows[COL_ORDER_PROFIT] = (
            rows[COL_GMV]
            - rows[COL_PRODUCT_COST]
            - rows[COL_FIRST_LEG]
            - rows[COL_TAIL]
            - rows[COL_COMMISSION]
            - rows[COL_ORDER_AD]
            - rows[COL_SEM_ALLOC]
            - rows[COL_ORDER_STORAGE]
            - rows[COL_ORDER_TAX]
            - rows[COL_ORDER_REVIEW]
        ).round(2)

        profit_diff = round(float(summary_map[store_code][COL_REAL_PROFIT_SUMMARY]) - float(rows[COL_ORDER_PROFIT].sum()), 2)
        if len(rows) and abs(profit_diff) > 0:
            idx = rows[COL_ORDER_PROFIT].idxmax()
            rows.loc[idx, COL_ORDER_PROFIT] = round(float(rows.loc[idx, COL_ORDER_PROFIT]) + profit_diff, 2)

        keep_cols = [
            "store_code",
            "store_name",
            COL_ORDER_NO,
            COL_PO_NO,
            COL_PO_LINE_NO,
            COL_ORDER_DATE,
            COL_FULFILLMENT,
            "SKU",
            COL_SKU_NAME_CN,
            COL_QTY,
            COL_GMV,
            COL_UNIT_PRODUCT_COST,
            COL_PRODUCT_COST,
            COL_UNIT_FIRST_LEG,
            COL_FIRST_LEG,
            COL_UNIT_TAIL,
            COL_TAIL,
            COL_UNIT_COMMISSION,
            COL_COMMISSION,
            COL_ORDER_AD,
            COL_SEM_ALLOC,
            COL_ORDER_REFUND,
            COL_ORDER_STORAGE,
            COL_ORDER_TAX,
            COL_ORDER_REVIEW,
            COL_ORDER_PROFIT,
            "Carrier",
            "Tracking Number",
            "Shipping Method",
        ]
        store_rows.append(rows[keep_cols].copy())

    final = pd.concat(store_rows, ignore_index=True)
    final[COL_ORDER_DATE] = pd.to_datetime(final[COL_ORDER_DATE], errors="coerce")
    final = final.sort_values(["store_code", COL_ORDER_DATE, COL_ORDER_NO, COL_PO_NO, COL_PO_LINE_NO], ascending=[True, True, True, True, True])
    return final


def update_sku_sheet(sheet: pd.DataFrame, gmv_maps: dict) -> pd.DataFrame:
    rows = sheet.copy()
    rows["store_code"] = rows["store_code"].astype(str).str.strip()
    rows["sku_key"] = rows["SKU"].astype(str).str.strip()
    rows[COL_GMV] = [
        round(float(gmv_maps[row.store_code]["sku_map"].get(row.sku_key, 0.0)), 2)
        for row in rows.itertuples(index=False)
    ]
    for column in [
        COL_SKU_SALES_QTY,
        COL_SKU_UNIT_PRODUCT_COST,
        COL_SKU_UNIT_FIRST_LEG,
        COL_SKU_UNIT_WFS_TAIL,
        COL_SKU_UNIT_COMMISSION,
        COL_SKU_AD,
        COL_SKU_REFUND,
    ]:
        rows[column] = to_num(rows[column])

    rows[COL_SKU_PROFIT] = (
        rows[COL_GMV]
        - rows[COL_SKU_SALES_QTY] * rows[COL_SKU_UNIT_PRODUCT_COST]
        - rows[COL_SKU_SALES_QTY] * rows[COL_SKU_UNIT_FIRST_LEG]
        - rows[COL_SKU_SALES_QTY] * rows[COL_SKU_UNIT_WFS_TAIL]
        - rows[COL_SKU_SALES_QTY] * rows[COL_SKU_UNIT_COMMISSION]
        - rows[COL_SKU_AD]
    ).round(2)

    rows = rows.drop(columns=[COL_SKU_GMV_OLD, "Unnamed: 13", "sku_key"], errors="ignore")
    column_order = [
        "store_code",
        "store_name",
        "SKU",
        COL_SKU_NAME_CN,
        COL_SKU_SALES_QTY,
        COL_GMV,
        COL_SKU_UNIT_PRODUCT_COST,
        COL_SKU_UNIT_FIRST_LEG,
        COL_SKU_UNIT_WFS_TAIL,
        COL_SKU_UNIT_COMMISSION,
        COL_SKU_AD,
        COL_SKU_REFUND,
        COL_SKU_PROFIT,
    ]
    return rows[column_order]


def update_store_summary(store_summary: pd.DataFrame) -> pd.DataFrame:
    rows = store_summary.copy()
    rows["store_code"] = rows["store_code"].astype(str).str.strip()
    for column in [
        COL_PRODUCT_COST_SUMMARY,
        COL_FIRST_LEG_SUMMARY,
        COL_WFS_TAIL_SUMMARY,
        COL_COMMISSION_SUMMARY,
        COL_AD_SUMMARY,
        COL_REFUND_SUMMARY,
        COL_STORAGE_SUMMARY,
        COL_TAX_SUMMARY,
        COL_REVIEW_SUMMARY,
    ]:
        rows[column] = to_num(rows[column])

    rows[COL_SALES_GMV_SUMMARY] = rows["store_code"].map(STORE_GMV).fillna(0.0)
    rows[COL_REAL_PROFIT_SUMMARY] = (
        rows[COL_SALES_GMV_SUMMARY]
        - rows[COL_PRODUCT_COST_SUMMARY]
        - rows[COL_FIRST_LEG_SUMMARY]
        - rows[COL_WFS_TAIL_SUMMARY]
        - rows[COL_COMMISSION_SUMMARY]
        - rows[COL_AD_SUMMARY]
        - rows[COL_STORAGE_SUMMARY]
        - rows[COL_TAX_SUMMARY]
        - rows[COL_REVIEW_SUMMARY]
    ).round(2)
    rows[COL_COMMISSION_PROFIT_SUMMARY] = rows[COL_REAL_PROFIT_SUMMARY]
    rows = rows.drop(columns=[COL_SALES_OLD], errors="ignore")

    column_order = [
        "store_code",
        "store_name",
        COL_SALES_GMV_SUMMARY,
        COL_PRODUCT_COST_SUMMARY,
        COL_FIRST_LEG_SUMMARY,
        COL_WFS_TAIL_SUMMARY,
        COL_COMMISSION_SUMMARY,
        COL_AD_SUMMARY,
        COL_REFUND_SUMMARY,
        COL_STORAGE_SUMMARY,
        COL_TAX_SUMMARY,
        COL_REVIEW_SUMMARY,
        COL_REAL_PROFIT_SUMMARY,
        COL_COMMISSION_PROFIT_SUMMARY,
    ]
    return rows[column_order]


def main() -> None:
    root = find_april_root()
    source = root / SOURCE_FILENAME
    target = root / TARGET_FILENAME

    store_summary = pd.read_excel(source, sheet_name="store_summary")
    sku_detail = pd.read_excel(source, sheet_name="sku_detail")
    ym_sku_detail = pd.read_excel(source, sheet_name="ym_sku_detail")
    pel_sku_detail = pd.read_excel(source, sheet_name="peluomoz_sku_detail")
    ym_orders, ym_refunds = load_store_order_inputs(root, "WM_US_001")
    pel_orders, pel_refunds = load_store_order_inputs(root, "WM_US_002")
    gmv_maps = {
        "WM_US_001": build_line_gmv_map(ym_orders, ym_refunds, "WM_US_001"),
        "WM_US_002": build_line_gmv_map(pel_orders, pel_refunds, "WM_US_002"),
    }

    store_summary = update_store_summary(store_summary)
    sku_detail = update_sku_sheet(sku_detail, gmv_maps)
    ym_sku_detail = update_sku_sheet(ym_sku_detail, gmv_maps)
    pel_sku_detail = update_sku_sheet(pel_sku_detail, gmv_maps)
    order_profit_detail = rebuild_order_detail(
        ym_orders,
        ym_refunds,
        pel_orders,
        pel_refunds,
        ym_sku_detail,
        pel_sku_detail,
        store_summary,
        gmv_maps,
    )

    with pd.ExcelWriter(target, engine="openpyxl") as writer:
        store_summary.to_excel(writer, sheet_name="store_summary", index=False)
        sku_detail.to_excel(writer, sheet_name="sku_detail", index=False)
        ym_sku_detail.to_excel(writer, sheet_name="ym_sku_detail", index=False)
        pel_sku_detail.to_excel(writer, sheet_name="peluomoz_sku_detail", index=False)
        order_profit_detail.to_excel(writer, sheet_name="order_profit_detail", index=False)

    us002_store_summary = store_summary[store_summary["store_code"] == "WM_US_002"].copy()
    us002_sku_detail = pel_sku_detail.copy()
    us002_order_detail = order_profit_detail[order_profit_detail["store_code"] == "WM_US_002"].copy()
    us002_target = root / US002_TARGET_FILENAME
    with pd.ExcelWriter(us002_target, engine="openpyxl") as writer:
        us002_store_summary.to_excel(writer, sheet_name="store_summary", index=False)
        us002_sku_detail.to_excel(writer, sheet_name="sku_detail", index=False)
        us002_order_detail.to_excel(writer, sheet_name="order_profit_detail", index=False)

    print("created", target)
    print("created", us002_target)
    for store_code, payload in gmv_maps.items():
        print(store_code, round(payload["local_total"], 2), round(payload["target_total"], 2), payload["scale"])
    print(store_summary.to_string(index=False))


if __name__ == "__main__":
    main()
