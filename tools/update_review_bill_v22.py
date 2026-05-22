from __future__ import annotations

from pathlib import Path

import pandas as pd


ROOT = Path(r"D:\Lucas\四月walmart数据")
INPUT_FILE = ROOT / "monthly_report_20260430_146sku_v21.xlsx"
OUTPUT_FILE = ROOT / "monthly_report_20260430_146sku_v22.xlsx"

YM_STORE = "WM_US_001"
YM_REVIEW_TOTAL = 286.42

COL_STORE = "store_code"
COL_STORE_NAME = "store_name"
COL_GMV = "GMV收入"
COL_ORDER_REVIEW = "订单测评分摊"
COL_ORDER_PROFIT = "订单真实利润"
COL_ORDER_MARGIN = "订单毛利率"
COL_REFUND = "订单退款影响"
COL_UNSELLABLE = "不可售货损"
COL_PRODUCT = "产品成本合计"
COL_FIRST = "头程合计"
COL_TAIL = "尾程成本合计"
COL_ORDER_AD = "订单广告费"
COL_SEM = "SEM分摊"
COL_STORAGE = "订单仓储分摊"
COL_TAX = "订单税费分摊"
COL_COMMISSION = "平台佣金合计"

COL_SKU = "SKU"
COL_SKU_NAME = "SKU中文品名"
COL_SKU_QTY = "4月销量"
COL_SKU_GMV = "GMV收入"
COL_SKU_UNIT_PRODUCT = "单件产品成本"
COL_SKU_UNIT_FIRST = "单件头程"
COL_SKU_UNIT_TAIL = "单件真实WFS尾程"
COL_SKU_UNIT_COMMISSION = "单件真实平台佣金"
COL_SKU_AD = "SKU广告费"
COL_SKU_REFUND = "SKU退款影响"
COL_SKU_UNSELLABLE = "SKU不可售货损"
COL_SKU_PROFIT = "SKU真实利润"
COL_SKU_MARGIN = "SKU毛利率"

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


def to_num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").fillna(0.0)


def allocate_total_by_weight(df: pd.DataFrame, mask: pd.Series, weight_col: str, total: float) -> pd.Series:
    weights = to_num(df.loc[mask, weight_col])
    if len(weights) == 0:
        return pd.Series(dtype=float)
    if float(weights.sum()) <= 0:
        alloc = pd.Series([total / len(weights)] * len(weights), index=weights.index)
    else:
        alloc = total * (weights / float(weights.sum()))
    alloc = alloc.round(2)
    diff = round(total - float(alloc.sum()), 2)
    if len(alloc) and abs(diff) > 0:
        idx = weights.idxmax() if float(weights.sum()) > 0 else alloc.index[0]
        alloc.loc[idx] = round(float(alloc.loc[idx]) + diff, 2)
    return alloc


def read_sheet(sheet_name: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    df = pd.read_excel(INPUT_FILE, sheet_name=sheet_name)
    return df.iloc[[0]].copy(), df.iloc[1:].copy().reset_index(drop=True)


def rebuild_order_detail(order_note: pd.DataFrame, order_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows = order_df.copy()
    numeric_cols = [
        COL_GMV, COL_ORDER_REVIEW, COL_ORDER_PROFIT, COL_REFUND, COL_UNSELLABLE,
        COL_PRODUCT, COL_FIRST, COL_TAIL, COL_ORDER_AD, COL_SEM, COL_STORAGE, COL_TAX, COL_COMMISSION
    ]
    for col in numeric_cols:
        rows[col] = to_num(rows[col])

    ym_mask = rows[COL_STORE].astype(str).eq(YM_STORE)
    rows.loc[ym_mask, COL_ORDER_REVIEW] = 0.0
    alloc = allocate_total_by_weight(rows, ym_mask, COL_GMV, YM_REVIEW_TOTAL)
    rows.loc[alloc.index, COL_ORDER_REVIEW] = alloc

    refund_mask = to_num(rows[COL_REFUND]) > 0
    rows.loc[refund_mask, COL_UNSELLABLE] = (
        rows.loc[refund_mask, COL_PRODUCT]
        + rows.loc[refund_mask, COL_FIRST]
        + rows.loc[refund_mask, COL_TAIL]
        + rows.loc[refund_mask, COL_ORDER_AD]
        + rows.loc[refund_mask, COL_SEM]
        + rows.loc[refund_mask, COL_STORAGE]
        + rows.loc[refund_mask, COL_TAX]
        + rows.loc[refund_mask, COL_ORDER_REVIEW]
    ).round(2)

    rows[COL_ORDER_PROFIT] = (
        rows[COL_GMV]
        - rows[COL_PRODUCT]
        - rows[COL_FIRST]
        - rows[COL_TAIL]
        - rows[COL_COMMISSION]
        - rows[COL_ORDER_AD]
        - rows[COL_SEM]
        - rows[COL_UNSELLABLE]
        - rows[COL_STORAGE]
        - rows[COL_TAX]
        - rows[COL_ORDER_REVIEW]
    ).round(2)
    rows[COL_ORDER_MARGIN] = (rows[COL_ORDER_PROFIT] / rows[COL_GMV].replace(0, pd.NA)).fillna(0.0).round(4)

    order_note = order_note.copy()
    order_note.at[0, COL_ORDER_REVIEW] = "订单行分摊测评成本; YM按286.42 USD分摊"
    order_note.at[0, COL_UNSELLABLE] = "有退款订单按产品+头程+尾程+商品广告+SEM+仓储+税费+测评计入"
    return order_note, rows


def rebuild_sku_sheet(note_df: pd.DataFrame, order_df: pd.DataFrame, meta_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    qty_col = order_df.columns[9]
    gmv_col = order_df.columns[10]
    product_col = order_df.columns[12]
    first_col = order_df.columns[14]
    tail_col = order_df.columns[16]
    commission_col = order_df.columns[18]
    refund_col = order_df.columns[21]
    unsellable_col = order_df.columns[22]
    grouped = (
        order_df.groupby([COL_STORE, COL_STORE_NAME, COL_SKU], dropna=False)
        .agg({
            qty_col: "sum",
            gmv_col: "sum",
            product_col: "sum",
            first_col: "sum",
            tail_col: "sum",
            commission_col: "sum",
            refund_col: "sum",
            unsellable_col: "sum",
        })
        .reset_index()
    )
    meta_cols = [COL_STORE, COL_SKU, COL_SKU_NAME, "汇报分组", "父体分组", "父体链接", COL_SKU_AD]
    meta = meta_df[meta_cols].drop_duplicates([COL_STORE, COL_SKU])
    rows = grouped.merge(meta, on=[COL_STORE, COL_SKU], how="left")
    rows.rename(columns={qty_col: COL_SKU_QTY, refund_col: COL_SKU_REFUND, unsellable_col: COL_SKU_UNSELLABLE}, inplace=True)

    qty = rows[COL_SKU_QTY].replace(0, 1.0)
    rows[COL_SKU_UNIT_PRODUCT] = (rows[COL_PRODUCT] / qty).round(4)
    rows[COL_SKU_UNIT_FIRST] = (rows[COL_FIRST] / qty).round(4)
    rows[COL_SKU_UNIT_TAIL] = (rows[COL_TAIL] / qty).round(4)
    rows[COL_SKU_UNIT_COMMISSION] = (rows[COL_COMMISSION] / qty).round(4)
    rows[COL_SKU_PROFIT] = (
        rows[COL_GMV]
        - rows[COL_PRODUCT]
        - rows[COL_FIRST]
        - rows[COL_TAIL]
        - rows[COL_COMMISSION]
        - to_num(rows[COL_SKU_AD])
        - rows[COL_SKU_UNSELLABLE]
    ).round(2)
    rows[COL_SKU_MARGIN] = (rows[COL_SKU_PROFIT] / rows[COL_GMV].replace(0, pd.NA)).fillna(0.0).round(4)

    column_order = [
        COL_STORE, COL_STORE_NAME, COL_SKU, COL_SKU_NAME, "汇报分组", "父体分组", "父体链接",
        COL_SKU_QTY, COL_GMV, COL_SKU_UNIT_PRODUCT, COL_SKU_UNIT_FIRST, COL_SKU_UNIT_TAIL, COL_SKU_UNIT_COMMISSION,
        COL_SKU_AD, COL_SKU_REFUND, COL_SKU_UNSELLABLE, COL_SKU_PROFIT, COL_SKU_MARGIN,
    ]
    note_df = note_df.copy()
    note_df.at[0, COL_SKU_PROFIT] = "GMV-产品成本-头程-尾程-佣金-SKU商品广告-不可售货损; 测评已通过不可售货损反映退款单影响"
    return note_df, rows[column_order].sort_values([COL_STORE, COL_SKU]).reset_index(drop=True)


def rebuild_summary(summary_note: pd.DataFrame, summary_df: pd.DataFrame, order_df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows = summary_df.copy()
    order_df = order_df.copy()
    for col in [COL_SUMMARY_GMV, COL_SUMMARY_PRODUCT, COL_SUMMARY_FIRST, COL_SUMMARY_TAIL, COL_SUMMARY_COMMISSION, COL_SUMMARY_AD, COL_SUMMARY_REFUND, COL_SUMMARY_UNSELLABLE, COL_SUMMARY_STORAGE, COL_SUMMARY_TAX]:
        rows[col] = to_num(rows[col])

    store_review = order_df.groupby(COL_STORE, dropna=False)[COL_ORDER_REVIEW].sum().round(2).to_dict()
    for idx, row in rows.iterrows():
        store_code = str(row[COL_STORE])
        rows.at[idx, COL_SUMMARY_REVIEW] = round(float(store_review.get(store_code, 0.0)), 2)
        rows.at[idx, COL_SUMMARY_PROFIT] = round(
            float(row[COL_SUMMARY_GMV])
            - float(row[COL_SUMMARY_PRODUCT])
            - float(row[COL_SUMMARY_FIRST])
            - float(row[COL_SUMMARY_TAIL])
            - float(row[COL_SUMMARY_COMMISSION])
            - float(row[COL_SUMMARY_AD])
            - float(row[COL_SUMMARY_UNSELLABLE])
            - float(row[COL_SUMMARY_STORAGE])
            - float(row[COL_SUMMARY_TAX])
            - float(rows.at[idx, COL_SUMMARY_REVIEW]),
            2,
        )

    summary_note = summary_note.copy()
    summary_note.at[0, COL_SUMMARY_REVIEW] = "4月测评成本; YM按实际账单286.42 USD"
    return summary_note, rows


def main() -> None:
    summary_note, summary_df = read_sheet("store_summary")
    sku_note, sku_df = read_sheet("sku_detail")
    ym_note, _ym_df_old = read_sheet("ym_sku_detail")
    pel_note, _pel_df_old = read_sheet("peluomoz_sku_detail")
    order_note, order_df = read_sheet("order_profit_detail")

    order_note, order_df = rebuild_order_detail(order_note, order_df)
    sku_note, sku_df_new = rebuild_sku_sheet(sku_note, order_df, sku_df)
    ym_note, ym_df_new = rebuild_sku_sheet(ym_note, order_df[order_df[COL_STORE] == YM_STORE].copy(), sku_df[sku_df[COL_STORE] == YM_STORE].copy())
    pel_note, pel_df_new = rebuild_sku_sheet(pel_note, order_df[order_df[COL_STORE] != YM_STORE].copy(), sku_df[sku_df[COL_STORE] != YM_STORE].copy())
    summary_note, summary_df = rebuild_summary(summary_note, summary_df, order_df)

    with pd.ExcelWriter(OUTPUT_FILE, engine="openpyxl") as writer:
        pd.concat([summary_note, summary_df], ignore_index=True).to_excel(writer, sheet_name="store_summary", index=False)
        pd.concat([sku_note, sku_df_new], ignore_index=True).to_excel(writer, sheet_name="sku_detail", index=False)
        pd.concat([ym_note, ym_df_new], ignore_index=True).to_excel(writer, sheet_name="ym_sku_detail", index=False)
        pd.concat([pel_note, pel_df_new], ignore_index=True).to_excel(writer, sheet_name="peluomoz_sku_detail", index=False)
        pd.concat([order_note, order_df], ignore_index=True).to_excel(writer, sheet_name="order_profit_detail", index=False)

    print("created", OUTPUT_FILE)
    print(summary_df[[COL_STORE, COL_SUMMARY_REVIEW, COL_SUMMARY_PROFIT]].to_string(index=False))


if __name__ == "__main__":
    main()
