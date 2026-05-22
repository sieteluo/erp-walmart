from PySide6.QtWidgets import QApplication, QMessageBox

from app.ui.display_name_map import field_label


class OrderDetailPanelController:
    def __init__(self, window):
        self.window = window

    def reset_selection(self):
        self.window.current_selected_store_code = ""
        self.window.current_selected_platform_order_id = ""
        self.window.current_selected_sku = ""
        self.window.current_selected_product_id = ""
        self.window.current_selected_line_no = ""
        self.window.selected_sku_value.clear()
        self.window.selected_product_id_value.clear()
        self.window.selected_line_no_value.clear()
        self.window.edit_tracking_input.clear()
        self.window.edit_shipping_method_input.clear()
        self.window.edit_seller_tail_shipping_input.clear()
        self.window.edit_exception_combo.setCurrentIndex(0)
        self.window.edit_exception_remark_input.clear()
        self.window.detail_text.clear()
        self._set_selection_controls_enabled(False)

    def set_selection(self, store_code: str, platform_order_id: str, sku: str, product_id: str, line_no: str):
        self.window.current_selected_store_code = store_code
        self.window.current_selected_platform_order_id = platform_order_id
        self.window.current_selected_sku = sku
        self.window.current_selected_product_id = product_id
        self.window.current_selected_line_no = line_no
        self.window.selected_sku_value.setText(sku)
        self.window.selected_product_id_value.setText(product_id)
        self.window.selected_line_no_value.setText(platform_order_id)
        self._set_selection_controls_enabled(True)

    def fill_edit_fields(self, order: dict):
        self.window.edit_tracking_input.setText(str(order.get("tracking_number", "") or ""))
        self.window.edit_shipping_method_input.setText(str(order.get("shipping_method", "") or ""))
        self.window.edit_seller_tail_shipping_input.setText(str(order.get("seller_tail_shipping_usd", "") or "0"))
        is_exception = int(order.get("is_exception", 0) or 0)
        self.window.edit_exception_combo.setCurrentIndex(1 if is_exception == 1 else 0)
        self.window.edit_exception_remark_input.setPlainText(str(order.get("exception_remark", "") or ""))

    def show_text(self, text: str):
        self.window.detail_text.setPlainText(text)

    def show_detail(self, order: dict, items: list[dict]):
        self.window.detail_text.setPlainText(self.build_detail_text(order, items))

    def copy_selected_sku(self):
        self._copy_text(self.window.current_selected_sku, "SKU")

    def copy_selected_product_id(self):
        self._copy_text(self.window.current_selected_product_id, field_label("product_id"))

    def copy_selected_line_no(self):
        self._copy_text(self.window.current_selected_platform_order_id, field_label("platform_order_id"))

    def _copy_text(self, value: str, label: str):
        text = str(value or "").strip()
        if not text:
            QMessageBox.information(self.window, "提示", f"当前没有可复制的{label}。")
            return
        QApplication.clipboard().setText(text)
        self.window.status_label.setText(f"{label}已复制：{text}")

    def _set_selection_controls_enabled(self, enabled: bool):
        for widget in (
            self.window.btn_copy_sku,
            self.window.btn_copy_product_id,
            self.window.btn_copy_line_no,
            self.window.btn_save_correction,
        ):
            widget.setEnabled(enabled)

    @staticmethod
    def build_detail_text(order: dict, items: list[dict]) -> str:
        lines = [
            "【订单头信息】",
            f"{field_label('store_name')}：{order.get('store_name', '')}",
            f"{field_label('order_type')}：{order.get('order_type', '')}",
            f"{field_label('payment_time')}：{order.get('payment_time', '')}",
            f"{field_label('ship_deadline')}：{order.get('ship_deadline', '')}",
            f"{field_label('ship_time')}：{order.get('ship_time', '')}",
            f"{field_label('platform_order_id')}：{order.get('platform_order_id', '')}",
            f"{field_label('purchase_order_id')}：{order.get('purchase_order_id', '')}",
            f"{field_label('recipient_info')}：{order.get('recipient_info') or order.get('customer_name', '')}",
            f"{field_label('shipping_method')}：{order.get('shipping_method', '')}",
            f"{field_label('tracking_number')}：{order.get('tracking_number', '')}",
            f"自发货尾程覆盖（USD）：{float(order.get('seller_tail_shipping_usd', 0) or 0):.2f}",
            f"{field_label('order_status')}：{order.get('order_status', '')}",
            f"异常标记：{order.get('is_exception', 0)}",
            f"异常备注：{order.get('exception_remark', '')}",
            f"{field_label('order_total_amount')}：{float(order.get('order_total_amount', 0) or 0):.2f}",
            "",
            "【订单商品明细】",
        ]

        if not items:
            lines.append("未找到订单商品明细。")
            return "\n".join(lines)

        for index, item in enumerate(items, start=1):
            lines.append(
                f"{index}. SKU：{item.get('sku', '')} | "
                f"{field_label('product_id')}：{item.get('product_id', '')} | "
                f"{field_label('product_name')}：{item.get('sku_product_name') or item.get('product_name', '')} | "
                f"{field_label('unit_price')}：{float(item.get('unit_price', 0) or 0):.2f} | "
                f"{field_label('quantity')}：{float(item.get('quantity', 0) or 0):.2f} | "
                f"{field_label('item_amount')}：{float(item.get('item_amount', 0) or 0):.2f} | "
                f"{field_label('product_cost_usd')}：{float(item.get('product_cost_usd', 0) or 0):.2f} | "
                f"{field_label('total_cost_usd')}：{float(item.get('total_cost_usd', 0) or 0):.2f} | "
                f"{field_label('line_product_cost_usd')}：{float(item.get('line_product_cost_usd', 0) or 0):.2f} | "
                f"行总成本（USD）：{float(item.get('line_total_cost_usd', 0) or 0):.2f} | "
                f"分摊广告成本（USD）：{float(item.get('ad_cost', 0) or 0):.2f} | "
                f"{field_label('estimated_profit')}：{float(item.get('dynamic_profit_usd', 0) or 0):.2f} | "
                f"{field_label('estimated_margin')}：{float(item.get('dynamic_margin', 0) or 0):.2f} | "
                f"{field_label('net_profit_rmb')}：{float(item.get('net_profit_rmb', 0) or 0):.2f} | "
                f"{field_label('tracking_number')}：{item.get('tracking_number', '')}"
            )
        return "\n".join(lines)
