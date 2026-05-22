from PySide6.QtWidgets import QMessageBox


class OrderDetailController:
    def __init__(self, window, panel_controller):
        self.window = window
        self.panel_controller = panel_controller

    def on_order_selected(self):
        selected = self.window.order_table.selectedItems()
        if not selected:
            self.panel_controller.reset_selection()
            self.window.update_selection_summary_status("")
            return

        row_index = self.window.order_table.currentRow()
        if row_index < 0:
            row_index = selected[0].row()
        store_name_item = self.window.order_table.item(row_index, 0)
        platform_order_id_item = self.window.order_table.item(row_index, 5)
        sku_item = self.window.order_table.item(row_index, 7)
        product_id_item = self.window.order_table.item(row_index, 9)

        if not store_name_item or not platform_order_id_item:
            self.panel_controller.reset_selection()
            return

        store_name = store_name_item.text().strip()
        platform_order_id = platform_order_id_item.text().strip()
        store_code = self._resolve_store_code(store_name)
        if not store_code:
            self.panel_controller.show_text("Store code could not be resolved for the selected row.")
            self.window.update_selection_summary_status("Store code could not be resolved for the selected row.")
            return

        self.panel_controller.set_selection(
            store_code=store_code,
            platform_order_id=platform_order_id,
            sku=sku_item.text().strip() if sku_item else "",
            product_id=product_id_item.text().strip() if product_id_item else "",
            line_no=platform_order_id,
        )

        detail = self.window.order_service.get_order_detail(store_code, platform_order_id)
        if not detail:
            self.panel_controller.show_text("Order detail was not found.")
            self.window.update_selection_summary_status("Order detail was not found.")
            return

        order = detail["order"]
        items = detail["items"]
        self.panel_controller.fill_edit_fields(order)
        self.panel_controller.show_detail(order, items)
        self.window.update_selection_summary_status(
            f"Selected order: {platform_order_id}"
        )

    def on_save_order_correction(self):
        if not self.window.current_selected_store_code or not self.window.current_selected_platform_order_id:
            QMessageBox.warning(self.window, "提示", "请先在左侧表格选择订单。")
            return

        store_code = self.window.current_selected_store_code
        platform_order_id = self.window.current_selected_platform_order_id
        tracking_number = self.window.edit_tracking_input.text()
        shipping_method = self.window.edit_shipping_method_input.text()
        seller_tail_shipping_usd = self.window.edit_seller_tail_shipping_input.text()
        is_exception = self.window.edit_exception_combo.currentData()
        exception_remark = self.window.edit_exception_remark_input.toPlainText()

        self.window._set_order_actions_enabled(False)
        self.window.status_label.setText("正在保存订单修正...")

        def task():
            return self.window.order_edit_service.update_order_correction(
                store_code=store_code,
                platform_order_id=platform_order_id,
                tracking_number=tracking_number,
                shipping_method=shipping_method,
                seller_tail_shipping_usd=seller_tail_shipping_usd,
                is_exception=is_exception,
                exception_remark=exception_remark,
            )

        def on_success(result):
            QMessageBox.information(self.window, "已保存", result["message"])
            self.window.status_label.setText(result["message"])
            self.window.load_orders()

        def on_error(message: str):
            QMessageBox.critical(self.window, "保存失败", message)
            self.window.status_label.setText(f"订单修正保存失败：{message}")

        self.window.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_finished=lambda: self.window._set_order_actions_enabled(True),
        )

    def _resolve_store_code(self, store_name: str) -> str:
        for store in self.window.store_service.get_store_list():
            if store["store_name"] == store_name:
                return store["store_code"]
        return ""
