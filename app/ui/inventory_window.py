import os
from datetime import datetime, timedelta

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDateEdit,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.services.export_service import ExportService
from app.services.inventory_service import InventoryService
from app.services.store_service import StoreService
from app.ui.display_name_map import field_label, text_label
from app.ui.managed_page_helper import (
    active_filter_count,
    open_date_range_dialog,
    open_number_range_dialog,
    open_value_filter_dialog,
    set_busy,
    update_pager,
)
from app.ui.selection_summary import set_status_with_selection_summary
from app.ui.table_controller import TableController
from app.ui.task_runner import TaskRunner
from config.settings import EXPORT_DIR


class InventoryLogDialog(QDialog):
    def __init__(
        self,
        inventory_service: InventoryService,
        task_runner: TaskRunner,
        store_code: str,
        store_name: str,
        default_sku: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self.inventory_service = inventory_service
        self.task_runner = task_runner
        self.store_code = str(store_code or "").strip()
        self.store_name = str(store_name or "").strip()
        self.setWindowTitle("WFS Inventory Log")
        self.resize(1180, 720)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Store: {self.store_name} ({self.store_code})"))

        filter_row = QHBoxLayout()
        self.sku_input = QLineEdit()
        self.sku_input.setPlaceholderText("SKU")
        self.sku_input.setText(default_sku)
        self.shipment_input = QLineEdit()
        self.shipment_input.setPlaceholderText("WFA / Shipment ID (optional)")
        self.start_date_input = QDateEdit()
        self.end_date_input = QDateEdit()
        for date_input in (self.start_date_input, self.end_date_input):
            date_input.setCalendarPopup(True)
            date_input.setDisplayFormat("yyyy-MM-dd")
            date_input.setSpecialValueText("Not Set")
            date_input.setMinimumDate(QDate(2000, 1, 1))
            date_input.setDate(date_input.minimumDate())
        today = QDate.currentDate()
        self.end_date_input.setDate(today)
        self.start_date_input.setDate(today.addDays(-90))
        self.btn_query = QPushButton("Query Log")
        self.btn_copy_summary = QPushButton("Copy Summary")

        filter_row.addWidget(QLabel("SKU"))
        filter_row.addWidget(self.sku_input, 2)
        filter_row.addWidget(QLabel("WFA"))
        filter_row.addWidget(self.shipment_input, 2)
        filter_row.addWidget(QLabel("Start"))
        filter_row.addWidget(self.start_date_input)
        filter_row.addWidget(QLabel("End"))
        filter_row.addWidget(self.end_date_input)
        filter_row.addWidget(self.btn_query)
        filter_row.addWidget(self.btn_copy_summary)
        layout.addLayout(filter_row)

        self.summary_label = QLabel("Fill in SKU or WFA, then query inventory log.")
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        self.result_table = QTableWidget()
        self.result_table.setColumnCount(9)
        self.result_table.setHorizontalHeaderLabels(
            ["Time", "SKU", "Changed", "Type", "Reason", "Shipment ID", "FC", "Location", "Available Qty"]
        )
        self.result_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.result_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.result_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.result_table.setAlternatingRowColors(True)
        self.result_table.setWordWrap(False)
        header = self.result_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        for col, width in {0: 160, 1: 130, 2: 85, 3: 110, 4: 260, 5: 135, 6: 120, 7: 110, 8: 100}.items():
            self.result_table.setColumnWidth(col, width)
        layout.addWidget(self.result_table, 1)

        self.status_label = QLabel("Ready")
        self.status_label.setAlignment(Qt.AlignLeft)
        layout.addWidget(self.status_label)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.Close).clicked.connect(self.close)
        layout.addWidget(buttons)

        self.btn_query.clicked.connect(self.on_query)
        self.btn_copy_summary.clicked.connect(self.on_copy_summary)

    def _set_busy(self, busy: bool, message: str = ""):
        for widget in (
            self.btn_query,
            self.btn_copy_summary,
            self.sku_input,
            self.shipment_input,
            self.start_date_input,
            self.end_date_input,
        ):
            widget.setEnabled(not busy)
        if message:
            self.status_label.setText(message)

    def _date_text(self, widget: QDateEdit) -> str:
        value = widget.date()
        if value == widget.minimumDate():
            return ""
        return value.toString("yyyy-MM-dd")

    def _build_summary_text(self, result: dict) -> str:
        row_count = len(result.get("rows", []))
        resolved_skus = result.get("resolved_skus", []) or []
        first_positive_time = str(result.get("first_positive_time", "") or "").strip() or "Not found"
        shipment_id = str(result.get("query_shipment_id", "") or "").strip() or "-"
        return (
            f"Store: {result.get('store_name', '')} ({result.get('store_code', '')})\n"
            f"Resolved SKU: {', '.join(resolved_skus) if resolved_skus else '-'}\n"
            f"WFA: {shipment_id}\n"
            f"Log rows: {row_count}\n"
            f"First positive change: {first_positive_time}"
        )

    def _render_result(self, result: dict):
        rows = result.get("rows", []) or []
        self.result_table.setRowCount(len(rows))
        for row_idx, row in enumerate(rows):
            values = [
                row.get("transaction_time", ""),
                row.get("sku", ""),
                row.get("changed_units", ""),
                row.get("transaction_type", ""),
                row.get("transaction_reason_desc", "") or row.get("transaction_reason_code", ""),
                row.get("shipment_id", ""),
                row.get("fc_name", ""),
                row.get("transaction_location", ""),
                row.get("available_qty", ""),
            ]
            for col_idx, value in enumerate(values):
                self.result_table.setItem(row_idx, col_idx, QTableWidgetItem(str(value)))
            changed_units = float(row.get("changed_units", 0) or 0)
            if changed_units > 0:
                for col_idx in range(self.result_table.columnCount()):
                    item = self.result_table.item(row_idx, col_idx)
                    if item is not None:
                        item.setBackground(QColor("#ecfdf3"))
                        item.setForeground(QColor("#067647"))
            elif changed_units < 0:
                for col_idx in range(self.result_table.columnCount()):
                    item = self.result_table.item(row_idx, col_idx)
                    if item is not None:
                        item.setBackground(QColor("#fef3f2"))
                        item.setForeground(QColor("#b42318"))

        self.summary_label.setText(self._build_summary_text(result))
        self.status_label.setText(f"Loaded {len(rows)} inventory log rows.")

    def on_copy_summary(self):
        text = self.summary_label.text().strip()
        if not text:
            QMessageBox.information(self, "Info", "No summary to copy.")
            return
        QApplication.clipboard().setText(text)
        self.status_label.setText("Inventory log summary copied.")

    def on_query(self):
        sku = self.sku_input.text().strip()
        shipment_id = self.shipment_input.text().strip()
        if not sku and not shipment_id:
            QMessageBox.warning(self, "Warning", "Fill in SKU or WFA first.")
            return

        self._set_busy(True, "Querying inventory log...")

        def task(report_progress):
            return self.inventory_service.query_wfs_inventory_log(
                store_code=self.store_code,
                store_name=self.store_name,
                sku=sku,
                shipment_id=shipment_id,
                start_date=self._date_text(self.start_date_input),
                end_date=self._date_text(self.end_date_input),
                progress_callback=report_progress,
            )

        def on_progress(payload: dict):
            message = str(payload.get("message", "") or "Querying inventory log...")
            current = payload.get("current")
            total = payload.get("total")
            if current is not None and total:
                self.status_label.setText(f"{message} ({int(current)}/{int(total)})")
            else:
                self.status_label.setText(message)

        def on_success(result: dict):
            self._render_result(result)

        def on_error(message: str):
            QMessageBox.critical(self, "Inventory Log Query Failed", message)
            self.status_label.setText(message)

        self.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_progress=on_progress,
            on_finished=lambda: self._set_busy(False),
        )


class InventoryWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(text_label("inventory"))
        self.resize(1680, 920)
        self._adjust_window_position()

        self.inventory_service = InventoryService()
        self.export_service = ExportService()
        self.store_service = StoreService()
        self.task_runner = TaskRunner(self)
        self.current_store_code = ""
        self.current_store_name = ""
        self.current_sku = ""
        self.current_item_id = ""
        self.current_product_name = ""
        self.current_rows = []
        self.inventory_rows = []
        self._inventory_loading = False
        self._inventory_save_loading = False
        self.inventory_numeric_columns = {4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 17, 18, 19, 21, 22, 23, 29, 30}
        self.inventory_date_columns = {15, 16, 27}
        self.inventory_table_controller = TableController(page_size=100)
        self.inventory_column_keys = [
            "store_name", "sku", "item_id", "product_name_cn",
            "sales_units_7d", "daily_units_7d",
            "available_units", "reserved_units", "wfs_inbound_units", "manual_inbound_units",
            "local_available_qty", "overseas_warehouse_qty", "total_inbound_qty",
            "available_days", "total_cover_days",
            "nearest_arrival_date", "final_arrival_date",
            "tacos", "unit_profit_usd", "listing_quality",
            "movement_group", "inventory_turnover_days",
            "production_cycle_days", "shipping_lead_days",
            "arrival_warning", "risk_level",
            "product_group", "launch_date", "remark",
            "sales_units_30d", "sales_amount_30d",
        ]
        self.inventory_header_labels = [field_label(key) for key in self.inventory_column_keys]
        self.manual_inbound_compact_column_keys = [
            "store_name", "product_group", "sku", "item_id", "product_name_cn",
            "manual_inbound_units", "wfs_inbound_units", "local_available_qty",
            "overseas_warehouse_qty", "available_units", "nearest_arrival_date",
            "final_arrival_date", "production_cycle_days", "shipping_lead_days",
            "remark",
        ]
        self.manual_inbound_compact_header_labels = [field_label(key) for key in self.manual_inbound_compact_column_keys]

        self._build_ui()
        self.load_store_options()
        self.load_report_group_options()
        self.load_inventory()

    def _adjust_window_position(self):
        screen = QApplication.primaryScreen()
        if screen is None:
            return

        available = screen.availableGeometry()
        target_width = min(max(available.width() - 60, 1100), 1680)
        target_height = min(max(available.height() - 80, 720), 920)
        self.resize(target_width, target_height)

        x = available.x() + max(20, (available.width() - target_width) // 2)
        y = available.y() + max(20, (available.height() - target_height) // 2)
        self.move(x, y)

    @staticmethod
    def _safe_float(value) -> float:
        try:
            if value in ("", None, "-"):
                return 0.0
            return float(str(value).strip().replace(",", ""))
        except Exception:
            return 0.0

    @staticmethod
    def _parse_inventory_date(value):
        text = str(value or "").strip()
        if not text or text == "--":
            return datetime.max
        for fmt in ("%Y-%m-%d", "%b %d, %Y", "%B %d, %Y"):
            try:
                return datetime.strptime(text, fmt)
            except Exception:
                continue
        return datetime.max

    def _is_low_stock_warning(self, row: dict) -> bool:
        return str(row.get("risk_level", "") or "") in {"High Risk", "Medium Warning", "Low Warning"}

    @staticmethod
    def _has_chinese_name(row: dict) -> bool:
        product_name = str(row.get("product_name_cn", "") or "").strip()
        return any("\u4e00" <= ch <= "\u9fff" for ch in product_name)

    def _should_highlight_missing_name(self, row: dict) -> bool:
        if self._has_chinese_name(row):
            return False

        daily_units_sold = self._safe_float(row.get("daily_units_7d", 0))
        total_stock_qty = self._safe_float(row.get("total_stock_qty", 0))

        if daily_units_sold <= 0 and total_stock_qty <= 0:
            return False

        return True

    def _get_warning_colors(self, row_data: dict) -> tuple[QColor, QColor]:
        risk_level = str(row_data.get("risk_level", "") or "").strip()
        if risk_level == "High Risk":
            return QColor("#fecdca"), QColor("#b42318")
        if risk_level == "Medium Warning":
            return QColor("#ffead5"), QColor("#c4320a")
        return QColor("#fff1eb"), QColor("#d92d20")

    def _apply_warning_style(self, row_idx: int, row_data: dict) -> None:
        if not self._is_low_stock_warning(row_data):
            return

        bg_color, fg_color = self._get_warning_colors(row_data)

        for col_idx in range(self.inventory_table.columnCount()):
            item = self.inventory_table.item(row_idx, col_idx)
            if item is None:
                continue
            item.setBackground(bg_color)
            item.setForeground(fg_color)

    def _is_zero_inventory(self, row: dict) -> bool:
        return self._safe_float(row.get("total_stock_qty", 0)) <= 0

    def _set_busy(self, busy: bool, text: str = ""):
        set_busy((
            self.btn_import,
            self.btn_sync_wfs,
            self.btn_inventory_log,
            self.btn_search,
            self.btn_refresh,
            self.btn_export_warning,
            self.btn_prev_page,
            self.btn_next_page,
            self.risk_filter_combo,
            self.movement_filter_combo,
        ), busy, self.status_label, text)

    def _apply_order_inventory_style(self, row_idx: int, row_data: dict) -> bool:
        if not self._is_zero_inventory(row_data):
            return False

        recent_order_count = int(self._safe_float(row_data.get("order_count_30d", 0)))
        if recent_order_count > 0:
            bg_color = QColor("#fef0c7")
            fg_color = QColor("#b54708")
        else:
            bg_color = QColor("#fecdca")
            fg_color = QColor("#b42318")

        for col_idx in range(self.inventory_table.columnCount()):
            item = self.inventory_table.item(row_idx, col_idx)
            if item is None:
                continue
            item.setBackground(bg_color)
            item.setForeground(fg_color)
        return True

    def _apply_missing_name_style(self, row_idx: int, row_data: dict) -> None:
        if not self._should_highlight_missing_name(row_data):
            return

        bg_color = QColor("#fff7cc")
        fg_color = QColor("#8a6d1d")
        for col_idx in (1, 3):
            item = self.inventory_table.item(row_idx, col_idx)
            if item is None:
                continue
            item.setBackground(bg_color)
            item.setForeground(fg_color)

    def _build_ui(self):
        main_layout = QVBoxLayout(self)

        top_bar = QHBoxLayout()
        self.btn_import = QPushButton("导入库存文件")
        self.btn_sync_wfs = QPushButton("同步WFS库存")
        self.btn_inventory_log = QPushButton("Inventory Log")
        self.store_filter_combo = QComboBox()
        self.store_filter_combo.setMinimumWidth(220)

        self.group_filter_combo = QComboBox()
        self.group_filter_combo.addItem(text_label("all_report_groups"), "")

        self.risk_filter_combo = QComboBox()
        self.risk_filter_combo.addItem(text_label("all_risk_levels"), "")
        for risk in ("High Risk", "Medium Warning", "Low Warning", "Safe", "No Movement", "Unknown"):
            self.risk_filter_combo.addItem(risk, risk)

        self.movement_filter_combo = QComboBox()
        self.movement_filter_combo.addItem(text_label("all_movement_groups"), "")
        for group in ("New", "High Velocity", "Medium Velocity", "Low Velocity", "No Movement"):
            self.movement_filter_combo.addItem(group, group)

        self.quick_group_filter_combo = QComboBox()
        self.quick_group_filter_combo.setMinimumWidth(180)
        for label, value in (
            (text_label("all_quick_groups"), ""),
            ("高风险", "high_risk"),
            ("高库存", "high_stock"),
            ("无动销", "no_movement"),
            ("低利润", "low_profit"),
            ("低Listing质量", "low_listing"),
            ("高TACOS", "high_tacos"),
            ("新品", "new"),
            ("断货风险", "oos_risk"),
        ):
            self.quick_group_filter_combo.addItem(label, value)

        self.restock_checkbox = QCheckBox("仅看断货风险")
        self.high_stock_checkbox = QCheckBox("仅看高库存")
        self.new_checkbox = QCheckBox("仅看新品")
        self.no_movement_checkbox = QCheckBox("仅看无动销")
        self.high_tacos_checkbox = QCheckBox("仅看高TACOS")
        self.low_profit_checkbox = QCheckBox("仅看低利润")
        self.low_listing_checkbox = QCheckBox("仅看低Listing质量")
        self.show_hidden_zero_order_checkbox = QCheckBox("显示全部行")
        self.manual_inbound_only_checkbox = QCheckBox("仅看手动在途 > 0")
        self.manual_inbound_only_checkbox.setChecked(True)
        self.compact_view_checkbox = QCheckBox("精简表")
        self.compact_view_checkbox.setChecked(True)
        self.keyword_input = QLineEdit()
        self.keyword_input.setPlaceholderText("SKU / Item ID / 品名 / 店铺，支持空格分隔批量查询")
        self.btn_search = QPushButton(text_label("search"))
        self.btn_refresh = QPushButton(text_label("refresh"))
        self.btn_export_warning = QPushButton("导出当前筛选")

        top_bar.addWidget(self.btn_import)
        top_bar.addWidget(self.btn_sync_wfs)
        top_bar.addWidget(self.btn_inventory_log)
        top_bar.addSpacing(16)
        top_bar.addWidget(QLabel("店铺："))
        top_bar.addWidget(self.store_filter_combo)
        top_bar.addWidget(QLabel("汇报分组："))
        top_bar.addWidget(self.group_filter_combo)
        top_bar.addWidget(self.risk_filter_combo)
        top_bar.addWidget(self.movement_filter_combo)
        top_bar.addWidget(QLabel("关键词："))
        top_bar.addWidget(self.keyword_input)
        top_bar.addWidget(self.btn_search)
        top_bar.addWidget(self.btn_refresh)
        top_bar.addWidget(self.btn_export_warning)
        main_layout.addLayout(top_bar)

        quick_filter_bar = QHBoxLayout()
        quick_filter_bar.addWidget(QLabel("快速分组："))
        quick_filter_bar.addWidget(self.quick_group_filter_combo)
        quick_filter_bar.addWidget(self.new_checkbox)
        quick_filter_bar.addWidget(self.restock_checkbox)
        quick_filter_bar.addWidget(self.high_stock_checkbox)
        quick_filter_bar.addWidget(self.no_movement_checkbox)
        quick_filter_bar.addWidget(self.high_tacos_checkbox)
        quick_filter_bar.addWidget(self.low_profit_checkbox)
        quick_filter_bar.addWidget(self.low_listing_checkbox)
        quick_filter_bar.addWidget(self.show_hidden_zero_order_checkbox)
        quick_filter_bar.addWidget(self.manual_inbound_only_checkbox)
        quick_filter_bar.addWidget(self.compact_view_checkbox)
        quick_filter_bar.addStretch()
        main_layout.addLayout(quick_filter_bar)

        pager_layout = QHBoxLayout()
        self.btn_prev_page = QPushButton("\u4e0a\u4e00\u9875")
        self.btn_next_page = QPushButton("\u4e0b\u4e00\u9875")
        self.page_label = QLabel("\u7b2c 1 / 1 \u9875")
        pager_layout.addStretch()
        pager_layout.addWidget(self.btn_prev_page)
        pager_layout.addWidget(self.page_label)
        pager_layout.addWidget(self.btn_next_page)
        pager_layout.addStretch()
        main_layout.addLayout(pager_layout)

        content_layout = QHBoxLayout()
        main_layout.addLayout(content_layout)

        self.inventory_table = QTableWidget()
        self.inventory_table.setColumnCount(len(self.inventory_header_labels))
        self.inventory_table.setHorizontalHeaderLabels(self.inventory_header_labels)
        self.inventory_table.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.inventory_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.inventory_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.inventory_table.setAlternatingRowColors(True)
        self.inventory_table.setWordWrap(False)
        header = self.inventory_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.sectionClicked.connect(self.on_header_clicked)
        header.setContextMenuPolicy(Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self.on_header_menu)

        column_widths = {
            0: 130, 1: 150, 2: 130, 3: 260, 4: 95, 5: 105, 6: 105, 7: 85,
            8: 110, 9: 110, 10: 110, 11: 135, 12: 120, 13: 105, 14: 110,
            15: 120, 16: 120, 17: 120, 18: 80, 19: 115, 20: 110, 21: 125,
            22: 150, 23: 145, 24: 125, 25: 115, 26: 115, 27: 110, 28: 110,
            29: 180, 30: 90, 31: 95,
        }
        for col, width in column_widths.items():
            self.inventory_table.setColumnWidth(col, width)

        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)

        self.selected_info_label = QLabel("\u8bf7\u9009\u62e9\u4e00\u6761\u5e93\u5b58\u8bb0\u5f55")
        self.selected_info_label.setWordWrap(True)

        self.selected_sku_value = QLineEdit()
        self.selected_sku_value.setReadOnly(True)
        self.selected_item_id_value = QLineEdit()
        self.selected_item_id_value.setReadOnly(True)
        self.selected_product_name_value = QLineEdit()

        self.local_qty_input = QLineEdit()
        self.local_qty_input.setPlaceholderText("本地自发货库存")
        self.wfs_inbound_units_value = QLineEdit()
        self.wfs_inbound_units_value.setReadOnly(True)
        self.manual_inbound_units_input = QLineEdit()
        self.manual_inbound_units_input.setPlaceholderText("手动在途库存")
        self.overseas_warehouse_input = QLineEdit()
        self.overseas_warehouse_input.setPlaceholderText("海外仓库存")
        self.nearest_arrival_input = QDateEdit()
        self.final_arrival_input = QDateEdit()
        for date_input in (self.nearest_arrival_input, self.final_arrival_input):
            date_input.setCalendarPopup(True)
            date_input.setDisplayFormat("yyyy-MM-dd")
            date_input.setSpecialValueText("未设置")
            date_input.setMinimumDate(QDate(2000, 1, 1))
            date_input.setDate(date_input.minimumDate())
        self.production_cycle_input = QLineEdit()
        self.production_cycle_input.setPlaceholderText("作货周期（天）")
        self.shipping_lead_input = QLineEdit()
        self.shipping_lead_input.setPlaceholderText("船运时效（天）")

        self.launch_date_input = QDateEdit()
        self.launch_date_input.setCalendarPopup(True)
        self.launch_date_input.setDisplayFormat("yyyy-MM-dd")
        self.launch_date_input.setSpecialValueText("Not Set")
        self.launch_date_input.setMinimumDate(QDate(2000, 1, 1))
        self.launch_date_input.setDate(self.launch_date_input.minimumDate())

        self.remark_input = QPlainTextEdit()
        self.remark_input.setPlaceholderText("备注")
        self.remark_input.setFixedHeight(60)

        self.btn_copy_sku = QPushButton("\u590d\u5236")
        self.btn_copy_item_id = QPushButton("\u590d\u5236")
        self.btn_copy_product_name = QPushButton("\u590d\u5236")
        self.btn_save_product_name = QPushButton("\u4fdd\u5b58")
        self.btn_open_inventory_log = QPushButton("Open Inventory Log")
        for btn in (self.btn_copy_sku, self.btn_copy_item_id, self.btn_copy_product_name):
            btn.setFixedWidth(60)
        self.btn_save_product_name.setFixedWidth(60)

        sku_row = QHBoxLayout()
        sku_row.addWidget(self.selected_sku_value)
        sku_row.addWidget(self.btn_copy_sku)

        item_id_row = QHBoxLayout()
        item_id_row.addWidget(self.selected_item_id_value)
        item_id_row.addWidget(self.btn_copy_item_id)

        product_name_row = QHBoxLayout()
        product_name_row.addWidget(self.selected_product_name_value)
        product_name_row.addWidget(self.btn_copy_product_name)
        product_name_row.addWidget(self.btn_save_product_name)

        self.btn_save = QPushButton("保存库存字段")

        right_layout.addWidget(QLabel("当前选择"))
        right_layout.addWidget(self.selected_info_label)
        right_layout.addWidget(QLabel("SKU"))
        right_layout.addLayout(sku_row)
        right_layout.addWidget(self.btn_open_inventory_log)
        right_layout.addWidget(QLabel("Item ID"))
        right_layout.addLayout(item_id_row)
        right_layout.addWidget(QLabel("品名"))
        right_layout.addLayout(product_name_row)
        right_layout.addWidget(QLabel(field_label("local_available_qty")))
        right_layout.addWidget(self.local_qty_input)
        right_layout.addWidget(QLabel(field_label("wfs_inbound_units")))
        right_layout.addWidget(self.wfs_inbound_units_value)
        right_layout.addWidget(QLabel(field_label("manual_inbound_units")))
        right_layout.addWidget(self.manual_inbound_units_input)
        right_layout.addWidget(QLabel(field_label("overseas_warehouse_qty")))
        right_layout.addWidget(self.overseas_warehouse_input)
        right_layout.addWidget(QLabel(field_label("nearest_arrival_date")))
        right_layout.addWidget(self.nearest_arrival_input)
        right_layout.addWidget(QLabel(field_label("final_arrival_date")))
        right_layout.addWidget(self.final_arrival_input)
        right_layout.addWidget(QLabel(field_label("production_cycle_days")))
        right_layout.addWidget(self.production_cycle_input)
        right_layout.addWidget(QLabel(field_label("shipping_lead_days")))
        right_layout.addWidget(self.shipping_lead_input)
        right_layout.addWidget(QLabel(field_label("launch_date")))
        right_layout.addWidget(self.launch_date_input)
        right_layout.addWidget(QLabel(field_label("remark")))
        right_layout.addWidget(self.remark_input)
        right_layout.addWidget(self.btn_save)
        right_layout.addStretch()

        right_scroll = QScrollArea()
        right_scroll.setWidgetResizable(True)
        right_scroll.setMinimumWidth(320)
        right_scroll.setMaximumWidth(430)
        right_scroll.setWidget(right_panel)

        content_layout.addWidget(self.inventory_table, 8)
        content_layout.addWidget(right_scroll, 3)

        self.status_label = QLabel("\u5c31\u7eea")
        self.status_label.setAlignment(Qt.AlignLeft)
        main_layout.addWidget(self.status_label)

        self.btn_import.clicked.connect(self.on_import_inventory)
        self.btn_sync_wfs.clicked.connect(self.on_sync_wfs_inventory)
        self.btn_inventory_log.clicked.connect(self.on_open_inventory_log)
        self.btn_search.clicked.connect(self.load_inventory)
        self.btn_refresh.clicked.connect(self.load_inventory)
        self.btn_export_warning.clicked.connect(self.on_export_filtered_inventory)
        self.btn_prev_page.clicked.connect(self.on_prev_page)
        self.btn_next_page.clicked.connect(self.on_next_page)
        self.store_filter_combo.currentIndexChanged.connect(self.on_store_filter_changed)
        self.group_filter_combo.currentIndexChanged.connect(self.load_inventory)
        self.risk_filter_combo.currentIndexChanged.connect(self.load_inventory)
        self.movement_filter_combo.currentIndexChanged.connect(self.load_inventory)
        self.quick_group_filter_combo.currentIndexChanged.connect(self.load_inventory)
        self.restock_checkbox.checkStateChanged.connect(self.load_inventory)
        self.high_stock_checkbox.checkStateChanged.connect(self.load_inventory)
        self.new_checkbox.checkStateChanged.connect(self.load_inventory)
        self.no_movement_checkbox.checkStateChanged.connect(self.load_inventory)
        self.high_tacos_checkbox.checkStateChanged.connect(self.load_inventory)
        self.low_profit_checkbox.checkStateChanged.connect(self.load_inventory)
        self.low_listing_checkbox.checkStateChanged.connect(self.load_inventory)
        self.show_hidden_zero_order_checkbox.checkStateChanged.connect(self.load_inventory)
        self.manual_inbound_only_checkbox.checkStateChanged.connect(self.load_inventory)
        self.compact_view_checkbox.checkStateChanged.connect(self.refresh_inventory_table)
        self.inventory_table.itemSelectionChanged.connect(self.on_row_selected)
        self.btn_copy_sku.clicked.connect(self.on_copy_selected_sku)
        self.btn_copy_item_id.clicked.connect(self.on_copy_selected_item_id)
        self.btn_copy_product_name.clicked.connect(self.on_copy_selected_product_name)
        self.btn_save_product_name.clicked.connect(self.on_save_product_name)
        self.btn_open_inventory_log.clicked.connect(self.on_open_inventory_log)
        self.btn_save.clicked.connect(self.on_save_note)

    def load_store_options(self):
        self.store_filter_combo.blockSignals(True)
        self.store_filter_combo.clear()
        self.store_filter_combo.addItem("All Stores", "")
        try:
            for store in self.store_service.get_store_list():
                self.store_filter_combo.addItem(
                    f"{store['store_name']} ({store['store_code']})",
                    store["store_code"],
                )
        finally:
            self.store_filter_combo.blockSignals(False)

    def load_report_group_options(self):
        current_value = self.group_filter_combo.currentData()
        store_code = self.store_filter_combo.currentData() or ""
        groups = self.inventory_service.get_inventory_report_group_options(store_code=store_code)
        self.group_filter_combo.blockSignals(True)
        self.group_filter_combo.clear()
        self.group_filter_combo.addItem(text_label("all_report_groups"), "")
        for group in groups:
            self.group_filter_combo.addItem(group, group)
        index = self.group_filter_combo.findData(current_value)
        self.group_filter_combo.setCurrentIndex(index if index >= 0 else 0)
        self.group_filter_combo.blockSignals(False)

    def on_store_filter_changed(self):
        self.load_report_group_options()
        self.load_inventory()

    def on_import_inventory(self):
        store_code = self.store_filter_combo.currentData()
        store_text = self.store_filter_combo.currentText()
        if not store_code:
            QMessageBox.warning(self, "\u63d0\u793a", "\u5bfc\u5165\u5e93\u5b58\u524d\u8bf7\u5148\u9009\u62e9\u5177\u4f53\u5e97\u94fa")
            return

        store_name = store_text.split(" (")[0] if " (" in store_text else store_text
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "\u9009\u62e9\u5e93\u5b58\u6587\u4ef6",
            "",
            "Excel Files (*.xlsx *.xls);;CSV Files (*.csv)",
        )
        if not file_path:
            return

        self._set_busy(True, "\u6b63\u5728\u5bfc\u5165\u5e93\u5b58\u6587\u4ef6...")

        def task():
            return self.inventory_service.import_inventory(file_path, store_code, store_name)

        def on_success(result):
            QMessageBox.information(self, "\u5bfc\u5165\u6210\u529f", result["message"])
            self.status_label.setText(result["message"])
            self.load_inventory()

        def on_error(message: str):
            QMessageBox.critical(self, "\u5bfc\u5165\u5931\u8d25", message)
            self.status_label.setText(f"\u5e93\u5b58\u5bfc\u5165\u5931\u8d25\uff1a{message}")

        self.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_finished=lambda: self._set_busy(False),
        )

    def on_sync_wfs_inventory(self):
        store_code = self.store_filter_combo.currentData()
        store_text = self.store_filter_combo.currentText()
        if not store_code:
            QMessageBox.warning(self, "\u63d0\u793a", "\u81ea\u52a8\u83b7\u53d6WFS\u5e93\u5b58\u524d\u8bf7\u5148\u9009\u62e9\u5177\u4f53\u5e97\u94fa")
            return

        store_name = store_text.split(" (")[0] if " (" in store_text else store_text
        self._set_busy(True, "\u6b63\u5728\u83b7\u53d6WFS\u5e93\u5b58...")

        def task(report_progress):
            return self.inventory_service.sync_wfs_inventory_from_api(
                store_code=store_code,
                store_name=store_name,
                progress_callback=report_progress,
            )

        def on_progress(payload: dict):
            message = str(payload.get("message", "") or "\u6b63\u5728\u83b7\u53d6WFS\u5e93\u5b58...")
            current = payload.get("current")
            total = payload.get("total")
            if current is not None and total:
                self.status_label.setText(f"{message}\uff08{int(current)}/{int(total)}\uff09")
            else:
                self.status_label.setText(message)

        def on_success(result):
            QMessageBox.information(self, "\u83b7\u53d6\u6210\u529f", result["message"])
            self.status_label.setText(result["message"])
            self.load_inventory()

        def on_error(message: str):
            QMessageBox.critical(self, "\u83b7\u53d6\u5931\u8d25", message)
            self.status_label.setText(f"\u81ea\u52a8\u83b7\u53d6WFS\u5e93\u5b58\u5931\u8d25\uff1a{message}")

        self.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_progress=on_progress,
            on_finished=lambda: self._set_busy(False),
        )

    def on_open_inventory_log(self):
        store_code = self.current_store_code or (self.store_filter_combo.currentData() or "")
        if not store_code:
            QMessageBox.warning(self, "Warning", "Open inventory log after selecting a specific store.")
            return

        store_text = self.store_filter_combo.currentText()
        store_name = self.current_store_name or (store_text.split(" (")[0] if " (" in store_text else store_text)
        dialog = InventoryLogDialog(
            inventory_service=self.inventory_service,
            task_runner=self.task_runner,
            store_code=store_code,
            store_name=store_name,
            default_sku=self.current_sku,
            parent=self,
        )
        dialog.exec()

    def load_inventory(self):
        if self._inventory_loading:
            return
        quick_group = self.quick_group_filter_combo.currentData() or ""
        risk_filter = self.risk_filter_combo.currentData() or ""
        movement_filter = self.movement_filter_combo.currentData() or ""
        if quick_group == "high_risk":
            risk_filter = "High Risk"
        elif quick_group == "new":
            movement_filter = "New"
        elif quick_group == "no_movement":
            movement_filter = "No Movement"
        self._inventory_loading = True
        self._set_busy(True, "正在加载库存...")

        def task():
            rows = self.inventory_service.get_inventory_list(
                store_code=self.store_filter_combo.currentData() or "",
                keyword=self.keyword_input.text().strip(),
                report_group=self.group_filter_combo.currentData() or "",
                replenish_only=self.restock_checkbox.isChecked(),
                show_all=self.show_hidden_zero_order_checkbox.isChecked(),
                risk_filter=risk_filter,
                movement_filter=movement_filter,
                high_stock_only=self.high_stock_checkbox.isChecked() or quick_group == "high_stock",
                new_only=self.new_checkbox.isChecked() or quick_group == "new",
                no_movement_only=self.no_movement_checkbox.isChecked() or quick_group == "no_movement",
                high_tacos_only=self.high_tacos_checkbox.isChecked() or quick_group == "high_tacos",
                low_profit_only=self.low_profit_checkbox.isChecked() or quick_group == "low_profit",
                low_listing_only=self.low_listing_checkbox.isChecked() or quick_group == "low_listing",
            )
            if quick_group == "oos_risk":
                rows = [row for row in rows if row.get("is_oos_risk") or row.get("risk_level") in {"High Risk", "Medium Warning", "Low Warning"}]
            if self.manual_inbound_only_checkbox.isChecked():
                rows = [row for row in rows if self._safe_float(row.get("manual_inbound_units", 0)) > 0]
            for row in rows:
                row["missing_chinese_name"] = self._should_highlight_missing_name(row)
            return rows

        def on_success(rows):
            self.inventory_rows = list(rows or [])
            self.inventory_table_controller.current_page = 1
            self.refresh_inventory_table()

        def on_error(message: str):
            QMessageBox.warning(self, "库存加载失败", f"后台数据正在更新，请稍后刷新。\n\n{message}")
            self.status_label.setText(f"库存加载失败：{message}")

        def on_finished():
            self._inventory_loading = False
            self._set_busy(False)

        self.task_runner.run(task, on_success=on_success, on_error=on_error, on_finished=on_finished)

    def refresh_inventory_table(self):
        rows = self._get_filtered_sorted_rows()
        self.current_rows = rows
        total_rows = len(rows)
        page_rows, total_pages = self.inventory_table_controller.page_slice(rows)
        active_column_keys = self._active_inventory_column_keys()
        active_header_labels = self._active_inventory_header_labels()

        self.inventory_table.setColumnCount(len(active_header_labels))
        self.inventory_table.setHorizontalHeaderLabels(active_header_labels)
        self.inventory_table.setRowCount(len(page_rows))
        for row_idx, row in enumerate(page_rows):
            for col_idx, key in enumerate(active_column_keys):
                value = row.get(key, "")
                if key in {"tacos"}:
                    value = "-" if value is None else f"{self._safe_float(value):.2%}"
                elif value in (None, ""):
                    value = "-"
                self.inventory_table.setItem(row_idx, col_idx, QTableWidgetItem(str(value)))
            if not self._apply_order_inventory_style(row_idx, row):
                self._apply_warning_style(row_idx, row)
            if row.get("is_high_stock"):
                for col_idx in range(self.inventory_table.columnCount()):
                    item = self.inventory_table.item(row_idx, col_idx)
                    if item:
                        item.setBackground(QColor("#dbeafe"))
                        item.setForeground(QColor("#1d4ed8"))
            self._apply_missing_name_style(row_idx, row)

        self.current_store_code = ""
        self.current_store_name = ""
        self.current_sku = ""
        self.current_item_id = ""
        self.current_product_name = ""
        self.selected_sku_value.clear()
        self.selected_item_id_value.clear()
        self.selected_product_name_value.clear()
        self.local_qty_input.clear()
        self.wfs_inbound_units_value.clear()
        self.manual_inbound_units_input.clear()
        self.overseas_warehouse_input.clear()
        self.nearest_arrival_input.setDate(self.nearest_arrival_input.minimumDate())
        self.final_arrival_input.setDate(self.final_arrival_input.minimumDate())
        self.production_cycle_input.clear()
        self.shipping_lead_input.clear()
        self.launch_date_input.setDate(self.launch_date_input.minimumDate())
        self.remark_input.clear()
        self.selected_info_label.setText("\u8bf7\u9009\u62e9\u4e00\u6761\u5e93\u5b58\u8bb0\u5f55")
        warning_count = sum(1 for row in rows if self._is_low_stock_warning(row))
        high_stock_count = sum(1 for row in rows if row.get("is_high_stock"))
        missing_name_count = sum(1 for row in rows if self._should_highlight_missing_name(row))
        filter_count = active_filter_count(self.inventory_table_controller)
        self._update_header_labels()
        self._apply_inventory_column_widths(active_column_keys)
        self.page_label.setText(f"\u7b2c {self.inventory_table_controller.current_page} / {total_pages} \u9875")
        self.btn_prev_page.setEnabled(self.inventory_table_controller.current_page > 1)
        self.btn_next_page.setEnabled(self.inventory_table_controller.current_page < total_pages)
        mode_text = "，手动在途精简表" if self._is_manual_inbound_compact_mode() else ""
        self.status_label.setText(
            f"已加载库存：{len(page_rows)} / {total_rows}，每页 {self.inventory_table_controller.page_size}，"
            f"列筛选 {filter_count}，风险 {warning_count}，高库存 {high_stock_count}，缺中文名 {missing_name_count}{mode_text}"
        )

    def on_export_filtered_inventory(self):
        export_rows = list(self.current_rows)
        if not export_rows:
            QMessageBox.information(self, "\u63d0\u793a", "\u5f53\u524d\u7b5b\u9009\u7ed3\u679c\u4e2d\u6ca1\u6709\u53ef\u5bfc\u51fa\u7684\u5e93\u5b58\u8bb0\u5f55")
            return

        try:
            output_path = self.export_service.export_inventory_rows(
                rows=export_rows,
                store_code=self.store_filter_combo.currentData() or "",
                sales_group=self.group_filter_combo.currentData() or "",
                keyword=self.keyword_input.text().strip(),
                header_language="zh",
            )
            os.startfile(str(EXPORT_DIR))
            QMessageBox.information(self, "\u5bfc\u51fa\u6210\u529f", f"\u5f53\u524d\u7b5b\u9009\u5e93\u5b58\u5df2\u5bfc\u51fa\uff1a\n{output_path}")
            self.status_label.setText(f"\u5f53\u524d\u7b5b\u9009\u5e93\u5b58\u5df2\u5bfc\u51fa\uff1a{output_path}")
        except Exception as e:
            QMessageBox.critical(self, "\u5bfc\u51fa\u5931\u8d25", str(e))
            self.status_label.setText(f"\u5bfc\u51fa\u5f53\u524d\u7b5b\u9009\u5e93\u5b58\u5931\u8d25\uff1a{e}")

    def on_row_selected(self):
        selected = self.inventory_table.selectedItems()
        if not selected:
            return

        table_row = selected[0].row()
        row_index = (self.inventory_table_controller.current_page - 1) * self.inventory_table_controller.page_size + table_row
        if row_index < 0 or row_index >= len(self.current_rows):
            self.selected_info_label.setText("\u672a\u627e\u5230\u5f53\u524d\u5e93\u5b58\u8be6\u60c5")
            set_status_with_selection_summary(self.status_label, "\u672a\u627e\u5230\u5f53\u524d\u5e93\u5b58\u8be6\u60c5", self.inventory_table)
            return

        current = self.current_rows[row_index]
        self.current_store_code = str(current.get("store_code", "") or "")
        self.current_store_name = str(current.get("store_name", "") or "")
        self.current_sku = str(current.get("sku", "") or "")
        self.current_item_id = str(current.get("item_id", "") or "")
        self.current_product_name = str(current.get("product_name_cn", "") or "")
        self.selected_sku_value.setText(self.current_sku)
        self.selected_item_id_value.setText(self.current_item_id)
        self.selected_product_name_value.setText(self.current_product_name)

        if not self.current_store_code:
            self.selected_info_label.setText("\u672a\u627e\u5230\u5bf9\u5e94\u5e97\u94fa\u7f16\u7801")
            set_status_with_selection_summary(self.status_label, "\u672a\u627e\u5230\u5bf9\u5e94\u5e97\u94fa\u7f16\u7801", self.inventory_table)
            return

        self.selected_info_label.setText(
            f"Store: {current.get('store_name', '')}\n"
            f"SKU: {current.get('sku', '')}\n"
            f"Item ID: {current.get('item_id', '')}\n"
            f"Product: {current.get('product_name_cn', '')}\n"
            f"Report Group: {current.get('product_group', self.inventory_service.UNASSIGNED_REPORT_GROUP)}\n"
            f"Movement: {current.get('movement_group', '')}\n"
            f"Risk: {current.get('risk_level', '')}\n"
            f"Available Days: {current.get('available_days', '')}\n"
            f"Total Cover Days: {current.get('total_cover_days', '')}\n"
            f"TACOS: {self._safe_float(current.get('tacos', 0)):.2%}"
        )
        self.local_qty_input.setText(str(current.get("local_available_qty", "") or "0"))
        self.wfs_inbound_units_value.setText(str(current.get("wfs_inbound_units", current.get("inbound_units", "")) or "0"))
        self.manual_inbound_units_input.setText(str(current.get("manual_inbound_units", "") or "0"))
        self.overseas_warehouse_input.setText(str(current.get("overseas_warehouse_qty", "") or "0"))
        self.production_cycle_input.setText(str(current.get("production_cycle_days", "") or "0"))
        self.shipping_lead_input.setText(str(current.get("shipping_lead_days", "") or "0"))
        for field_name, input_widget in (
            ("nearest_arrival_date", self.nearest_arrival_input),
            ("final_arrival_date", self.final_arrival_input),
        ):
            value = str(current.get(field_name, "") or "").strip()
            if value:
                parsed_date = QDate.fromString(value[:10], "yyyy-MM-dd")
                input_widget.setDate(parsed_date if parsed_date.isValid() else input_widget.minimumDate())
            else:
                input_widget.setDate(input_widget.minimumDate())
        launch_date = str(current.get("launch_date", "") or "").strip()
        if launch_date:
            parsed_date = QDate.fromString(launch_date, "yyyy-MM-dd")
            self.launch_date_input.setDate(parsed_date if parsed_date.isValid() else self.launch_date_input.minimumDate())
        else:
            self.launch_date_input.setDate(self.launch_date_input.minimumDate())
        self.remark_input.setPlainText(str(current.get("remark", "") or ""))
        set_status_with_selection_summary(
            self.status_label,
            f"\u5df2\u9009\u4e2d\u5e93\u5b58SKU\uff1a{self.current_sku}",
            self.inventory_table,
        )

    def on_save_note(self):
        if not self.current_store_code or not self.current_sku:
            QMessageBox.warning(self, "\u63d0\u793a", "\u8bf7\u5148\u9009\u62e9\u4e00\u6761\u5e93\u5b58\u8bb0\u5f55")
            return
        if self._inventory_save_loading:
            return

        launch_date = self.launch_date_input.date()
        launch_date_text = ""
        if launch_date != self.launch_date_input.minimumDate():
            launch_date_text = launch_date.toString("yyyy-MM-dd")
        nearest_arrival_text = ""
        if self.nearest_arrival_input.date() != self.nearest_arrival_input.minimumDate():
            nearest_arrival_text = self.nearest_arrival_input.date().toString("yyyy-MM-dd")
        final_arrival_text = ""
        if self.final_arrival_input.date() != self.final_arrival_input.minimumDate():
            final_arrival_text = self.final_arrival_input.date().toString("yyyy-MM-dd")

        self._inventory_save_loading = True
        self._set_busy(True, "正在保存库存备注...")

        def task():
            return self.inventory_service.update_inventory_note(
                store_code=self.current_store_code,
                sku=self.current_sku,
                local_available_qty=self.local_qty_input.text(),
                manual_inbound_units=self.manual_inbound_units_input.text(),
                launch_date=launch_date_text,
                remark=self.remark_input.toPlainText(),
                overseas_warehouse_qty=self.overseas_warehouse_input.text(),
                first_leg_inbound_qty="0",
                nearest_arrival_date=nearest_arrival_text,
                final_arrival_date=final_arrival_text,
                production_cycle_days=self.production_cycle_input.text(),
                shipping_lead_days=self.shipping_lead_input.text(),
            )

        def on_success(result):
            QMessageBox.information(self, "\u4fdd\u5b58\u6210\u529f", result["message"])
            self.status_label.setText(result["message"])
            self.load_inventory()

        def on_error(message: str):
            QMessageBox.critical(self, "\u4fdd\u5b58\u5931\u8d25", message)
            self.status_label.setText(f"\u5e93\u5b58\u5907\u6ce8\u4fdd\u5b58\u5931\u8d25\uff1a{message}")

        def on_finished():
            self._inventory_save_loading = False
            self._set_busy(False)

        self.task_runner.run(task, on_success=on_success, on_error=on_error, on_finished=on_finished)

    def on_save_product_name(self):
        if not self.current_sku:
            QMessageBox.warning(self, "\u63d0\u793a", "\u8bf7\u5148\u9009\u62e9\u4e00\u6761\u5e93\u5b58\u8bb0\u5f55")
            return
        if self._inventory_save_loading:
            return

        self._inventory_save_loading = True
        self._set_busy(True, "正在保存中文品名...")

        def task():
            return self.inventory_service.update_product_name_cn(
                sku=self.current_sku,
                product_name_cn=self.selected_product_name_value.text(),
            )

        def on_success(result):
            self.current_product_name = self.selected_product_name_value.text().strip()
            QMessageBox.information(self, "\u4fdd\u5b58\u6210\u529f", result["message"])
            self.status_label.setText(result["message"])
            self.load_inventory()

        def on_error(message: str):
            QMessageBox.critical(self, "\u4fdd\u5b58\u5931\u8d25", message)
            self.status_label.setText(f"\u4e2d\u6587\u540d\u79f0\u4fdd\u5b58\u5931\u8d25\uff1a{message}")

        def on_finished():
            self._inventory_save_loading = False
            self._set_busy(False)

        self.task_runner.run(task, on_success=on_success, on_error=on_error, on_finished=on_finished)

    def _copy_text(self, value: str, label: str):
        text = str(value or "").strip()
        if not text:
            QMessageBox.information(self, "\u63d0\u793a", f"\u5f53\u524d\u6ca1\u6709\u53ef\u590d\u5236\u7684{label}")
            return
        QApplication.clipboard().setText(text)
        self.status_label.setText(f"{label}\u5df2\u590d\u5236\uff1a{text}")

    def on_copy_selected_sku(self):
        self._copy_text(self.current_sku, "SKU")

    def on_copy_selected_item_id(self):
        self._copy_text(self.current_item_id, "Item ID")

    def on_copy_selected_product_name(self):
        self._copy_text(self.current_product_name, "\u54c1\u540d")

    def _get_cell_value(self, row: dict, col_idx: int):
        column_keys = self._active_inventory_column_keys()
        if col_idx < 0 or col_idx >= len(column_keys):
            return ""
        value = row.get(column_keys[col_idx], "")
        return "-" if value in (None, "") else value

    def _get_filtered_sorted_rows(self) -> list[dict]:
        return self.inventory_table_controller.apply(
            list(self.inventory_rows),
            match_filter=self._match_filter,
            sort_value=self._get_sort_value,
        )

    def _get_sort_value(self, row: dict, col_idx: int):
        value = self._get_cell_value(row, col_idx)
        key = self._column_key_at(col_idx)
        if self._is_numeric_column_key(key):
            return self._safe_float(value)
        if self._is_date_column_key(key):
            return self._parse_inventory_date(value)
        return str(value or "").strip().lower()

    def _match_filter(self, row: dict, col_idx: int, filter_value) -> bool:
        cell_value = self._get_cell_value(row, col_idx)
        if isinstance(filter_value, dict):
            if filter_value.get("type") == "values":
                return str(cell_value or "") in filter_value.get("values", [])
            if filter_value.get("type") == "number_range":
                value = self._safe_float(cell_value)
                min_value = filter_value.get("min")
                max_value = filter_value.get("max")
                if min_value not in ("", None) and value < float(min_value):
                    return False
                if max_value not in ("", None) and value > float(max_value):
                    return False
                return True
            if filter_value.get("type") == "date_range":
                value = str(cell_value or "").strip()
                start_value = str(filter_value.get("start", "") or "").strip()
                end_value = str(filter_value.get("end", "") or "").strip()
                if start_value and value < start_value:
                    return False
                if end_value and value > end_value:
                    return False
                return True
        return str(filter_value or "").strip().lower() in str(cell_value or "").strip().lower()

    def _update_header_labels(self):
        base_labels = self._active_inventory_header_labels()
        labels = []
        for idx, base in enumerate(base_labels):
            label = base
            if self.inventory_table_controller.column_filters.get(idx):
                label += " [\u7b5b]"
            if idx == self.inventory_table_controller.sort_column:
                label += " \u2191" if self.inventory_table_controller.sort_order == Qt.AscendingOrder else " \u2193"
            labels.append(label)
        self.inventory_table.setHorizontalHeaderLabels(labels)

    def _is_manual_inbound_compact_mode(self) -> bool:
        return self.manual_inbound_only_checkbox.isChecked() and self.compact_view_checkbox.isChecked()

    def _active_inventory_column_keys(self) -> list[str]:
        return self.manual_inbound_compact_column_keys if self._is_manual_inbound_compact_mode() else self.inventory_column_keys

    def _active_inventory_header_labels(self) -> list[str]:
        return self.manual_inbound_compact_header_labels if self._is_manual_inbound_compact_mode() else self.inventory_header_labels

    def _column_key_at(self, col_idx: int) -> str:
        column_keys = self._active_inventory_column_keys()
        if col_idx < 0 or col_idx >= len(column_keys):
            return ""
        return column_keys[col_idx]

    @staticmethod
    def _is_numeric_column_key(key: str) -> bool:
        return key in {
            "sales_units_7d", "daily_units_7d", "available_units", "reserved_units",
            "wfs_inbound_units", "manual_inbound_units", "local_available_qty",
            "overseas_warehouse_qty", "total_inbound_qty", "available_days",
            "total_cover_days", "tacos", "unit_profit_usd", "listing_quality",
            "inventory_turnover_days", "production_cycle_days", "shipping_lead_days",
            "sales_units_30d", "sales_amount_30d",
        }

    @staticmethod
    def _is_date_column_key(key: str) -> bool:
        return key in {"nearest_arrival_date", "final_arrival_date", "launch_date"}

    def _apply_inventory_column_widths(self, active_column_keys: list[str]) -> None:
        width_by_key = {
            "store_name": 130,
            "product_group": 130,
            "sku": 150,
            "item_id": 130,
            "product_name_cn": 260,
            "manual_inbound_units": 110,
            "wfs_inbound_units": 110,
            "local_available_qty": 110,
            "overseas_warehouse_qty": 135,
            "available_units": 105,
            "nearest_arrival_date": 120,
            "final_arrival_date": 120,
            "production_cycle_days": 120,
            "shipping_lead_days": 120,
            "remark": 180,
        }
        for col_idx, key in enumerate(active_column_keys):
            width = width_by_key.get(key)
            if width:
                self.inventory_table.setColumnWidth(col_idx, width)

    def on_header_clicked(self, logical_index: int):
        self.inventory_table_controller.set_sort(logical_index)
        self.refresh_inventory_table()

    def on_header_menu(self, pos):
        header = self.inventory_table.horizontalHeader()
        logical_index = header.logicalIndexAt(pos)
        if logical_index < 0:
            return
        column_key = self._column_key_at(logical_index)
        header_label = self._active_inventory_header_labels()[logical_index]
        menu = QMenu(self)
        action_sort_asc = menu.addAction("\u5347\u5e8f")
        action_sort_desc = menu.addAction("\u964d\u5e8f")
        menu.addSeparator()
        action_values = menu.addAction("\u503c\u5217\u8868\u7b5b\u9009...")
        action_range = None
        if self._is_numeric_column_key(column_key):
            action_range = menu.addAction("\u6570\u5b57\u533a\u95f4\u7b5b\u9009...")
        elif self._is_date_column_key(column_key):
            action_range = menu.addAction("\u65e5\u671f\u533a\u95f4\u7b5b\u9009...")
        action_text = menu.addAction("\u7b5b\u9009\u5f53\u524d\u5217...")
        action_clear = menu.addAction("\u6e05\u9664\u5f53\u524d\u5217\u7b5b\u9009")
        action_clear_all = menu.addAction("\u6e05\u9664\u5168\u90e8\u7b5b\u9009")
        chosen = menu.exec(header.mapToGlobal(pos))

        if chosen == action_sort_asc:
            self.inventory_table_controller.sort_column = logical_index
            self.inventory_table_controller.sort_order = Qt.AscendingOrder
        elif chosen == action_sort_desc:
            self.inventory_table_controller.sort_column = logical_index
            self.inventory_table_controller.sort_order = Qt.DescendingOrder
        elif chosen == action_values:
            self._open_value_filter_dialog(logical_index)
            return
        elif action_range is not None and chosen == action_range:
            if self._is_numeric_column_key(column_key):
                self._open_number_range_dialog(logical_index)
            else:
                self._open_date_range_dialog(logical_index)
            return
        elif chosen == action_text:
            text, ok = QInputDialog.getText(self, "\u5217\u7b5b\u9009", f"\u8bf7\u8f93\u5165\u201c{header_label}\u201d\u7684\u7b5b\u9009\u5185\u5bb9\uff1a")
            if ok:
                self.inventory_table_controller.column_filters[logical_index] = text.strip()
            else:
                return
        elif chosen == action_clear:
            self.inventory_table_controller.column_filters.pop(logical_index, None)
        elif chosen == action_clear_all:
            self.inventory_table_controller.clear_all_filters()
        else:
            return
        self.inventory_table_controller.current_page = 1
        self.refresh_inventory_table()

    def _open_value_filter_dialog(self, logical_index: int):
        values = []
        seen = set()
        for row in self.inventory_rows:
            value = str(self._get_cell_value(row, logical_index) or "")
            if value in seen:
                continue
            seen.add(value)
            values.append(value)
        values.sort(key=lambda x: x.lower())
        current_filter = self.inventory_table_controller.column_filters.get(logical_index, {})
        checked_values = open_value_filter_dialog(
            self,
            f"{self._active_inventory_header_labels()[logical_index]} \u503c\u7b5b\u9009",
            values,
            current_filter,
        )
        if checked_values is None:
            return
        if len(checked_values) == len(values):
            self.inventory_table_controller.column_filters.pop(logical_index, None)
        else:
            self.inventory_table_controller.column_filters[logical_index] = {"type": "values", "values": checked_values}
        self.inventory_table_controller.current_page = 1
        self.refresh_inventory_table()
        return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"{self.inventory_header_labels[logical_index]} \u503c\u7b5b\u9009")
        dialog.resize(360, 480)
        layout = QVBoxLayout(dialog)
        list_widget = QListWidget()
        for value in values:
            item = QListWidgetItem(value if value else "(\u7a7a)")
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
            self.inventory_table_controller.column_filters.pop(logical_index, None)
        else:
            self.inventory_table_controller.column_filters[logical_index] = {"type": "values", "values": checked_values}
        self.inventory_table_controller.current_page = 1
        self.refresh_inventory_table()

    def _open_number_range_dialog(self, logical_index: int):
        current_filter = self.inventory_table_controller.column_filters.get(logical_index, {})
        result = open_number_range_dialog(
            self,
            f"{self._active_inventory_header_labels()[logical_index]} \u6570\u5b57\u533a\u95f4\u7b5b\u9009",
            current_filter,
        )
        if result is None:
            return
        min_value, max_value = result
        if not min_value and not max_value:
            self.inventory_table_controller.column_filters.pop(logical_index, None)
        else:
            self.inventory_table_controller.column_filters[logical_index] = {"type": "number_range", "min": min_value, "max": max_value}
        self.inventory_table_controller.current_page = 1
        self.refresh_inventory_table()
        return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"{self.inventory_header_labels[logical_index]} \u6570\u5b57\u533a\u95f4\u7b5b\u9009")
        layout = QVBoxLayout(dialog)
        min_input = QLineEdit(str(current_filter.get("min", "")) if isinstance(current_filter, dict) else "")
        max_input = QLineEdit(str(current_filter.get("max", "")) if isinstance(current_filter, dict) else "")
        min_input.setPlaceholderText("\u6700\u5c0f\u503c")
        max_input.setPlaceholderText("\u6700\u5927\u503c")
        layout.addWidget(QLabel("\u6700\u5c0f\u503c"))
        layout.addWidget(min_input)
        layout.addWidget(QLabel("\u6700\u5927\u503c"))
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
            self.inventory_table_controller.column_filters.pop(logical_index, None)
        else:
            self.inventory_table_controller.column_filters[logical_index] = {"type": "number_range", "min": min_value, "max": max_value}
        self.inventory_table_controller.current_page = 1
        self.refresh_inventory_table()

    def _open_date_range_dialog(self, logical_index: int):
        current_filter = self.inventory_table_controller.column_filters.get(logical_index, {})
        result = open_date_range_dialog(
            self,
            f"{self._active_inventory_header_labels()[logical_index]} \u65e5\u671f\u533a\u95f4\u7b5b\u9009",
            current_filter,
        )
        if result is None:
            return
        start_value, end_value = result
        if not start_value and not end_value:
            self.inventory_table_controller.column_filters.pop(logical_index, None)
        else:
            self.inventory_table_controller.column_filters[logical_index] = {"type": "date_range", "start": start_value, "end": end_value}
        self.inventory_table_controller.current_page = 1
        self.refresh_inventory_table()
        return
        dialog = QDialog(self)
        dialog.setWindowTitle(f"{self.inventory_header_labels[logical_index]} \u65e5\u671f\u533a\u95f4\u7b5b\u9009")
        layout = QVBoxLayout(dialog)
        start_input = QDateEdit()
        end_input = QDateEdit()
        for widget in (start_input, end_input):
            widget.setCalendarPopup(True)
            widget.setDisplayFormat("yyyy-MM-dd")
            widget.setMinimumDate(QDate(2000, 1, 1))
            widget.setSpecialValueText("\u672a\u8bbe\u7f6e")
            widget.setDate(widget.minimumDate())
        if isinstance(current_filter, dict):
            start_value = str(current_filter.get("start", "") or "")
            end_value = str(current_filter.get("end", "") or "")
            if start_value:
                parsed = QDate.fromString(start_value, "yyyy-MM-dd")
                if parsed.isValid():
                    start_input.setDate(parsed)
            if end_value:
                parsed = QDate.fromString(end_value, "yyyy-MM-dd")
                if parsed.isValid():
                    end_input.setDate(parsed)
        layout.addWidget(QLabel("\u5f00\u59cb\u65e5\u671f"))
        layout.addWidget(start_input)
        layout.addWidget(QLabel("\u7ed3\u675f\u65e5\u671f"))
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
            self.inventory_table_controller.column_filters.pop(logical_index, None)
        else:
            self.inventory_table_controller.column_filters[logical_index] = {"type": "date_range", "start": start_value, "end": end_value}
        self.inventory_table_controller.current_page = 1
        self.refresh_inventory_table()

    def on_prev_page(self):
        if self.inventory_table_controller.previous_page():
            self.refresh_inventory_table()

    def on_next_page(self):
        if self.inventory_table_controller.next_page(len(self._get_filtered_sorted_rows())):
            self.refresh_inventory_table()
