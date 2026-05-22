from __future__ import annotations

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QDateEdit, QDialog, QDialogButtonBox, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QTableWidgetItem, QVBoxLayout

from app.ui.order_row_style_helper import apply_order_highlight, is_order_overdue_without_tracking, safe_float


class OrderPageController:
    def __init__(self, window):
        self.window = window

    @property
    def state(self):
        return self.window.order_table_controller

    def load_orders(self):
        if getattr(self.window, "_orders_loading", False):
            return
        store_code, _ = self.window.get_current_store()
        report_group = self.window.report_group_filter_combo.currentData()
        report_group = str(report_group or "").strip()
        keyword = self.window.search_input.text().strip()
        start_date, end_date = self.window.get_date_range()

        self.window._orders_loading = True
        self.window._set_order_actions_enabled(False)
        self.window.status_label.setText("正在加载订单列表...")

        def task():
            return self.window.order_service.get_order_list(
                store_code=store_code,
                report_group=report_group,
                keyword=keyword,
                start_date=start_date,
                end_date=end_date,
                limit=None,
            )

        def on_success(rows):
            self.window.order_rows = list(rows or [])
            self.state.current_page = 1
            self.refresh_order_table()

        def on_error(message: str):
            self.window.status_label.setText(f"订单加载失败：{message}")
            QMessageBox.warning(self.window, "订单加载失败", message)

        def on_finished():
            self.window._orders_loading = False
            self.window._set_order_actions_enabled(True)

        self.window.task_runner.run(task, on_success=on_success, on_error=on_error, on_finished=on_finished)

    def refresh_order_table(self):
        rows = self.get_filtered_sorted_order_rows()
        overdue_count = sum(1 for row in rows if is_order_overdue_without_tracking(row))
        page_rows, total_pages = self.state.page_slice(rows)

        self.window.order_table.setRowCount(len(page_rows))

        for row_idx, row in enumerate(page_rows):
            for col_idx, key in enumerate(self.window.order_column_keys):
                value = str(row.get(key, "") or "")
                item = QTableWidgetItem(value)
                if key == "recipient_info":
                    item.setToolTip(value)
                self.window.order_table.setItem(row_idx, col_idx, item)
            apply_order_highlight(self.window.order_table, row_idx, row)

        self._update_order_header_labels()
        filter_count = len([value for value in self.state.column_filters.values() if str(value).strip()])
        self.window.overdue_warning_label.setText(f"超2天未上传跟踪号：{overdue_count}单")
        self.window.order_page_label.setText(f"第 {self.state.current_page} / {total_pages} 页")
        self.window.btn_prev_page.setEnabled(self.state.current_page > 1)
        self.window.btn_next_page.setEnabled(self.state.current_page < total_pages)
        self.window.status_label.setText(
            f"已加载明细行数：{len(page_rows)} / {len(rows)}，每页 {self.state.page_size}，列筛选 {filter_count}"
        )

    def get_filtered_sorted_order_rows(self) -> list[dict]:
        return self.state.apply(
            list(self.window.order_rows),
            match_filter=self._match_order_filter,
            sort_value=self._get_order_sort_value,
        )

    def _get_order_cell_value(self, row: dict, col_idx: int):
        key = self.window.order_column_keys[col_idx]
        return row.get(key, "")

    def _get_order_sort_value(self, row: dict, col_idx: int):
        value = self._get_order_cell_value(row, col_idx)
        if col_idx in self.window.order_numeric_columns:
            return safe_float(value)
        return str(value or "").strip().lower()

    def _match_order_filter(self, row: dict, col_idx: int, filter_value) -> bool:
        cell_value = self._get_order_cell_value(row, col_idx)

        if isinstance(filter_value, dict):
            filter_type = filter_value.get("type")
            if filter_type == "values":
                selected_values = filter_value.get("values", [])
                return str(cell_value or "") in selected_values
            if filter_type == "number_range":
                value = self.window._safe_float(cell_value)
                min_value = filter_value.get("min")
                max_value = filter_value.get("max")
                if min_value not in ("", None) and value < float(min_value):
                    return False
                if max_value not in ("", None) and value > float(max_value):
                    return False
                return True
            if filter_type == "date_range":
                value = str(cell_value or "").strip()[:10]
                start_value = str(filter_value.get("start", "") or "").strip()
                end_value = str(filter_value.get("end", "") or "").strip()
                if start_value and value < start_value:
                    return False
                if end_value and value > end_value:
                    return False
                return True

        filter_text = str(filter_value or "").strip().lower()
        return filter_text in str(cell_value).strip().lower()

    def _update_order_header_labels(self):
        labels = []
        for idx, base_label in enumerate(self.window.order_header_labels):
            label = base_label
            if self.state.column_filters.get(idx):
                label += " [筛]"
            if idx == self.state.sort_column:
                label += " ↑" if self.state.sort_order == Qt.AscendingOrder else " ↓"
            labels.append(label)
        self.window.order_table.setHorizontalHeaderLabels(labels)

    def on_header_clicked(self, logical_index: int):
        self.state.set_sort(logical_index)
        self.refresh_order_table()

    def on_header_menu(self, pos):
        header = self.window.order_table.horizontalHeader()
        logical_index = header.logicalIndexAt(pos)
        if logical_index < 0:
            return

        menu = QMenu(self.window)
        action_sort_asc = menu.addAction("升序")
        action_sort_desc = menu.addAction("降序")
        menu.addSeparator()
        action_filter_values = menu.addAction("值列表筛选...")
        action_filter_range = None
        if logical_index in self.window.order_numeric_columns:
            action_filter_range = menu.addAction("数字区间筛选...")
        elif logical_index in self.window.order_date_columns:
            action_filter_range = menu.addAction("日期区间筛选...")
        action_filter = menu.addAction("筛选当前列...")
        action_clear_filter = menu.addAction("清除当前列筛选")
        action_clear_all = menu.addAction("清除全部筛选")

        chosen = menu.exec(header.mapToGlobal(pos))
        if chosen == action_sort_asc:
            self.state.sort_column = logical_index
            self.state.sort_order = Qt.AscendingOrder
            self.refresh_order_table()
        elif chosen == action_sort_desc:
            self.state.sort_column = logical_index
            self.state.sort_order = Qt.DescendingOrder
            self.refresh_order_table()
        elif chosen == action_filter_values:
            self.open_value_filter_dialog(logical_index)
        elif action_filter_range is not None and chosen == action_filter_range:
            if logical_index in self.window.order_numeric_columns:
                self.open_number_range_dialog(logical_index)
            elif logical_index in self.window.order_date_columns:
                self.open_date_range_dialog(logical_index)
        elif chosen == action_filter:
            current_value = str(self.state.column_filters.get(logical_index, "") or "")
            text, ok = QInputDialog.getText(
                self.window,
                "列筛选",
                f"请输入“{self.window.order_header_labels[logical_index]}”的筛选内容：",
                text=current_value,
            )
            if ok:
                self.state.column_filters[logical_index] = text.strip()
                self.state.current_page = 1
                self.refresh_order_table()
        elif chosen == action_clear_filter:
            self.state.clear_filter(logical_index)
            self.refresh_order_table()
        elif chosen == action_clear_all:
            self.state.clear_all_filters()
            self.refresh_order_table()

    def open_value_filter_dialog(self, logical_index: int):
        values = []
        seen = set()
        for row in self.window.order_rows:
            value = str(self._get_order_cell_value(row, logical_index) or "")
            if value in seen:
                continue
            seen.add(value)
            values.append(value)
        values.sort(key=lambda item: item.lower())

        current_filter = self.state.column_filters.get(logical_index, {})
        selected_values = set(current_filter.get("values", values) if isinstance(current_filter, dict) else values)

        dialog = QDialog(self.window)
        dialog.setWindowTitle(f"{self.window.order_header_labels[logical_index]} 值筛选")
        dialog.resize(360, 480)
        layout = QVBoxLayout(dialog)
        list_widget = QListWidget()
        for value in values:
            item = QListWidgetItem(value if value else "(空)")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if value in selected_values else Qt.Unchecked)
            item.setData(Qt.UserRole, value)
            list_widget.addItem(item)
        layout.addWidget(list_widget)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)

        if dialog.exec() != QDialog.Accepted:
            return

        checked_values = []
        for i in range(list_widget.count()):
            item = list_widget.item(i)
            if item.checkState() == Qt.Checked:
                checked_values.append(item.data(Qt.UserRole))

        if len(checked_values) == len(values):
            self.state.column_filters.pop(logical_index, None)
        else:
            self.state.column_filters[logical_index] = {"type": "values", "values": checked_values}
        self.state.current_page = 1
        self.refresh_order_table()

    def open_number_range_dialog(self, logical_index: int):
        current_filter = self.state.column_filters.get(logical_index, {})
        dialog = QDialog(self.window)
        dialog.setWindowTitle(f"{self.window.order_header_labels[logical_index]} 数字区间筛选")
        layout = QVBoxLayout(dialog)
        min_input = QLineEdit(str(current_filter.get("min", "")) if isinstance(current_filter, dict) else "")
        max_input = QLineEdit(str(current_filter.get("max", "")) if isinstance(current_filter, dict) else "")
        min_input.setPlaceholderText("最小值")
        max_input.setPlaceholderText("最大值")
        layout.addWidget(QLabel("最小值"))
        layout.addWidget(min_input)
        layout.addWidget(QLabel("最大值"))
        layout.addWidget(max_input)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)

        if dialog.exec() != QDialog.Accepted:
            return

        min_value = min_input.text().strip()
        max_value = max_input.text().strip()
        if not min_value and not max_value:
            self.state.column_filters.pop(logical_index, None)
        else:
            self.state.column_filters[logical_index] = {"type": "number_range", "min": min_value, "max": max_value}
        self.state.current_page = 1
        self.refresh_order_table()

    def open_date_range_dialog(self, logical_index: int):
        current_filter = self.state.column_filters.get(logical_index, {})
        dialog = QDialog(self.window)
        dialog.setWindowTitle(f"{self.window.order_header_labels[logical_index]} 日期区间筛选")
        layout = QVBoxLayout(dialog)
        start_input = QDateEdit()
        end_input = QDateEdit()
        for widget in (start_input, end_input):
            widget.setCalendarPopup(True)
            widget.setDisplayFormat("yyyy-MM-dd")
            widget.setDate(QDate.currentDate())
            widget.setSpecialValueText("未设置")
            widget.setMinimumDate(QDate(2000, 1, 1))
            widget.setDate(widget.minimumDate())

        if isinstance(current_filter, dict):
            start_value = str(current_filter.get("start", "") or "").strip()
            end_value = str(current_filter.get("end", "") or "").strip()
            if start_value:
                parsed = QDate.fromString(start_value, "yyyy-MM-dd")
                if parsed.isValid():
                    start_input.setDate(parsed)
            if end_value:
                parsed = QDate.fromString(end_value, "yyyy-MM-dd")
                if parsed.isValid():
                    end_input.setDate(parsed)

        layout.addWidget(QLabel("开始日期"))
        layout.addWidget(start_input)
        layout.addWidget(QLabel("结束日期"))
        layout.addWidget(end_input)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)

        if dialog.exec() != QDialog.Accepted:
            return

        start_value = ""
        end_value = ""
        if start_input.date() != start_input.minimumDate():
            start_value = start_input.date().toString("yyyy-MM-dd")
        if end_input.date() != end_input.minimumDate():
            end_value = end_input.date().toString("yyyy-MM-dd")

        if not start_value and not end_value:
            self.state.column_filters.pop(logical_index, None)
        else:
            self.state.column_filters[logical_index] = {"type": "date_range", "start": start_value, "end": end_value}
        self.state.current_page = 1
        self.refresh_order_table()

    def previous_page(self):
        if self.state.previous_page():
            self.refresh_order_table()

    def next_page(self):
        rows = self.get_filtered_sorted_order_rows()
        if self.state.next_page(len(rows)):
            self.refresh_order_table()
