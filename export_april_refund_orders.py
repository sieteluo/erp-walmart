from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from app.models.db import get_connection
from config.settings import EXPORT_DIR


APRIL_PREFIX = "2026-04"
UTC = ZoneInfo("UTC")
CN_TZ = ZoneInfo("Asia/Shanghai")

RETURN_REASON_CN = {
    "NO_LONGER_WANTED": "不想要了",
    "NOT_AS_DESCRIBED_PICTURED": "与描述/图片不符",
    "DEFECTIVE": "商品有缺陷",
    "DIFFICULT_TO_SETUP_NOT_COMPATIBLE": "安装困难/不兼容",
    "INCORRECT_ITEM": "收到错误商品",
    "BOUGHT_SOMEWHERE_ELSE": "在别处购买",
    "LOST_IN_TRANSIT": "运输丢失",
    "DAMAGED": "商品破损",
    "RETURN_TO_SENDER": "退回发件人",
    "LOWER_PRICE": "价格更低",
    "ARRIVED_LATE": "到货太晚",
    "OTHER": "其他",
    "Other": "其他",
}

STATUS_CN = {
    "REFUND_COMPLETED": "已退款",
    "REFUND_INITIATED": "退款处理中",
    "NOT_REFUNDED": "未退款",
    "CANCELLED": "已取消",
    "COMPLETED": "已完成",
    "INITIATED": "已发起",
}


def parse_utc_text(value: str) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    except ValueError:
        return None


def to_cn_time_text(value: str) -> str:
    dt = parse_utc_text(value)
    if not dt:
        return ""
    return dt.astimezone(CN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def calc_days_between(start_text: str, end_text: str) -> float | None:
    start_dt = parse_utc_text(start_text)
    end_dt = parse_utc_text(end_text)
    if not start_dt or not end_dt:
        return None
    return round((end_dt - start_dt).total_seconds() / 86400, 2)


def fetch_detail_rows(deduped_only: bool = True) -> list[dict]:
    conn = get_connection()
    try:
        cursor = conn.cursor()
        dedupe_filter = "WHERE dedupe_rank = 1" if deduped_only else ""
        cursor.execute(
            f"""
            WITH base AS (
                SELECT
                    r.store_code,
                    r.store_name,
                    COALESCE(NULLIF(r.purchase_order_id, ''), NULLIF(r.customer_order_id, ''), r.return_order_id) AS purchase_order_id,
                    r.customer_order_id,
                    r.return_order_id,
                    r.return_order_line_number,
                    r.seller_order_id,
                    r.sku,
                    COALESCE(NULLIF(sm.product_group, ''), '未分组') AS report_group,
                    COALESCE(NULLIF(sm.parent_sku, ''), r.sku) AS parent_sku,
                    COALESCE(NULLIF(sm.product_name_cn, ''), NULLIF(sm.product_name, ''), NULLIF(r.product_name, ''), r.sku) AS product_name_cn,
                    COALESCE(NULLIF(r.product_name, ''), NULLIF(sm.product_name_en, ''), NULLIF(sm.product_name, ''), '') AS product_name_en,
                    COALESCE(r.quantity, 0) AS quantity,
                    ROUND(COALESCE(r.total_refund_amount, 0), 2) AS refund_amount,
                    COALESCE(r.status_time, r.return_order_date) AS refund_time_utc,
                    r.return_reason,
                    r.return_description,
                    r.current_refund_status,
                    r.line_status,
                    r.refund_mode,
                    r.return_type,
                    r.refund_channel,
                    r.return_channel,
                    r.event_tags,
                    r.event_descriptions,
                    r.return_order_date,
                    r.status_time,
                    o.payment_time,
                    o.order_status,
                    o.shipping_method,
                    ROW_NUMBER() OVER (
                        PARTITION BY
                            r.store_code,
                            COALESCE(r.purchase_order_id, ''),
                            COALESCE(r.customer_order_id, ''),
                            COALESCE(r.sku, ''),
                            ROUND(COALESCE(r.quantity, 0), 4),
                            ROUND(COALESCE(r.total_refund_amount, 0), 2),
                            COALESCE(r.return_reason, ''),
                            SUBSTR(COALESCE(r.return_order_date, ''), 1, 10)
                        ORDER BY
                            COALESCE(r.status_time, r.return_order_date) DESC,
                            CASE r.current_refund_status
                                WHEN 'REFUND_COMPLETED' THEN 1
                                WHEN 'REFUND_INITIATED' THEN 2
                                WHEN 'NOT_REFUNDED' THEN 3
                                WHEN 'CANCELLED' THEN 4
                                ELSE 9
                            END,
                            COALESCE(r.updated_at, '') DESC
                    ) AS dedupe_rank
                FROM return_order_reasons r
                LEFT JOIN sku_master sm
                    ON r.sku = sm.sku
                LEFT JOIN orders o
                    ON r.store_code = o.store_code
                   AND r.purchase_order_id = o.purchase_order_id
                WHERE SUBSTR(COALESCE(r.status_time, r.return_order_date), 1, 7) = ?
                  AND COALESCE(r.current_refund_status, '') <> 'CANCELLED'
            )
            SELECT *
            FROM base
            {dedupe_filter}
            ORDER BY
                report_group ASC,
                parent_sku ASC,
                refund_amount DESC,
                refund_time_utc DESC,
                purchase_order_id DESC,
                sku ASC
            """,
            (APRIL_PREFIX,),
        )
        rows = [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()

    for row in rows:
        refund_time_utc = str(row.get("refund_time_utc") or "")
        payment_time = str(row.get("payment_time") or "")
        row["refund_time_beijing"] = to_cn_time_text(refund_time_utc)
        row["payment_time_beijing"] = to_cn_time_text(payment_time)
        row["refund_reason_cn"] = RETURN_REASON_CN.get(str(row.get("return_reason") or ""), str(row.get("return_description") or ""))
        row["refund_status_cn"] = STATUS_CN.get(str(row.get("current_refund_status") or ""), str(row.get("current_refund_status") or ""))
        row["line_status_cn"] = STATUS_CN.get(str(row.get("line_status") or ""), str(row.get("line_status") or ""))
        row["refund_days_since_payment"] = calc_days_between(payment_time, refund_time_utc)
    return rows


def summarize(rows: list[dict], group_key: str, group_label: str) -> list[dict]:
    summary: dict[str, dict] = {}
    for row in rows:
        value = str(row.get(group_key) or "").strip() or "未知"
        bucket = summary.setdefault(
            value,
            {
                group_label: value,
                "退款退货单量": 0,
                "涉及订单数": set(),
                "退款金额合计": 0.0,
                "退款件数合计": 0.0,
            },
        )
        bucket["退款退货单量"] += 1
        bucket["涉及订单数"].add(str(row.get("purchase_order_id") or ""))
        bucket["退款金额合计"] += float(row.get("refund_amount") or 0)
        bucket["退款件数合计"] += float(row.get("quantity") or 0)

    result = []
    total_count = len(rows) or 1
    for bucket in summary.values():
        order_count = len(bucket["涉及订单数"])
        refund_line_count = bucket["退款退货单量"]
        refund_amount = round(bucket["退款金额合计"], 2)
        qty = round(bucket["退款件数合计"], 2)
        result.append(
            {
                group_label: bucket[group_label],
                "退款退货单量": refund_line_count,
                "涉及订单数": order_count,
                "退款金额合计": refund_amount,
                "退款件数合计": qty,
                "平均单笔退款金额": round(refund_amount / refund_line_count, 2) if refund_line_count else 0,
                "占全部退款单量比例": round(refund_line_count / total_count, 4),
            }
        )
    return sorted(result, key=lambda item: (-item["退款退货单量"], -item["退款金额合计"], str(item[group_label])))


def summarize_sku(rows: list[dict]) -> list[dict]:
    summary: dict[str, dict] = {}
    for row in rows:
        sku = str(row.get("SKU") or row.get("sku") or "").strip() or "未知SKU"
        bucket = summary.setdefault(
            sku,
            {
                "汇报分组": row.get("汇报分组") or row.get("report_group") or "未分组",
                "父体SKU": row.get("父体SKU") or row.get("parent_sku") or sku,
                "SKU": sku,
                "中文名称": row.get("中文名称") or row.get("product_name_cn") or "",
                "退款退货单量": 0,
                "涉及订单数": set(),
                "退款金额合计": 0.0,
                "退款件数合计": 0.0,
            },
        )
        bucket["退款退货单量"] += 1
        bucket["涉及订单数"].add(str(row.get("订单号") or row.get("purchase_order_id") or ""))
        bucket["退款金额合计"] += float(row.get("退款金额") or row.get("refund_amount") or 0)
        bucket["退款件数合计"] += float(row.get("数量") or row.get("quantity") or 0)

    result = []
    for bucket in summary.values():
        refund_line_count = bucket["退款退货单量"]
        refund_amount = round(bucket["退款金额合计"], 2)
        result.append(
            {
                "汇报分组": bucket["汇报分组"],
                "父体SKU": bucket["父体SKU"],
                "SKU": bucket["SKU"],
                "中文名称": bucket["中文名称"],
                "退款退货单量": refund_line_count,
                "涉及订单数": len(bucket["涉及订单数"]),
                "退款金额合计": refund_amount,
                "退款件数合计": round(bucket["退款件数合计"], 2),
                "平均单笔退款金额": round(refund_amount / refund_line_count, 2) if refund_line_count else 0,
            }
        )
    return sorted(
        result,
        key=lambda item: (
            str(item["汇报分组"]),
            str(item["父体SKU"]),
            -item["退款金额合计"],
            str(item["SKU"]),
        ),
    )


def summarize_parent_sku(rows: list[dict]) -> list[dict]:
    summary: dict[tuple[str, str], dict] = {}
    for row in rows:
        report_group = str(row.get("汇报分组") or row.get("report_group") or "未分组")
        parent_sku = str(row.get("父体SKU") or row.get("parent_sku") or row.get("SKU") or row.get("sku") or "未知父体SKU")
        key = (report_group, parent_sku)
        bucket = summary.setdefault(
            key,
            {
                "汇报分组": report_group,
                "父体SKU": parent_sku,
                "退款退货单量": 0,
                "涉及订单数": set(),
                "退款金额合计": 0.0,
                "退款件数合计": 0.0,
            },
        )
        bucket["退款退货单量"] += 1
        bucket["涉及订单数"].add(str(row.get("订单号") or ""))
        bucket["退款金额合计"] += float(row.get("退款金额") or 0)
        bucket["退款件数合计"] += float(row.get("数量") or 0)

    result = []
    for bucket in summary.values():
        refund_line_count = bucket["退款退货单量"]
        refund_amount = round(bucket["退款金额合计"], 2)
        result.append(
            {
                "汇报分组": bucket["汇报分组"],
                "父体SKU": bucket["父体SKU"],
                "退款退货单量": refund_line_count,
                "涉及订单数": len(bucket["涉及订单数"]),
                "退款金额合计": refund_amount,
                "退款件数合计": round(bucket["退款件数合计"], 2),
                "平均单笔退款金额": round(refund_amount / refund_line_count, 2) if refund_line_count else 0,
            }
        )
    return sorted(
        result,
        key=lambda item: (
            str(item["汇报分组"]),
            str(item["父体SKU"]),
            -item["退款金额合计"],
        ),
    )


def write_sheet(ws, rows: list[dict], columns: list[str], percent_columns: set[str] | None = None, money_columns: set[str] | None = None) -> None:
    percent_columns = percent_columns or set()
    money_columns = money_columns or set()
    ws.freeze_panes = "A2"
    ws.append(columns)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for row in rows:
        ws.append([row.get(column, "") if row.get(column, "") is not None else "" for column in columns])
    ws.auto_filter.ref = ws.dimensions
    for col_idx, key in enumerate(columns, start=1):
        width = min(max(len(str(key)) + 2, 12), 40)
        for row_idx in range(2, ws.max_row + 1):
            cell = ws.cell(row_idx, col_idx)
            width = min(max(width, len(str(cell.value or "")) + 2), 40)
            if key in money_columns:
                cell.number_format = "#,##0.00"
            elif key in percent_columns:
                cell.number_format = "0.00%"
        ws.column_dimensions[get_column_letter(col_idx)].width = width


def export_workbook() -> Path:
    detail_rows = fetch_detail_rows(deduped_only=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "4月退款明细去重"

    detail_columns = [
        "订单号",
        "客户订单号",
        "店铺",
        "店铺编码",
        "汇报分组",
        "父体SKU",
        "SKU",
        "中文名称",
        "英文名称",
        "数量",
        "退款金额",
        "退款时间(北京时间)",
        "下单时间(北京时间)",
        "下单至退款天数",
        "退款理由",
        "退款理由中文",
        "退款说明",
        "退款状态",
        "退款状态中文",
        "行状态",
        "行状态中文",
        "退款模式",
        "退货类型",
        "退款渠道",
        "退货渠道",
        "订单状态",
        "物流方式",
        "事件标签",
        "事件说明",
        "return_order_id",
        "return_order_line_number",
        "seller_order_id",
        "退款时间(UTC)",
        "退货申请时间(UTC)",
        "状态更新时间(UTC)",
    ]

    detail_sheet_rows = []
    for row in detail_rows:
        detail_sheet_rows.append(
            {
                "订单号": row.get("purchase_order_id", ""),
                "客户订单号": row.get("customer_order_id", ""),
                "店铺": row.get("store_name", ""),
                "店铺编码": row.get("store_code", ""),
                "汇报分组": row.get("report_group", ""),
                "父体SKU": row.get("parent_sku", ""),
                "SKU": row.get("sku", ""),
                "中文名称": row.get("product_name_cn", ""),
                "英文名称": row.get("product_name_en", ""),
                "数量": row.get("quantity", 0),
                "退款金额": row.get("refund_amount", 0),
                "退款时间(北京时间)": row.get("refund_time_beijing", ""),
                "下单时间(北京时间)": row.get("payment_time_beijing", ""),
                "下单至退款天数": row.get("refund_days_since_payment", ""),
                "退款理由": row.get("return_reason", ""),
                "退款理由中文": row.get("refund_reason_cn", ""),
                "退款说明": row.get("return_description", ""),
                "退款状态": row.get("current_refund_status", ""),
                "退款状态中文": row.get("refund_status_cn", ""),
                "行状态": row.get("line_status", ""),
                "行状态中文": row.get("line_status_cn", ""),
                "退款模式": row.get("refund_mode", ""),
                "退货类型": row.get("return_type", ""),
                "退款渠道": row.get("refund_channel", ""),
                "退货渠道": row.get("return_channel", ""),
                "订单状态": row.get("order_status", ""),
                "物流方式": row.get("shipping_method", ""),
                "事件标签": row.get("event_tags", ""),
                "事件说明": row.get("event_descriptions", ""),
                "return_order_id": row.get("return_order_id", ""),
                "return_order_line_number": row.get("return_order_line_number", ""),
                "seller_order_id": row.get("seller_order_id", ""),
                "退款时间(UTC)": row.get("refund_time_utc", ""),
                "退货申请时间(UTC)": row.get("return_order_date", ""),
                "状态更新时间(UTC)": row.get("status_time", ""),
            }
        )

    write_sheet(
        ws,
        detail_sheet_rows,
        detail_columns,
        money_columns={"退款金额"},
    )

    file_name = f"2026-04_refund_return_orders_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    output_path = Path(EXPORT_DIR) / file_name
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)
    return output_path


if __name__ == "__main__":
    path = export_workbook()
    print(path)
