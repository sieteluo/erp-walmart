from __future__ import annotations

from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from app.models.db import ensure_return_reason_schema, get_connection
from app.utils.export_filename import build_spreadsheet_path
from config.settings import EXPORT_DIR


class ReturnReasonService:
    GARDEN_FENCE_SKUS = (
        "WMA35GF1PCS",
        "WMA35GF7PCS",
        "WMA22GF10PCS",
        "WMA06GFD7P",
        "WMA06GFD14P",
        "WMA07GFD7P",
        "WMA07GFD14P",
    )

    def _fetch_rows(self, query: str, params: tuple) -> list[dict]:
        ensure_return_reason_schema()
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    def get_garden_fence_reason_distribution(self) -> tuple[list[dict], list[dict]]:
        placeholders = ",".join("?" for _ in self.GARDEN_FENCE_SKUS)
        summary_rows = self._fetch_rows(
            f"""
            WITH sku_totals AS (
                SELECT sku, COUNT(*) AS total_return_lines
                FROM return_order_reasons
                WHERE sku IN ({placeholders})
                GROUP BY sku
            )
            SELECT
                r.sku,
                MAX(COALESCE(NULLIF(r.product_name, ''), r.sku)) AS product_name,
                COALESCE(NULLIF(r.return_reason, ''), 'UNKNOWN') AS return_reason,
                COUNT(*) AS return_line_count,
                COUNT(DISTINCT r.store_code || '|' || r.return_order_id) AS return_order_count,
                ROUND(SUM(COALESCE(r.line_total, 0)), 2) AS line_total_usd,
                ROUND(CAST(COUNT(*) AS REAL) / NULLIF(MAX(t.total_return_lines), 0), 4) AS reason_share
            FROM return_order_reasons r
            LEFT JOIN sku_totals t ON t.sku = r.sku
            WHERE r.sku IN ({placeholders})
            GROUP BY r.sku, COALESCE(NULLIF(r.return_reason, ''), 'UNKNOWN')
            ORDER BY r.sku, return_line_count DESC, return_reason
            """,
            self.GARDEN_FENCE_SKUS + self.GARDEN_FENCE_SKUS,
        )
        detail_rows = self._fetch_rows(
            f"""
            SELECT
                store_code,
                store_name,
                sku,
                product_name,
                return_order_id,
                return_order_line_number,
                customer_order_id,
                purchase_order_id,
                seller_order_id,
                return_reason,
                return_description,
                current_refund_status,
                line_status,
                refund_mode,
                return_type,
                refund_channel,
                return_channel,
                quantity,
                unit_price,
                line_total,
                total_refund_amount,
                return_order_date,
                status_time,
                event_tags,
                event_descriptions,
                updated_at
            FROM return_order_reasons
            WHERE sku IN ({placeholders})
            ORDER BY sku, return_order_date DESC, return_order_id DESC, return_order_line_number DESC
            """,
            self.GARDEN_FENCE_SKUS,
        )
        return summary_rows, detail_rows

    def export_garden_fence_reason_distribution(self) -> str:
        summary_rows, detail_rows = self.get_garden_fence_reason_distribution()

        wb = Workbook()
        summary_ws = wb.active
        summary_ws.title = "reason_summary"
        detail_ws = wb.create_sheet("reason_detail")

        summary_columns = [
            "sku",
            "product_name",
            "return_reason",
            "return_line_count",
            "return_order_count",
            "line_total_usd",
            "reason_share",
        ]
        detail_columns = [
            "store_code",
            "store_name",
            "sku",
            "product_name",
            "return_order_id",
            "return_order_line_number",
            "customer_order_id",
            "purchase_order_id",
            "seller_order_id",
            "return_reason",
            "return_description",
            "current_refund_status",
            "line_status",
            "refund_mode",
            "return_type",
            "refund_channel",
            "return_channel",
            "quantity",
            "unit_price",
            "line_total",
            "total_refund_amount",
            "return_order_date",
            "status_time",
            "event_tags",
            "event_descriptions",
            "updated_at",
        ]

        self._write_sheet(summary_ws, summary_rows, summary_columns, percent_keys={"reason_share"})
        self._write_sheet(detail_ws, detail_rows, detail_columns)

        sku_count = len({str(row.get("sku", "")).strip() for row in detail_rows if str(row.get("sku", "")).strip()})
        business_date = max((str(row.get("return_order_date", "")).strip() for row in detail_rows), default="") or datetime.now()
        output_path = build_spreadsheet_path(Path(EXPORT_DIR), "exception_report", business_date, sku_count)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(output_path)
        return str(output_path)

    @staticmethod
    def _write_sheet(ws, rows: list[dict], columns: list[str], percent_keys: set[str] | None = None) -> None:
        percent_keys = percent_keys or set()
        ws.freeze_panes = "A2"
        ws.append(columns)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in rows:
            ws.append([row.get(column, "") if row.get(column, "") is not None else "" for column in columns])
        ws.auto_filter.ref = ws.dimensions
        for col_idx, key in enumerate(columns, start=1):
            width = len(key) + 2
            for row_idx in range(2, ws.max_row + 1):
                value = ws.cell(row_idx, col_idx).value
                width = min(max(width, len(str(value or "")) + 2), 36)
                if key in percent_keys:
                    ws.cell(row_idx, col_idx).number_format = "0.00%"
                elif key.endswith("_usd") or key in {"unit_price", "line_total", "total_refund_amount"}:
                    ws.cell(row_idx, col_idx).number_format = "#,##0.00"
            ws.column_dimensions[get_column_letter(col_idx)].width = width
