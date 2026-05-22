from __future__ import annotations

from pathlib import Path

import pandas as pd


ROOT_BASE = Path(r"D:\Lucas")
SKU_DIR = Path(r"D:\walmart_erp\sku")
INPUT_REPORT = "monthly_report_20260430_146sku_v14.xlsx"
OUTPUT_REPORT = "monthly_report_20260430_146sku_v15.xlsx"

STORE_CODE_YM = "WM_US_001"

COL_CUSTOMER_ORDER = "\u5ba2\u6237\u5355\u53f7"
COL_FREIGHT_FEE = "\u8fd0\u8d39"
COL_CUSTOMER_NAME = "\u59d3\u540d"

COL_GMV = "GMV\u6536\u5165"
COL_PRODUCT_COST = "\u4ea7\u54c1\u6210\u672c\u5408\u8ba1"
COL_FIRST_LEG = "\u5934\u7a0b\u5408\u8ba1"
COL_TAIL = "\u5c3e\u7a0b\u6210\u672c\u5408\u8ba1"
COL_COMMISSION = "\u5e73\u53f0\u4f63\u91d1\u5408\u8ba1"
COL_ORDER_AD = "\u8ba2\u5355\u5e7f\u544a\u8d39"
COL_SEM = "SEM\u5206\u644a"
COL_REFUND_DISPLAY = "\u8ba2\u5355\u9000\u6b3e\u5f71\u54cd"
COL_UNSELLABLE_LOSS = "\u4e0d\u53ef\u552e\u8d27\u635f"
COL_STORAGE = "\u8ba2\u5355\u4ed3\u50a8\u5206\u644a"
COL_TAX = "\u8ba2\u5355\u7a0e\u8d39\u5206\u644a"
COL_REVIEW = "\u8ba2\u5355\u6d4b\u8bc4\u5206\u644a"
COL_ORDER_PROFIT = "\u8ba2\u5355\u771f\u5b9e\u5229\u6da6"
COL_ORDER_MARGIN = "\u8ba2\u5355\u6bdb\u5229\u7387"
COL_ORDER_NO = "\u8ba2\u5355\u53f7"
COL_PO_NO = "PO\u53f7"
COL_PO_LINE_NO = "PO\u884c\u53f7"
COL_ORDER_DATE = "\u8ba2\u5355\u65e5\u671f"
COL_FULFILLMENT = "Fulfillment\u7c7b\u578b"
COL_SKU_NAME_CN = "SKU\u4e2d\u6587\u54c1\u540d"
COL_QTY = "\u6570\u91cf"
COL_UNIT_PRODUCT_COST = "\u5355\u4ef6\u4ea7\u54c1\u6210\u672c"
COL_UNIT_FIRST_LEG = "\u5355\u4ef6\u5934\u7a0b"
COL_UNIT_TAIL = "\u5355\u4ef6\u5c3e\u7a0b\u6210\u672c"
COL_UNIT_COMMISSION = "\u5355\u4ef6\u5e73\u53f0\u4f63\u91d1"

COL_SUMMARY_GMV = "\u9500\u552e\u6536\u5165(GMV)"
COL_SUMMARY_PRODUCT = "\u4ea7\u54c1\u6210\u672c"
COL_SUMMARY_FIRST = "\u5934\u7a0b"
COL_SUMMARY_TAIL = "WFS\u5c3e\u7a0b"
COL_SUMMARY_COMMISSION = "\u5e73\u53f0\u4f63\u91d1"
COL_SUMMARY_AD = "\u5e7f\u544a\u8d39"
COL_SUMMARY_REFUND = "\u9000\u6b3e"
COL_SUMMARY_UNSELLABLE_LOSS = "\u4e0d\u53ef\u552e\u8d27\u635f"
COL_SUMMARY_STORAGE = "\u4ed3\u50a8\u8d39"
COL_SUMMARY_TAX = "\u7a0e\u8d39"
COL_SUMMARY_REVIEW = "\u6d4b\u8bc4\u6210\u672c"
COL_SUMMARY_PROFIT = "\u771f\u5b9e\u5229\u6da6"
COL_SUMMARY_COMMISSION_PROFIT = "\u63d0\u6210\u5229\u6da6"

COL_SKU_QTY = "4\u6708\u9500\u91cf"
COL_SKU_UNIT_PRODUCT = "\u5355\u4ef6\u4ea7\u54c1\u6210\u672c"
COL_SKU_UNIT_FIRST = "\u5355\u4ef6\u5934\u7a0b"
COL_SKU_UNIT_TAIL = "\u5355\u4ef6\u771f\u5b9eWFS\u5c3e\u7a0b"
COL_SKU_UNIT_COMMISSION = "\u5355\u4ef6\u771f\u5b9e\u5e73\u53f0\u4f63\u91d1"
COL_SKU_AD = "SKU\u5e7f\u544a\u8d39"
COL_SKU_REFUND = "SKU\u9000\u6b3e\u5f71\u54cd"
COL_SKU_UNSELLABLE_LOSS = "SKU\u4e0d\u53ef\u552e\u8d27\u635f"
COL_SKU_PROFIT = "SKU\u771f\u5b9e\u5229\u6da6"
COL_SKU_MARGIN = "SKU\u6bdb\u5229\u7387"


def find_april_root() -> Path:
    return next(
        p for p in ROOT_BASE.iterdir() if "walmart" in p.name.lower() and ord(p.name[0]) == 0x56DB
    )


def to_num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").fillna(0.0)


def norm_order(value) -> str:
    text = str(value or "").strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text


def load_fee_detail() -> pd.DataFrame:
    fee_file = next(p for p in SKU_DIR.iterdir() if p.suffix.lower() in (".xlsx", ".xls") and "0517" in p.name)
    df = pd.read_excel(fee_file)
    df["order_key"] = df[COL_CUSTOMER_ORDER].map(norm_order)
    df["name_key"] = (
        df[COL_CUSTOMER_NAME].astype(str).str.strip().str.lower().str.replace(r"\s+", " ", regex=True)
    )
    return df


def load_ym_selfship_orders(root: Path) -> pd.DataFrame:
    ym_dir = root / "YM"
    order_file = next(p for p in ym_dir.iterdir() if p.suffix == ".xlsx" and "PO_Data" in p.name and "WFS" not in p.name)
    df = pd.read_excel(order_file)
    df["order_key"] = df["Order#"].map(norm_order)
    df["po_key"] = df["PO#"].map(norm_order)
    df["line_key"] = df["Line#"].map(norm_order)
    df["name_key"] = df["Customer Name"].astype(str).str.strip().str.lower().str.replace(r"\s+", " ", regex=True)
    df["qty_num"] = to_num(df["Qty"])
    df["sales_weight"] = to_num(df["Item Cost"]) * df["qty_num"]
    return df


def build_selfship_allocations(root: Path) -> pd.DataFrame:
    orders = load_ym_selfship_orders(root)
    fees = load_fee_detail()

    matched = orders.merge(
        fees[["order_key", COL_FREIGHT_FEE]],
        on="order_key",
        how="left",
    )

    # Fallback 1: exact SKU average from matched orders.
    sku_avg = matched.groupby("SKU")[COL_FREIGHT_FEE].mean().to_dict()
    # Fallback 2: white table family average for the only remaining unmatched white variant.
    white_family_mask = matched["SKU"].astype(str).isin(["WMS3TABLEOWHITE2", "WMS3TABLEWHITE"])
    white_family_avg = float(matched.loc[white_family_mask, COL_FREIGHT_FEE].mean())

    def fill_fallback(row) -> float:
        fee = row[COL_FREIGHT_FEE]
        if pd.notna(fee):
            return float(fee)
        sku = str(row["SKU"] or "").strip()
        if sku in sku_avg and pd.notna(sku_avg[sku]):
            return float(sku_avg[sku])
        if sku == "WMS3TABLEOWHITE1" and pd.notna(white_family_avg):
            return white_family_avg
        return 0.0

    matched["order_fee_total"] = matched.apply(fill_fallback, axis=1)
    matched["match_type"] = "order_exact"
    matched.loc[matched[COL_FREIGHT_FEE].isna() & (matched["SKU"] == "WMARTHALFRD2P"), "match_type"] = "sku_avg"
    matched.loc[matched[COL_FREIGHT_FEE].isna() & (matched["SKU"] == "WMS3TABLEOWHITE1"), "match_type"] = "white_family_avg"

    # One freight fee per customer order, then allocate to order lines by sales weight.
    order_fee_map = matched.groupby("order_key", dropna=False)["order_fee_total"].max().to_dict()
    rows: list[pd.DataFrame] = []
    for order_key, group in matched.groupby("order_key", dropna=False):
        fee_total = float(order_fee_map.get(order_key, 0.0))
        weights = group["sales_weight"].copy()
        if float(weights.sum()) <= 0:
            alloc = pd.Series([fee_total / len(group)] * len(group), index=group.index)
        else:
            alloc = fee_total * (weights / float(weights.sum()))
        alloc = alloc.round(2)
        diff = round(fee_total - float(alloc.sum()), 2)
        if len(alloc) and abs(diff) > 0:
            alloc.loc[alloc.index[weights.idxmax()]] = round(float(alloc.loc[alloc.index[weights.idxmax()]]) + diff, 2)
        temp = group.copy()
        temp["allocated_tail_fee"] = alloc
        temp["allocated_unit_tail_fee"] = (temp["allocated_tail_fee"] / temp["qty_num"]).round(4)
        rows.append(temp)
    result = pd.concat(rows, ignore_index=True)
    return result[
        [
            "order_key",
            "po_key",
            "line_key",
            "Customer Name",
            "SKU",
            "qty_num",
            "order_fee_total",
            "allocated_tail_fee",
            "allocated_unit_tail_fee",
            "match_type",
        ]
    ].copy()


def rebuild_store_summary(order_detail: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for (store_code, store_name), group in order_detail.groupby(["store_code", "store_name"], dropna=False):
        payload = {
            "store_code": store_code,
            "store_name": store_name,
            COL_SUMMARY_GMV: round(float(group[COL_GMV].sum()), 2),
            COL_SUMMARY_PRODUCT: round(float(group[COL_PRODUCT_COST].sum()), 2),
            COL_SUMMARY_FIRST: round(float(group[COL_FIRST_LEG].sum()), 2),
            COL_SUMMARY_TAIL: round(float(group[COL_TAIL].sum()), 2),
            COL_SUMMARY_COMMISSION: round(float(group[COL_COMMISSION].sum()), 2),
            COL_SUMMARY_AD: round(float(group[COL_ORDER_AD].sum() + group[COL_SEM].sum()), 2),
            COL_SUMMARY_REFUND: round(float(group[COL_REFUND_DISPLAY].sum()), 2),
            COL_SUMMARY_UNSELLABLE_LOSS: round(float(group[COL_UNSELLABLE_LOSS].sum()), 2),
            COL_SUMMARY_STORAGE: round(float(group[COL_STORAGE].sum()), 2),
            COL_SUMMARY_TAX: round(float(group[COL_TAX].sum()), 2),
            COL_SUMMARY_REVIEW: round(float(group[COL_REVIEW].sum()), 2),
            COL_SUMMARY_PROFIT: round(float(group[COL_ORDER_PROFIT].sum()), 2),
        }
        payload[COL_SUMMARY_COMMISSION_PROFIT] = payload[COL_SUMMARY_PROFIT]
        rows.append(payload)
    df = pd.DataFrame(rows)
    return df[
        [
            "store_code",
            "store_name",
            COL_SUMMARY_GMV,
            COL_SUMMARY_PRODUCT,
            COL_SUMMARY_FIRST,
            COL_SUMMARY_TAIL,
            COL_SUMMARY_COMMISSION,
            COL_SUMMARY_AD,
            COL_SUMMARY_REFUND,
            COL_SUMMARY_UNSELLABLE_LOSS,
            COL_SUMMARY_STORAGE,
            COL_SUMMARY_TAX,
            COL_SUMMARY_REVIEW,
            COL_SUMMARY_PROFIT,
            COL_SUMMARY_COMMISSION_PROFIT,
        ]
    ]


def rebuild_sku_detail(order_detail: pd.DataFrame) -> pd.DataFrame:
    grouped = (
        order_detail.groupby(["store_code", "store_name", "SKU", COL_SKU_NAME_CN], dropna=False)
        .agg(
            **{
                COL_SKU_QTY: (COL_QTY, "sum"),
                COL_GMV: (COL_GMV, "sum"),
                COL_PRODUCT_COST: (COL_PRODUCT_COST, "sum"),
                COL_FIRST_LEG: (COL_FIRST_LEG, "sum"),
                COL_TAIL: (COL_TAIL, "sum"),
                COL_COMMISSION: (COL_COMMISSION, "sum"),
                COL_SKU_AD: (COL_ORDER_AD, "sum"),
                COL_SKU_REFUND: (COL_REFUND_DISPLAY, "sum"),
                COL_SKU_UNSELLABLE_LOSS: (COL_UNSELLABLE_LOSS, "sum"),
            }
        )
        .reset_index()
    )
    qty = grouped[COL_SKU_QTY].replace(0, 1)
    grouped[COL_SKU_UNIT_PRODUCT] = (grouped[COL_PRODUCT_COST] / qty).round(4)
    grouped[COL_SKU_UNIT_FIRST] = (grouped[COL_FIRST_LEG] / qty).round(4)
    grouped[COL_SKU_UNIT_TAIL] = (grouped[COL_TAIL] / qty).round(4)
    grouped[COL_SKU_UNIT_COMMISSION] = (grouped[COL_COMMISSION] / qty).round(4)
    grouped[COL_SKU_PROFIT] = (
        grouped[COL_GMV]
        - grouped[COL_PRODUCT_COST]
        - grouped[COL_FIRST_LEG]
        - grouped[COL_TAIL]
        - grouped[COL_COMMISSION]
        - grouped[COL_SKU_AD]
        - grouped[COL_SKU_UNSELLABLE_LOSS]
    ).round(2)
    grouped[COL_SKU_MARGIN] = (
        grouped[COL_SKU_PROFIT] / grouped[COL_GMV].replace(0, pd.NA)
    ).fillna(0.0).round(4)
    column_order = [
        "store_code",
        "store_name",
        "SKU",
        COL_SKU_NAME_CN,
        COL_SKU_QTY,
        COL_GMV,
        COL_SKU_UNIT_PRODUCT,
        COL_SKU_UNIT_FIRST,
        COL_SKU_UNIT_TAIL,
        COL_SKU_UNIT_COMMISSION,
        COL_SKU_AD,
        COL_SKU_REFUND,
        COL_SKU_UNSELLABLE_LOSS,
        COL_SKU_PROFIT,
        COL_SKU_MARGIN,
    ]
    return grouped[column_order].sort_values(["store_code", "SKU"]).reset_index(drop=True)


def main() -> None:
    root = find_april_root()
    input_path = root / INPUT_REPORT
    output_path = root / OUTPUT_REPORT

    store_summary = pd.read_excel(input_path, sheet_name="store_summary")
    sku_detail = pd.read_excel(input_path, sheet_name="sku_detail")
    ym_sku_detail = pd.read_excel(input_path, sheet_name="ym_sku_detail")
    pel_sku_detail = pd.read_excel(input_path, sheet_name="peluomoz_sku_detail")
    order_detail = pd.read_excel(input_path, sheet_name="order_profit_detail")

    alloc = build_selfship_allocations(root)
    alloc_key = alloc.set_index(["order_key", "po_key", "line_key"])

    ym_mask = order_detail["store_code"].astype(str).eq(STORE_CODE_YM) & order_detail[COL_FULFILLMENT].astype(str).eq("SellerFulfilled")
    ym_rows = order_detail.loc[ym_mask].copy()
    ym_rows["order_key"] = ym_rows[COL_ORDER_NO].map(norm_order)
    ym_rows["po_key"] = ym_rows[COL_PO_NO].map(norm_order)
    ym_rows["line_key"] = ym_rows[COL_PO_LINE_NO].map(norm_order)

    tail_total = []
    tail_unit = []
    match_type = []
    for row in ym_rows.itertuples(index=False):
        key = (row.order_key, row.po_key, row.line_key)
        if key in alloc_key.index:
            payload = alloc_key.loc[key]
            tail_total.append(round(float(payload["allocated_tail_fee"]), 2))
            tail_unit.append(round(float(payload["allocated_unit_tail_fee"]), 4))
            match_type.append(str(payload["match_type"]))
        else:
            tail_total.append(float(row._asdict()[COL_TAIL]))
            tail_unit.append(float(row._asdict()[COL_UNIT_TAIL]))
            match_type.append("no_match")

    ym_rows[COL_TAIL] = tail_total
    ym_rows[COL_UNIT_TAIL] = tail_unit
    ym_rows["selfship_tail_match_type"] = match_type
    ym_rows[COL_UNSELLABLE_LOSS] = 0.0
    ym_rows[COL_ORDER_PROFIT] = (
        pd.to_numeric(ym_rows[COL_GMV], errors="coerce").fillna(0.0)
        - pd.to_numeric(ym_rows[COL_PRODUCT_COST], errors="coerce").fillna(0.0)
        - pd.to_numeric(ym_rows[COL_FIRST_LEG], errors="coerce").fillna(0.0)
        - pd.to_numeric(ym_rows[COL_TAIL], errors="coerce").fillna(0.0)
        - pd.to_numeric(ym_rows[COL_COMMISSION], errors="coerce").fillna(0.0)
        - pd.to_numeric(ym_rows[COL_ORDER_AD], errors="coerce").fillna(0.0)
        - pd.to_numeric(ym_rows[COL_SEM], errors="coerce").fillna(0.0)
        - pd.to_numeric(ym_rows[COL_UNSELLABLE_LOSS], errors="coerce").fillna(0.0)
        - pd.to_numeric(ym_rows[COL_STORAGE], errors="coerce").fillna(0.0)
        - pd.to_numeric(ym_rows[COL_TAX], errors="coerce").fillna(0.0)
        - pd.to_numeric(ym_rows[COL_REVIEW], errors="coerce").fillna(0.0)
    ).round(2)
    ym_rows[COL_ORDER_MARGIN] = (
        ym_rows[COL_ORDER_PROFIT] / pd.to_numeric(ym_rows[COL_GMV], errors="coerce").replace(0, pd.NA)
    ).fillna(0.0).round(4)

    rebuilt_order = pd.concat([order_detail.loc[~ym_mask].copy(), ym_rows.drop(columns=["order_key", "po_key", "line_key"])], ignore_index=True)
    rebuilt_order[COL_ORDER_DATE] = pd.to_datetime(rebuilt_order[COL_ORDER_DATE], errors="coerce")
    if COL_UNSELLABLE_LOSS not in rebuilt_order.columns:
        rebuilt_order[COL_UNSELLABLE_LOSS] = 0.0
    rebuilt_order[COL_UNSELLABLE_LOSS] = pd.to_numeric(rebuilt_order[COL_UNSELLABLE_LOSS], errors="coerce").fillna(0.0)
    refund_loss_mask = pd.to_numeric(rebuilt_order[COL_REFUND_DISPLAY], errors="coerce").fillna(0.0) > 0
    rebuilt_order.loc[refund_loss_mask, COL_UNSELLABLE_LOSS] = (
        pd.to_numeric(rebuilt_order.loc[refund_loss_mask, COL_PRODUCT_COST], errors="coerce").fillna(0.0)
        + pd.to_numeric(rebuilt_order.loc[refund_loss_mask, COL_FIRST_LEG], errors="coerce").fillna(0.0)
        + pd.to_numeric(rebuilt_order.loc[refund_loss_mask, COL_TAIL], errors="coerce").fillna(0.0)
        + pd.to_numeric(rebuilt_order.loc[refund_loss_mask, COL_ORDER_AD], errors="coerce").fillna(0.0)
        + pd.to_numeric(rebuilt_order.loc[refund_loss_mask, COL_SEM], errors="coerce").fillna(0.0)
        + pd.to_numeric(rebuilt_order.loc[refund_loss_mask, COL_STORAGE], errors="coerce").fillna(0.0)
        + pd.to_numeric(rebuilt_order.loc[refund_loss_mask, COL_TAX], errors="coerce").fillna(0.0)
        + pd.to_numeric(rebuilt_order.loc[refund_loss_mask, COL_REVIEW], errors="coerce").fillna(0.0)
    ).round(2)
    rebuilt_order[COL_ORDER_PROFIT] = pd.to_numeric(rebuilt_order[COL_ORDER_PROFIT], errors="coerce").fillna(0.0).round(2)
    rebuilt_order[COL_GMV] = pd.to_numeric(rebuilt_order[COL_GMV], errors="coerce").fillna(0.0).round(2)
    # Recompute all order profits once with the unified unsellable-loss rule.
    rebuilt_order[COL_ORDER_PROFIT] = (
        pd.to_numeric(rebuilt_order[COL_GMV], errors="coerce").fillna(0.0)
        - pd.to_numeric(rebuilt_order[COL_PRODUCT_COST], errors="coerce").fillna(0.0)
        - pd.to_numeric(rebuilt_order[COL_FIRST_LEG], errors="coerce").fillna(0.0)
        - pd.to_numeric(rebuilt_order[COL_TAIL], errors="coerce").fillna(0.0)
        - pd.to_numeric(rebuilt_order[COL_COMMISSION], errors="coerce").fillna(0.0)
        - pd.to_numeric(rebuilt_order[COL_ORDER_AD], errors="coerce").fillna(0.0)
        - pd.to_numeric(rebuilt_order[COL_SEM], errors="coerce").fillna(0.0)
        - pd.to_numeric(rebuilt_order[COL_UNSELLABLE_LOSS], errors="coerce").fillna(0.0)
        - pd.to_numeric(rebuilt_order[COL_STORAGE], errors="coerce").fillna(0.0)
        - pd.to_numeric(rebuilt_order[COL_TAX], errors="coerce").fillna(0.0)
        - pd.to_numeric(rebuilt_order[COL_REVIEW], errors="coerce").fillna(0.0)
    ).round(2)
    rebuilt_order[COL_ORDER_MARGIN] = (
        rebuilt_order[COL_ORDER_PROFIT] / rebuilt_order[COL_GMV].replace(0, pd.NA)
    ).fillna(0.0).round(4)
    rebuilt_order = rebuilt_order.sort_values(["store_code", COL_ORDER_DATE, COL_ORDER_NO, COL_PO_NO, COL_PO_LINE_NO]).reset_index(drop=True)
    rebuilt_order = rebuilt_order[
        [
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
            COL_SEM,
            COL_REFUND_DISPLAY,
            COL_UNSELLABLE_LOSS,
            COL_STORAGE,
            COL_TAX,
            COL_REVIEW,
            COL_ORDER_PROFIT,
            COL_ORDER_MARGIN,
            "Carrier",
            "Tracking Number",
            "Shipping Method",
            "selfship_tail_match_type",
        ]
    ]

    rebuilt_summary = rebuild_store_summary(rebuilt_order)
    rebuilt_sku = rebuild_sku_detail(rebuilt_order)
    rebuilt_ym_sku = rebuilt_sku[rebuilt_sku["store_code"].eq(STORE_CODE_YM)].copy()
    rebuilt_pel_sku = rebuilt_sku[rebuilt_sku["store_code"].eq("WM_US_002")].copy()

    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        rebuilt_summary.to_excel(writer, sheet_name="store_summary", index=False)
        rebuilt_sku.to_excel(writer, sheet_name="sku_detail", index=False)
        rebuilt_ym_sku.to_excel(writer, sheet_name="ym_sku_detail", index=False)
        rebuilt_pel_sku.to_excel(writer, sheet_name="peluomoz_sku_detail", index=False)
        rebuilt_order.to_excel(writer, sheet_name="order_profit_detail", index=False)

    exact_count = int((alloc["match_type"] == "order_exact").sum())
    fallback_count = int((alloc["match_type"] != "order_exact").sum())
    print("created", output_path)
    print("exact_match_rows", exact_count)
    print("fallback_rows", fallback_count)
    print("ym_selfship_tail_total", round(float(alloc["allocated_tail_fee"].sum()), 2))
    print(rebuilt_summary.to_string(index=False))


if __name__ == "__main__":
    main()
