from PySide6.QtWidgets import QFileDialog, QMessageBox

from app.ui.ad_window import AdWindow
from app.ui.inventory_window import InventoryWindow
from app.ui.order_sync_window import OrderSyncWindow
from app.ui.sku_window import SkuWindow
from app.ui.app_icon import apply_window_icon
from app.windows.replenishment_plan_window import ReplenishmentPlanWindow


class OrderActionsController:
    def __init__(self, window):
        self.window = window

    def on_sync_stores(self):
        self.window._set_order_actions_enabled(False)
        self.window.status_label.setText("正在同步店铺配置...")

        def task():
            return self.window.store_service.sync_stores_to_db()

        def on_success(synced_count):
            self.window.load_store_options()
            message = f"店铺配置同步完成，店铺数：{synced_count}"
            QMessageBox.information(self.window, "成功", message)
            self.window.status_label.setText(message)

        def on_error(message: str):
            QMessageBox.critical(self.window, "错误", message)
            self.window.status_label.setText(f"店铺配置同步失败：{message}")

        self.window.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_finished=lambda: self.window._set_order_actions_enabled(True),
        )

    def on_import_orders(self):
        store_code, store_name = self.window.get_current_store()
        if not store_code:
            QMessageBox.warning(self.window, "提示", "导入订单前请先选择具体店铺。")
            return

        file_path, _ = QFileDialog.getOpenFileName(
            self.window,
            "选择订单文件",
            "",
            "Excel Files (*.xlsx *.xls);;CSV Files (*.csv)",
        )
        if not file_path:
            return

        try:
            preview = self.window.import_service.preview_import(file_path, store_code)
        except Exception as exc:
            QMessageBox.critical(self.window, "导入失败", str(exc))
            self.window.status_label.setText(f"导入失败：{exc}")
            return

        preview_lines = [
            f"导入店铺：{store_name} ({store_code})",
            "",
            "文件导入预检查：",
            f"明细行数：{preview['total_rows']}",
            f"平台订单数：{preview['total_platform_orders']}",
            f"文件内重复平台订单数：{preview['duplicated_in_file_count']}",
            f"本店铺已存在平台订单数：{preview['existed_in_db_count']}（将以本次文件覆盖）",
            f"本店铺已存在重复明细行：{preview['existed_item_count']}（将以本次文件覆盖）",
            f"预计新增明细行：{preview['estimated_new_item_count']}",
            f"预计更新明细行：{preview['estimated_update_item_count']}",
            "",
            "是否继续导入？",
        ]

        reply = QMessageBox.question(
            self.window,
            "确认导入",
            "\n".join(preview_lines),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            self.window.status_label.setText("已取消导入。")
            return

        self.window._set_order_actions_enabled(False)
        self.window.status_label.setText("正在导入订单文件...")

        def task():
            return self.window.import_service.import_orders(file_path, store_code, store_name)

        def on_success(result):
            QMessageBox.information(self.window, "导入成功", result["message"])
            self.window.status_label.setText(result["message"])
            self.window.load_orders()

        def on_error(message: str):
            QMessageBox.critical(self.window, "导入失败", message)
            self.window.status_label.setText(f"导入失败：{message}")

        self.window.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_finished=lambda: self.window._set_order_actions_enabled(True),
        )

    def on_import_tracking_numbers(self):
        store_code, store_name = self.window.get_current_store()
        if not store_code:
            QMessageBox.warning(self.window, "提示", "导入跟踪号前请先选择具体店铺。")
            return

        file_path, _ = QFileDialog.getOpenFileName(
            self.window,
            "选择跟踪号文件",
            "",
            "Excel Files (*.xlsx *.xls);;CSV Files (*.csv)",
        )
        if not file_path:
            return

        self.window._set_order_actions_enabled(False)
        self.window.status_label.setText("正在导入跟踪号...")

        def task():
            return self.window.import_service.import_tracking_numbers(file_path, store_code, store_name)

        def on_success(result):
            QMessageBox.information(self.window, "导入成功", result["message"])
            self.window.status_label.setText(result["message"])
            self.window.load_orders()

        def on_error(message: str):
            QMessageBox.critical(self.window, "导入失败", message)
            self.window.status_label.setText(f"跟踪号导入失败：{message}")

        self.window.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_finished=lambda: self.window._set_order_actions_enabled(True),
        )

    def on_refresh_recent_wfs_tracking(self):
        store_code, store_name = self.window.get_current_store()
        if not store_code:
            QMessageBox.warning(self.window, "提示", "请先选择具体店铺。")
            return

        self.window._set_order_actions_enabled(False)
        self.window.status_label.setText("正在补刷近期订单物流/详情...")

        def task():
            return self.window.order_sync_service.sync_recent_orders(
                store_code,
                store_name,
                days=3,
                detail_refresh_days=7,
            )

        def on_success(result):
            message = (
                f"近期物流补刷完成：更新 {result['updated_order_count']}，"
                f"失败 {result['failed_order_count']}，补拉详情 {result.get('api_detail_refresh_count', 0)}"
            )
            QMessageBox.information(self.window, "完成", message)
            self.window.status_label.setText(message)
            self.window.load_orders()

        def on_error(message: str):
            QMessageBox.critical(self.window, "失败", message)
            self.window.status_label.setText(f"近期物流补刷失败：{message}")

        self.window.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_finished=lambda: self.window._set_order_actions_enabled(True),
        )

    def on_export_standard_orders(self):
        store_code, _ = self.window.get_current_store()
        keyword = self.window.search_input.text().strip()
        start_date, end_date = self.window.get_date_range()

        self.window._set_order_actions_enabled(False)
        self.window.status_label.setText("正在导出标准订单表...")

        def task():
            return self.window.export_service.export_standard_orders(
                store_code=store_code,
                keyword=keyword,
                start_date=start_date,
                end_date=end_date,
                header_language="zh",
            )

        def on_success(output_path):
            QMessageBox.information(self.window, "导出成功", f"标准订单表已导出：\n{output_path}")
            self.window.status_label.setText(f"标准订单表已导出：{output_path}")

        def on_error(message: str):
            QMessageBox.critical(self.window, "导出失败", message)
            self.window.status_label.setText(f"导出失败：{message}")

        self.window.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_finished=lambda: self.window._set_order_actions_enabled(True),
        )

    def on_open_inventory_window(self):
        self._show_singleton_window("inventory_window", InventoryWindow)

    def on_open_order_sync_window(self):
        self._show_singleton_window("order_sync_window", OrderSyncWindow)

    def on_open_ad_window(self):
        self._show_singleton_window("ad_window", AdWindow)

    def on_open_sku_window(self):
        self._show_singleton_window("sku_window", SkuWindow)

    def on_open_replenishment_plan_window(self):
        self._show_singleton_window("replenishment_plan_window", ReplenishmentPlanWindow)

    def _show_singleton_window(self, attr_name: str, window_cls):
        window = getattr(self.window, attr_name, None)
        if window is None:
            window = window_cls()
            apply_window_icon(window)
            setattr(self.window, attr_name, window)
        if window.isMinimized():
            window.showNormal()
        else:
            window.show()
        if hasattr(window, "ensure_visible_in_work_area"):
            window.ensure_visible_in_work_area()
        window.raise_()
        window.activateWindow()
