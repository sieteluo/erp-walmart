from __future__ import annotations

from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from app.ui.display_name_map import field_label
from config.settings import EXPORT_DIR


class ExcelExportService:
    MONEY_KEYS = {
        "recent_3d_gmv", "baseline_7d_avg_gmv", "baseline_14d_avg_gmv", "gmv_impact",
        "current_price", "ad_spend", "ad_sales", "bid", "suggested_bid", "Bid",
    }
    PERCENT_KEYS = {
        "gmv_change_vs_7d_pct", "gmv_change_vs_14d_pct", "impression_change_pct",
        "impression_share", "ctr", "ctr_change_pct", "cvr", "cvr_change_pct",
        "ad_spend_change_pct", "ad_impression_share", "ad_traffic_change_pct",
        "sellable_rate",
        "suggested_bid_change_pct",
    }
    NUMERIC_WIDTH = 14
    TEXT_WIDTH = 16
    MEDIUM_TEXT_WIDTH = 22
    LONG_TEXT_WIDTH = 30
    LONG_TEXT_KEYS = {"product_name", "category_path", "reason_tags", "suggested_action", "operation_reason"}
    MEDIUM_TEXT_KEYS = {"main_reason", "campaign_name", "campaign_id", "store_name", "item_id", "sku"}

    def _safe_sheet_title(self, title: str) -> str:
        return str(title or "sheet")[:31]

    def _write_sheet(self, wb: Workbook, title: str, rows: list[dict], columns: list[str]) -> None:
        ws = wb.create_sheet(self._safe_sheet_title(title))
        ws.freeze_panes = "A2"
        ws.append([field_label(key) for key in columns])
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in rows:
            ws.append([row.get(key, "") if row.get(key, "") is not None else "" for key in columns])
        ws.auto_filter.ref = ws.dimensions
        for col_idx, key in enumerate(columns, start=1):
            if key in self.MONEY_KEYS or key in self.PERCENT_KEYS:
                width = self.NUMERIC_WIDTH
            elif key in self.LONG_TEXT_KEYS:
                width = self.LONG_TEXT_WIDTH
            elif key in self.MEDIUM_TEXT_KEYS:
                width = self.MEDIUM_TEXT_WIDTH
            else:
                width = self.TEXT_WIDTH
            for row_idx in range(2, ws.max_row + 1):
                value = ws.cell(row_idx, col_idx).value
                width = min(max(width, len(str(value or "")) + 2), self.LONG_TEXT_WIDTH)
                if key in self.MONEY_KEYS:
                    ws.cell(row_idx, col_idx).number_format = '#,##0.00'
                elif key in self.PERCENT_KEYS:
                    ws.cell(row_idx, col_idx).number_format = '0.00%'
            ws.column_dimensions[get_column_letter(col_idx)].width = width

    def _write_raw_sheet(self, wb: Workbook, title: str, rows: list[dict], columns: list[str]) -> None:
        ws = wb.create_sheet(self._safe_sheet_title(title))
        ws.freeze_panes = "A2"
        ws.append(columns)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in rows:
            ws.append([row.get(key, "") if row.get(key, "") is not None else "" for key in columns])
        ws.auto_filter.ref = ws.dimensions
        for col_idx, key in enumerate(columns, start=1):
            width = self.NUMERIC_WIDTH if key in self.MONEY_KEYS or key in self.PERCENT_KEYS or key in {"Bid"} else self.TEXT_WIDTH
            for row_idx in range(2, ws.max_row + 1):
                value = ws.cell(row_idx, col_idx).value
                width = min(max(width, len(str(value or "")) + 2), self.MEDIUM_TEXT_WIDTH)
                if key in self.MONEY_KEYS:
                    ws.cell(row_idx, col_idx).number_format = '#,##0.00'
            ws.column_dimensions[get_column_letter(col_idx)].width = width
