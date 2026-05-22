from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill


ROOT_BASE = Path(r"D:\Lucas")
INPUT_REPORT = "monthly_report_20260430_146sku_v15.xlsx"
OUTPUT_REPORT = "monthly_report_20260430_146sku_v16.xlsx"


NOTES = {
    "store_summary": {
        "store_code": "店铺编码",
        "store_name": "店铺名称",
        "销售收入(GMV)": "后台GMV口径; 已扣退款/取消对应销售额",
        "产品成本": "4月订单产品成本汇总",
        "头程": "真实头程优先; 缺失回退预计头程",
        "WFS尾程": "WFS配送费+WFS退货处理费+YM自发货尾程",
        "平台佣金": "后台真实Commission on Product",
        "广告费": "广告发生月; 本地广告+SEM",
        "退款": "展示列; 4月发生退款金额; 不参与利润",
        "不可售货损": "有退款订单按订单总成本减平台佣金计入",
        "仓储费": "4月发生仓储费",
        "税费": "4月真实税费; 当前无额外税费则为0",
        "测评成本": "4月测评成本; YM为1500 RMB折USD",
        "真实利润": "GMV-产品成本-头程-尾程-佣金-广告-不可售货损-仓储-税费-测评",
        "提成利润": "当前口径下等于真实利润",
    },
    "sku_detail": {
        "store_code": "店铺编码",
        "store_name": "店铺名称",
        "SKU": "SKU",
        "SKU中文品名": "SKU中文名称",
        "4月销量": "4月订单销量汇总",
        "GMV收入": "后台GMV按SKU分摊后收入",
        "单件产品成本": "SKU平均单件产品成本",
        "单件头程": "SKU平均单件头程",
        "单件真实WFS尾程": "SKU平均单件尾程; 含WFS/自发货实际尾程",
        "单件真实平台佣金": "SKU平均单件真实佣金",
        "SKU广告费": "SKU归因广告费",
        "SKU退款影响": "展示列; SKU对应退款金额",
        "SKU不可售货损": "有退款订单对应的SKU不可售货损",
        "SKU真实利润": "GMV-产品成本-头程-尾程-佣金-广告-不可售货损",
        "SKU毛利率": "SKU真实利润/GMV收入",
    },
    "ym_sku_detail": {},
    "peluomoz_sku_detail": {},
    "order_profit_detail": {
        "store_code": "店铺编码",
        "store_name": "店铺名称",
        "订单号": "客户订单号",
        "PO号": "PO号",
        "PO行号": "PO行号",
        "订单日期": "订单日期",
        "Fulfillment类型": "WFSFulfilled或SellerFulfilled",
        "SKU": "SKU",
        "SKU中文品名": "SKU中文名称",
        "数量": "订单行数量",
        "GMV收入": "后台GMV按订单行分摊后收入",
        "单件产品成本": "订单行单件产品成本",
        "产品成本合计": "数量×单件产品成本",
        "单件头程": "订单行单件头程",
        "头程合计": "数量×单件头程",
        "单件尾程成本": "订单行单件尾程; YM自发货已补真实运费",
        "尾程成本合计": "数量×单件尾程成本",
        "单件平台佣金": "订单行单件平台佣金",
        "平台佣金合计": "数量×单件平台佣金",
        "订单广告费": "订单行分摊广告费",
        "SEM分摊": "订单行分摊SEM",
        "订单退款影响": "展示列; 4月发生退款金额",
        "不可售货损": "有退款订单按订单总成本减平台佣金计入",
        "订单仓储分摊": "订单行分摊仓储费",
        "订单税费分摊": "订单行分摊税费",
        "订单测评分摊": "订单行分摊测评成本",
        "订单真实利润": "GMV-产品成本-头程-尾程-佣金-广告-SEM-不可售货损-仓储-税费-测评",
        "订单毛利率": "订单真实利润/GMV收入",
        "Carrier": "承运商",
        "Tracking Number": "追踪号",
        "Shipping Method": "配送方式",
        "selfship_tail_match_type": "YM自发货尾程匹配方式; order_exact/sku_avg/white_family_avg",
    },
}


def find_april_root() -> Path:
    return next(
        p for p in ROOT_BASE.iterdir() if "walmart" in p.name.lower() and ord(p.name[0]) == 0x56DB
    )


def main() -> None:
    root = find_april_root()
    input_path = root / INPUT_REPORT
    output_path = root / OUTPUT_REPORT

    wb = load_workbook(input_path)
    note_fill = PatternFill("solid", fgColor="FFF2CC")
    note_font = Font(size=10, color="666666", italic=True)
    note_alignment = Alignment(wrap_text=True, vertical="center")

    # Reuse generic sku notes for split sheets.
    NOTES["ym_sku_detail"] = NOTES["sku_detail"]
    NOTES["peluomoz_sku_detail"] = NOTES["sku_detail"]

    for ws in wb.worksheets:
        ws.insert_rows(2)
        notes = NOTES.get(ws.title, {})
        for col_idx in range(1, ws.max_column + 1):
            header = ws.cell(row=1, column=col_idx).value
            note = notes.get(header, "")
            cell = ws.cell(row=2, column=col_idx, value=note)
            cell.fill = note_fill
            cell.font = note_font
            cell.alignment = note_alignment
        ws.row_dimensions[2].height = 36
        ws.freeze_panes = "A3"

    wb.save(output_path)
    print(output_path)


if __name__ == "__main__":
    main()
