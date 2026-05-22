from __future__ import annotations

import sqlite3
from pathlib import Path

from openpyxl import load_workbook


ROOT_BASE = Path(r"D:\Lucas")
DB_PATH = Path(r"D:\walmart_erp\data\walmart_erp.db")
INPUT_REPORT = "monthly_report_20260430_146sku_v16.xlsx"
OUTPUT_REPORT = "monthly_report_20260430_146sku_v17.xlsx"


def find_april_root() -> Path:
    return next(
        p for p in ROOT_BASE.iterdir() if "walmart" in p.name.lower() and ord(p.name[0]) == 0x56DB
    )


def build_sku_meta() -> dict[str, dict[str, str]]:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute(
        """
        SELECT sku,
               COALESCE(NULLIF(TRIM(product_group), ''), '其他') AS report_group,
               COALESCE(NULLIF(TRIM(parent_sku), ''), NULLIF(TRIM(sku), ''), '') AS parent_group_key,
               COALESCE(NULLIF(TRIM(item_page_url), ''), '') AS item_page_url
        FROM sku_master
        """
    )
    rows = [dict(row) for row in cur.fetchall()]
    conn.close()

    # Choose one representative URL per parent group.
    parent_url_map: dict[str, str] = {}
    for row in rows:
        parent_key = str(row.get("parent_group_key") or "").strip()
        url = str(row.get("item_page_url") or "").strip()
        if parent_key and url and parent_key not in parent_url_map:
            parent_url_map[parent_key] = url

    payload: dict[str, dict[str, str]] = {}
    for row in rows:
        sku = str(row.get("sku") or "").strip()
        parent_key = str(row.get("parent_group_key") or "").strip() or sku
        payload[sku] = {
            "report_group": str(row.get("report_group") or "").strip() or "其他",
            "parent_group_key": parent_key,
            "parent_link": parent_url_map.get(parent_key, str(row.get("item_page_url") or "").strip()),
        }
    return payload


def add_columns_to_sheet(ws, meta_map: dict[str, dict[str, str]]) -> None:
    headers = [ws.cell(row=1, column=i).value for i in range(1, ws.max_column + 1)]
    if "汇报分组" in headers:
        return

    insert_at = headers.index("SKU中文品名") + 2  # after SKU中文品名
    ws.insert_cols(insert_at, amount=3)
    ws.cell(row=1, column=insert_at, value="汇报分组")
    ws.cell(row=1, column=insert_at + 1, value="父体分组")
    ws.cell(row=1, column=insert_at + 2, value="父体链接")

    # Notes row exists at row 2 in v16.
    ws.cell(row=2, column=insert_at, value="sku_master.product_group; 空值写其他")
    ws.cell(row=2, column=insert_at + 1, value="按sku_master.parent_sku分组; 空值回退SKU自身")
    ws.cell(row=2, column=insert_at + 2, value="按父体分组选择代表item_page_url")

    # Rebuild current header positions after insertion.
    new_headers = [ws.cell(row=1, column=i).value for i in range(1, ws.max_column + 1)]
    sku_col = new_headers.index("SKU") + 1

    for row_idx in range(3, ws.max_row + 1):
        sku = str(ws.cell(row=row_idx, column=sku_col).value or "").strip()
        meta = meta_map.get(sku, {})
        ws.cell(row=row_idx, column=insert_at, value=meta.get("report_group", "其他"))
        ws.cell(row=row_idx, column=insert_at + 1, value=meta.get("parent_group_key", sku))
        ws.cell(row=row_idx, column=insert_at + 2, value=meta.get("parent_link", ""))


def main() -> None:
    root = find_april_root()
    input_path = root / INPUT_REPORT
    output_path = root / OUTPUT_REPORT

    meta_map = build_sku_meta()
    wb = load_workbook(input_path)
    for sheet_name in ["sku_detail", "ym_sku_detail", "peluomoz_sku_detail"]:
        add_columns_to_sheet(wb[sheet_name], meta_map)
    wb.save(output_path)
    print(output_path)


if __name__ == "__main__":
    main()
