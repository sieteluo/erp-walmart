from __future__ import annotations

from pathlib import Path

import pandas as pd


ROOT = Path(r"D:\Lucas\四月walmart数据")
MARCH_ROOT = Path(r"D:\Lucas\三月walmart数据")
INPUT_FILE = ROOT / "monthly_report_20260430_146sku_v20.xlsx"
OUTPUT_FILE = ROOT / "monthly_report_20260430_146sku_v21.xlsx"

COL_STORE = "store_code"
COL_STORE_NAME = "store_name"
COL_SKU = "SKU"
COL_SKU_NAME = "SKU中文品名"
COL_SKU_QTY = "4月销量"
COL_GMV = "GMV收入"
COL_PRODUCT_UNIT = "单件产品成本"
COL_FIRST_UNIT = "单件头程"
COL_TAIL_UNIT = "单件真实WFS尾程"
COL_COMMISSION_UNIT = "单件真实平台佣金"
COL_SKU_AD = "SKU广告费"
COL_SKU_REFUND = "SKU退款影响"
COL_SKU_UNSELLABLE = "SKU不可售货损"
COL_SKU_PROFIT = "SKU真实利润"
COL_SKU_MARGIN = "SKU毛利率"

COL_ORDER_NO = "订单号"
COL_PO = "PO号"
COL_LINE = "PO行号"
COL_ORDER_DATE = "订单日期"
COL_QTY = "数量"
COL_ORDER_AD = "订单广告费"
COL_SEM = "SEM分摊"
COL_REFUND = "订单退款影响"
COL_ORDER_UNSELLABLE = "不可售货损"
COL_ORDER_PROFIT = "订单真实利润"
COL_ORDER_MARGIN = "订单毛利率"
COL_PRODUCT_TOTAL = "产品成本合计"
COL_FIRST_TOTAL = "头程合计"
COL_TAIL_TOTAL = "尾程成本合计"
COL_COMMISSION_TOTAL = "平台佣金合计"
COL_STORAGE = "订单仓储分摊"
COL_TAX = "订单税费分摊"
COL_REVIEW = "订单测评分摊"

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


APRIL_START = pd.Timestamp("2026-04-01")
APRIL_END = pd.Timestamp("2026-04-30 23:59:59")


def to_num(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce").fillna(0.0)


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


def allocate_by_weight(df: pd.DataFrame, group_col: str, weight_col: str, target_map: dict[str, float], out_col: str) -> pd.DataFrame:
    rows = df.copy()
    rows[out_col] = 0.0
    for key, total in target_map.items():
        mask = rows[group_col].astype(str) == str(key)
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
            max_idx = weights.idxmax() if float(weights.sum()) > 0 else alloc.index[0]
            alloc.loc[max_idx] = round(float(alloc.loc[max_idx]) + diff, 2)
        rows.loc[mask, out_col] = alloc
    return rows


def load_item_to_sku_map(store_folder: Path) -> dict[str, str]:
    inventory_file = next(p for p in store_folder.iterdir() if p.suffix == ".xlsx" and "inventory" in p.name.lower())
    df = pd.read_excel(inventory_file)
    df["item_key"] = df["Item ID"].map(norm_text)
    df["sku_key"] = df["SKU"].astype(str).str.strip()
    df = df[(df["item_key"] != "") & (df["sku_key"] != "")]
    return df.drop_duplicates("item_key").set_index("item_key")["sku_key"].to_dict()


def load_direct_ad_map(store_folder: Path, store_code: str) -> tuple[dict[tuple[str, str], float], float]:
    ad_file = next(p for p in store_folder.iterdir() if p.suffix == ".xlsx" and "广告" in p.name and "Campaign" not in p.name)
    item_map = load_item_to_sku_map(store_folder)
    df = pd.read_excel(ad_file, header=None)
    df = df.iloc[2:, [0, 3]].copy()
    df.columns = ["item_id", "ad_spend"]
    df["item_key"] = df["item_id"].map(norm_text)
    df["ad_spend"] = to_num(df["ad_spend"])
    df["sku_key"] = df["item_key"].map(item_map)
    df = df[df["sku_key"].notna()].copy()
    grouped = df.groupby("sku_key", dropna=False)["ad_spend"].sum().round(2)
    result = {(store_code, sku): float(val) for sku, val in grouped.items()}
    return result, round(float(grouped.sum()), 2)


def load_order_sources() -> pd.DataFrame:
    files: list[tuple[str, Path]] = []
    files.extend(("WM_US_001", p) for p in sorted((ROOT / "YM").glob("PO_Data*.xlsx")))
    files.append(("WM_US_002", ROOT / "peluomoz" / "订单.xlsx"))
    files.extend(("WM_US_001", p) for p in sorted((MARCH_ROOT / "YM").glob("orders-*.xlsx")))
    files.extend(("WM_US_002", p) for p in sorted((MARCH_ROOT / "peluomoz").glob("orders-*.xlsx")))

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
    orders["order_month"] = orders["order_date"].dt.strftime("%Y-%m")
    orders["sku"] = orders["sku"].astype(str).str.strip()
    orders["qty"] = to_num(orders["qty"])
    orders = orders.dropna(subset=["order_date"])
    orders = orders[(orders["po_key"] != "") & (orders["line_key"] != "")]
    orders = orders.sort_values("order_date").drop_duplicates(["store_code", "po_key", "line_key"], keep="first")
    return orders[["store_code", "po_key", "line_key", "order_month", "sku", "qty"]].copy()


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


def read_sheet_with_note(sheet_name: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    df = pd.read_excel(INPUT_FILE, sheet_name=sheet_name)
    note = df.iloc[[0]].copy()
    data = df.iloc[1:].copy().reset_index(drop=True)
    return note, data


def rebuild_order_detail(
    order_note: pd.DataFrame,
    order_df: pd.DataFrame,
    direct_ad_map: dict[tuple[str, str], float],
    direct_ad_totals: dict[str, float],
    sem_totals: dict[str, float],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows = order_df.copy()
    for col in [
        COL_QTY, COL_GMV, COL_PRODUCT_TOTAL, COL_FIRST_TOTAL, COL_TAIL_TOTAL, COL_COMMISSION_TOTAL,
        COL_STORAGE, COL_TAX, COL_REVIEW, COL_REFUND
    ]:
        rows[col] = to_num(rows[col])

    rows["sku_key"] = rows[COL_SKU].astype(str).str.strip()
    rows["store_code_key"] = rows[COL_STORE].astype(str).str.strip()
    rows["sku_qty_total"] = rows.groupby(["store_code_key", "sku_key"])[COL_QTY].transform("sum").replace(0, 1.0)
    rows["direct_sku_total"] = [
        float(direct_ad_map.get((store_code, sku), 0.0))
        for store_code, sku in zip(rows["store_code_key"], rows["sku_key"])
    ]
    rows["direct_sku_unit"] = rows["direct_sku_total"] / rows["sku_qty_total"]
    rows[COL_ORDER_AD] = (rows["direct_sku_unit"] * rows[COL_QTY]).round(2)

    rows = allocate_by_weight(rows, "store_code_key", COL_GMV, sem_totals, COL_SEM)

    refund_mask = to_num(rows[COL_REFUND]) > 0
    rows[COL_ORDER_UNSELLABLE] = 0.0
    rows.loc[refund_mask, COL_ORDER_UNSELLABLE] = (
        rows.loc[refund_mask, COL_PRODUCT_TOTAL]
        + rows.loc[refund_mask, COL_FIRST_TOTAL]
        + rows.loc[refund_mask, COL_TAIL_TOTAL]
        + rows.loc[refund_mask, COL_ORDER_AD]
        + rows.loc[refund_mask, COL_SEM]
        + rows.loc[refund_mask, COL_STORAGE]
        + rows.loc[refund_mask, COL_TAX]
        + rows.loc[refund_mask, COL_REVIEW]
    ).round(2)

    rows[COL_ORDER_PROFIT] = (
        rows[COL_GMV]
        - rows[COL_PRODUCT_TOTAL]
        - rows[COL_FIRST_TOTAL]
        - rows[COL_TAIL_TOTAL]
        - rows[COL_COMMISSION_TOTAL]
        - rows[COL_ORDER_AD]
        - rows[COL_SEM]
        - rows[COL_ORDER_UNSELLABLE]
        - rows[COL_STORAGE]
        - rows[COL_TAX]
        - rows[COL_REVIEW]
    ).round(2)
    rows[COL_ORDER_MARGIN] = (rows[COL_ORDER_PROFIT] / rows[COL_GMV].replace(0, pd.NA)).fillna(0.0).round(4)

    order_note = order_note.copy()
    order_note.at[0, COL_ORDER_AD] = "订单行商品广告费; 仅商品广告原表真实spend按SKU销量分摊"
    order_note.at[0, COL_SEM] = "店铺SEM广告; 按订单行GMV分摊"
    order_note.at[0, COL_ORDER_UNSELLABLE] = "有退款订单按产品+头程+尾程+商品广告+SEM+仓储+税费+测评计入"
    order_note.at[0, COL_ORDER_PROFIT] = "GMV-产品成本-头程-尾程-佣金-商品广告-SEM-不可售货损-仓储-税费-测评"

    rows = rows.drop(columns=["sku_key", "store_code_key", "sku_qty_total", "direct_sku_total", "direct_sku_unit"])
    return order_note, rows


def rebuild_sku_detail(sku_note: pd.DataFrame, order_df: pd.DataFrame, base_sku_df: pd.DataFrame, direct_ad_map: dict[tuple[str, str], float]) -> tuple[pd.DataFrame, pd.DataFrame]:
    grouped = (
        order_df.groupby([COL_STORE, COL_STORE_NAME, COL_SKU], dropna=False)
        .agg(
            {
                COL_QTY: "sum",
                COL_GMV: "sum",
                COL_PRODUCT_TOTAL: "sum",
                COL_FIRST_TOTAL: "sum",
                COL_TAIL_TOTAL: "sum",
                COL_COMMISSION_TOTAL: "sum",
                COL_REFUND: "sum",
                COL_ORDER_UNSELLABLE: "sum",
            }
        )
        .reset_index()
    )
    meta_cols = [COL_STORE, COL_SKU, COL_SKU_NAME, "汇报分组", "父体分组", "父体链接"]
    meta = base_sku_df[meta_cols].drop_duplicates([COL_STORE, COL_SKU])
    rows = grouped.merge(meta, on=[COL_STORE, COL_SKU], how="left")
    rows.rename(columns={COL_QTY: COL_SKU_QTY, COL_REFUND: COL_SKU_REFUND, COL_ORDER_UNSELLABLE: COL_SKU_UNSELLABLE}, inplace=True)

    qty = rows[COL_SKU_QTY].replace(0, 1.0)
    rows[COL_PRODUCT_UNIT] = (rows[COL_PRODUCT_TOTAL] / qty).round(4)
    rows[COL_FIRST_UNIT] = (rows[COL_FIRST_TOTAL] / qty).round(4)
    rows[COL_TAIL_UNIT] = (rows[COL_TAIL_TOTAL] / qty).round(4)
    rows[COL_COMMISSION_UNIT] = (rows[COL_COMMISSION_TOTAL] / qty).round(4)
    rows[COL_SKU_AD] = [
        round(float(direct_ad_map.get((store_code, sku), 0.0)), 2)
        for store_code, sku in zip(rows[COL_STORE].astype(str), rows[COL_SKU].astype(str))
    ]
    rows[COL_SKU_PROFIT] = (
        rows[COL_GMV]
        - rows[COL_PRODUCT_TOTAL]
        - rows[COL_FIRST_TOTAL]
        - rows[COL_TAIL_TOTAL]
        - rows[COL_COMMISSION_TOTAL]
        - rows[COL_SKU_AD]
        - rows[COL_SKU_UNSELLABLE]
    ).round(2)
    rows[COL_SKU_MARGIN] = (rows[COL_SKU_PROFIT] / rows[COL_GMV].replace(0, pd.NA)).fillna(0.0).round(4)

    column_order = [
        COL_STORE, COL_STORE_NAME, COL_SKU, COL_SKU_NAME, "汇报分组", "父体分组", "父体链接",
        COL_SKU_QTY, COL_GMV, COL_PRODUCT_UNIT, COL_FIRST_UNIT, COL_TAIL_UNIT, COL_COMMISSION_UNIT,
        COL_SKU_AD, COL_SKU_REFUND, COL_SKU_UNSELLABLE, COL_SKU_PROFIT, COL_SKU_MARGIN,
    ]
    rows = rows[column_order].sort_values([COL_STORE, COL_SKU]).reset_index(drop=True)

    sku_note = sku_note.copy()
    sku_note.at[0, COL_SKU_AD] = "SKU商品广告费; 仅商品广告原表真实spend, 不含SEM"
    sku_note.at[0, COL_SKU_PROFIT] = "GMV-产品成本-头程-尾程-佣金-SKU商品广告-不可售货损; 不含SEM"

    return sku_note, rows


def rebuild_refund_payload(order_df: pd.DataFrame, sku_df: pd.DataFrame) -> dict[str, dict[str, float]]:
    orders_map = load_order_sources().set_index(["store_code", "po_key", "line_key"]).to_dict("index")

    order_df = order_df.copy()
    order_df["po_key"] = order_df[COL_PO].map(norm_text)
    order_df["line_key"] = order_df[COL_LINE].map(norm_text)
    order_unsellable = (
        order_df.sort_values([COL_STORE, "po_key", "line_key"])
        .drop_duplicates([COL_STORE, "po_key", "line_key"], keep="first")
        .set_index([COL_STORE, "po_key", "line_key"])[COL_ORDER_UNSELLABLE]
        .to_dict()
    )

    sku_df = sku_df.copy()
    sku_df["fallback_unsellable_unit"] = (
        to_num(sku_df[COL_PRODUCT_UNIT]) + to_num(sku_df[COL_FIRST_UNIT]) + to_num(sku_df[COL_TAIL_UNIT])
    ).round(4)
    fallback_unit = sku_df.set_index([COL_STORE, COL_SKU])["fallback_unsellable_unit"].to_dict()

    summary: dict[str, dict[str, float]] = {
        "WM_US_001": {"cur_refund": 0.0, "his_refund": 0.0, "cur_unsellable": 0.0, "his_unsellable": 0.0},
        "WM_US_002": {"cur_refund": 0.0, "his_refund": 0.0, "cur_unsellable": 0.0, "his_unsellable": 0.0},
    }

    for store_code, folder_name in [("WM_US_001", "YM"), ("WM_US_002", "peluomoz")]:
        refunds = load_refunds(ROOT / folder_name)
        for row in refunds.itertuples(index=False):
            key = (store_code, row.po_key, row.line_key)
            source = orders_map.get(key, {})
            order_month = str(source.get("order_month") or "")
            bucket = "cur" if order_month == "2026-04" else "his"
            summary[store_code][f"{bucket}_refund"] += float(row.refund_amount)
            if key in order_unsellable:
                unsellable = float(order_unsellable[key])
            else:
                sku = str(source.get("sku") or "").strip()
                qty = float(source.get("qty") or 0.0)
                unsellable = round(float(fallback_unit.get((store_code, sku), 0.0)) * qty, 2)
            summary[store_code][f"{bucket}_unsellable"] += unsellable

    for store_code in summary:
        for key in summary[store_code]:
            summary[store_code][key] = round(float(summary[store_code][key]), 2)
        summary[store_code]["refund_total"] = round(summary[store_code]["cur_refund"] + summary[store_code]["his_refund"], 2)
        summary[store_code]["unsellable_total"] = round(summary[store_code]["cur_unsellable"] + summary[store_code]["his_unsellable"], 2)
    return summary


def rebuild_store_summary(summary_note: pd.DataFrame, summary_df: pd.DataFrame, ad_totals: dict[str, float], refund_payload: dict[str, dict[str, float]]) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows = summary_df.copy()
    for col in [COL_SUMMARY_GMV, COL_SUMMARY_PRODUCT, COL_SUMMARY_FIRST, COL_SUMMARY_TAIL, COL_SUMMARY_COMMISSION, COL_SUMMARY_STORAGE, COL_SUMMARY_TAX, COL_SUMMARY_REVIEW]:
        rows[col] = to_num(rows[col])

    rows[COL_SUMMARY_AD] = [
        round(float(ad_totals.get(str(store_code), 0.0)), 2)
        for store_code in rows[COL_STORE].astype(str)
    ]
    for idx, row in rows.iterrows():
        store_code = str(row[COL_STORE])
        payload = refund_payload.get(store_code, {})
        rows.at[idx, COL_SUMMARY_REFUND] = payload.get("refund_total", 0.0)
        rows.at[idx, COL_SUMMARY_UNSELLABLE] = payload.get("unsellable_total", 0.0)
        rows.at[idx, COL_SUMMARY_CUR_REFUND] = payload.get("cur_refund", 0.0)
        rows.at[idx, COL_SUMMARY_HIS_REFUND] = payload.get("his_refund", 0.0)
        rows.at[idx, COL_SUMMARY_CUR_UNSELLABLE] = payload.get("cur_unsellable", 0.0)
        rows.at[idx, COL_SUMMARY_HIS_UNSELLABLE] = payload.get("his_unsellable", 0.0)
        rows.at[idx, COL_SUMMARY_PROFIT] = round(
            float(row[COL_SUMMARY_GMV])
            - float(row[COL_SUMMARY_PRODUCT])
            - float(row[COL_SUMMARY_FIRST])
            - float(row[COL_SUMMARY_TAIL])
            - float(row[COL_SUMMARY_COMMISSION])
            - float(rows.at[idx, COL_SUMMARY_AD])
            - float(rows.at[idx, COL_SUMMARY_UNSELLABLE])
            - float(row[COL_SUMMARY_STORAGE])
            - float(row[COL_SUMMARY_TAX])
            - float(row[COL_SUMMARY_REVIEW]),
            2,
        )

    summary_note = summary_note.copy()
    summary_note.at[0, COL_SUMMARY_AD] = "广告发生月; 商品广告原表真实spend+SEM"
    summary_note.at[0, COL_SUMMARY_PROFIT] = "GMV-产品成本-头程-WFS尾程-平台佣金-商品广告-SEM-不可售货损-仓储费-税费-测评成本"
    return summary_note, rows


def main() -> None:
    summary_note, summary_df = read_sheet_with_note("store_summary")
    sku_note, sku_df_base = read_sheet_with_note("sku_detail")
    ym_note, ym_base = read_sheet_with_note("ym_sku_detail")
    pel_note, pel_base = read_sheet_with_note("peluomoz_sku_detail")
    order_note, order_df = read_sheet_with_note("order_profit_detail")

    direct_ad_map: dict[tuple[str, str], float] = {}
    direct_ad_totals: dict[str, float] = {}
    ym_map, ym_direct_total = load_direct_ad_map(ROOT / "YM", "WM_US_001")
    pel_map, pel_direct_total = load_direct_ad_map(ROOT / "peluomoz", "WM_US_002")
    direct_ad_map.update(ym_map)
    direct_ad_map.update(pel_map)
    direct_ad_totals["WM_US_001"] = ym_direct_total
    direct_ad_totals["WM_US_002"] = pel_direct_total

    summary_df[COL_SUMMARY_AD] = to_num(summary_df[COL_SUMMARY_AD])
    sem_totals = {
        str(store_code): round(float(total) - float(direct_ad_totals.get(str(store_code), 0.0)), 2)
        for store_code, total in zip(summary_df[COL_STORE], summary_df[COL_SUMMARY_AD])
    }
    final_ad_totals = {
        store_code: round(direct_ad_totals.get(store_code, 0.0) + sem_totals.get(store_code, 0.0), 2)
        for store_code in sem_totals
    }

    order_note, order_df = rebuild_order_detail(order_note, order_df, direct_ad_map, direct_ad_totals, sem_totals)
    sku_note, sku_df = rebuild_sku_detail(sku_note, order_df, sku_df_base, direct_ad_map)
    ym_note = sku_note.copy()
    pel_note = sku_note.copy()
    ym_df = sku_df[sku_df[COL_STORE] == "WM_US_001"].copy().reset_index(drop=True)
    pel_df = sku_df[sku_df[COL_STORE] == "WM_US_002"].copy().reset_index(drop=True)

    refund_payload = rebuild_refund_payload(order_df, sku_df)
    summary_note, summary_df = rebuild_store_summary(summary_note, summary_df, final_ad_totals, refund_payload)

    with pd.ExcelWriter(OUTPUT_FILE, engine="openpyxl") as writer:
        pd.concat([summary_note, summary_df], ignore_index=True).to_excel(writer, sheet_name="store_summary", index=False)
        pd.concat([sku_note, sku_df], ignore_index=True).to_excel(writer, sheet_name="sku_detail", index=False)
        pd.concat([ym_note, ym_df], ignore_index=True).to_excel(writer, sheet_name="ym_sku_detail", index=False)
        pd.concat([pel_note, pel_df], ignore_index=True).to_excel(writer, sheet_name="peluomoz_sku_detail", index=False)
        pd.concat([order_note, order_df], ignore_index=True).to_excel(writer, sheet_name="order_profit_detail", index=False)

    print("created", OUTPUT_FILE)
    print("direct_ad_totals", direct_ad_totals)
    print("sem_totals", sem_totals)
    print(summary_df[[COL_STORE, COL_SUMMARY_AD, COL_SUMMARY_PROFIT]].to_string(index=False))


if __name__ == "__main__":
    main()
