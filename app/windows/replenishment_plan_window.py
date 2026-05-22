from __future__ import annotations

from PySide6.QtCore import QDate, QRect, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDateEdit,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSplitter,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.services.replenishment_service import ReplenishmentService
from app.services.store_service import StoreService
from app.ui.task_runner import TaskRunner
from config.settings import REPORT_DIR


class ReplenishmentPlanWindow(QWidget):
    PREVIEW_COLUMNS = [
        "store",
        "report_group",
        "sku",
        "product_name",
        "lifecycle_tag",
        "final_daily_sales",
        "wfs_available_qty",
        "wfs_inbound_qty",
        "created_shipment_qty",
        "rounded_ship_qty",
        "suggested_action",
        "risk_reason",
    ]

    COLUMN_LABELS = {
        "store": "店铺",
        "report_group": "汇报分组",
        "sku": "SKU",
        "product_name": "产品名称",
        "lifecycle_tag": "生命周期",
        "final_daily_sales": "预测日销",
        "wfs_available_qty": "WFS可售",
        "wfs_inbound_qty": "WFS在途",
        "created_shipment_qty": "已建计划",
        "rounded_ship_qty": "建议发货",
        "suggested_action": "建议动作",
        "risk_reason": "风险原因",
    }

    def __init__(self):
        super().__init__()
        self.setWindowTitle("WFS备货计划")
        self.setWindowFlag(Qt.Window, True)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self._geometry_initialized = False

        self.store_service = StoreService()
        self.replenishment_service = ReplenishmentService()
        self.task_runner = TaskRunner(self)
        self.current_payload: dict | None = None
        self.current_rows: list[dict] = []

        self._build_ui()
        self._load_filter_options()
        self.setMinimumSize(980, 680)

    def _current_available_geometry(self) -> QRect:
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return QRect(80, 80, 1600, 900)
        return screen.availableGeometry()

    def _apply_initial_geometry(self):
        available = self._current_available_geometry()
        width = min(1600, max(980, int(available.width() * 0.82)))
        height = min(920, max(680, int(available.height() * 0.82)))
        left = available.left() + max(0, (available.width() - width) // 2)
        top = available.top() + max(0, (available.height() - height) // 2)
        self.setGeometry(left, top, width, height)
        self._geometry_initialized = True

    def ensure_visible_in_work_area(self):
        if self.isMaximized():
            return
        available = self._current_available_geometry()
        frame = self.frameGeometry()
        width = min(frame.width() or self.width() or 1400, available.width())
        height = min(frame.height() or self.height() or 860, available.height())
        left = min(max(frame.left(), available.left()), max(available.left(), available.right() - width + 1))
        top = min(max(frame.top(), available.top()), max(available.top(), available.bottom() - height + 1))
        self.setGeometry(left, top, width, height)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._geometry_initialized:
            self._apply_initial_geometry()
        self.ensure_visible_in_work_area()

    def _build_ui(self):
        main_layout = QVBoxLayout(self)

        filter_grid = QGridLayout()
        self.store_combo = QComboBox()
        self.store_combo.setMinimumWidth(220)
        self.brand_combo = QComboBox()
        self.brand_combo.setMinimumWidth(180)
        self.report_group_combo = QComboBox()
        self.report_group_combo.setMinimumWidth(220)
        self.start_date_input = QDateEdit()
        self.end_date_input = QDateEdit()
        for widget in (self.start_date_input, self.end_date_input):
            widget.setCalendarPopup(True)
            widget.setDisplayFormat("yyyy-MM-dd")
        today = QDate.currentDate()
        self.end_date_input.setDate(today)
        self.start_date_input.setDate(today.addDays(-39))

        self.cycle_input = QSpinBox()
        self.cycle_input.setRange(1, 365)
        self.cycle_input.setValue(60)
        self.cycle_input.setSuffix(" 天")

        self.btn_generate = QPushButton("生成备货计划")
        self.btn_export = QPushButton("导出Excel")
        self.btn_export.setEnabled(False)

        filter_grid.addWidget(QLabel("店铺"), 0, 0)
        filter_grid.addWidget(self.store_combo, 0, 1)
        filter_grid.addWidget(QLabel("品牌"), 0, 2)
        filter_grid.addWidget(self.brand_combo, 0, 3)
        filter_grid.addWidget(QLabel("汇报分组"), 0, 4)
        filter_grid.addWidget(self.report_group_combo, 0, 5)
        filter_grid.addWidget(QLabel("开始日期"), 1, 0)
        filter_grid.addWidget(self.start_date_input, 1, 1)
        filter_grid.addWidget(QLabel("结束日期"), 1, 2)
        filter_grid.addWidget(self.end_date_input, 1, 3)
        filter_grid.addWidget(QLabel("补货周期"), 1, 4)
        filter_grid.addWidget(self.cycle_input, 1, 5)
        filter_grid.addWidget(self.btn_generate, 0, 6)
        filter_grid.addWidget(self.btn_export, 1, 6)
        main_layout.addLayout(filter_grid)

        self.summary_label = QLabel("待生成")
        main_layout.addWidget(self.summary_label)

        content_layout = QHBoxLayout()
        main_layout.addLayout(content_layout, 1)

        self.result_table = QTableWidget()
        self.result_table.setColumnCount(len(self.PREVIEW_COLUMNS))
        self.result_table.setHorizontalHeaderLabels([self.COLUMN_LABELS.get(column, column) for column in self.PREVIEW_COLUMNS])
        self.result_table.setAlternatingRowColors(True)
        self.result_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.result_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.result_table.setWordWrap(False)
        header = self.result_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        for idx, width in {0: 150, 1: 170, 2: 140, 3: 260, 4: 110, 5: 90, 6: 95, 7: 95, 8: 95, 9: 95, 10: 130, 11: 360}.items():
            self.result_table.setColumnWidth(idx, width)
        content_layout.addWidget(self.result_table, 4)

        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_splitter = QSplitter(Qt.Vertical)
        right_splitter.setChildrenCollapsible(False)

        action_panel = QWidget()
        action_layout = QVBoxLayout(action_panel)
        action_layout.setContentsMargins(0, 0, 0, 0)
        action_layout.addWidget(QLabel("当前 SKU 建议动作"))
        self.action_text = QTextEdit()
        self.action_text.setReadOnly(True)
        action_layout.addWidget(self.action_text)
        right_splitter.addWidget(action_panel)

        risk_panel = QWidget()
        risk_layout = QVBoxLayout(risk_panel)
        risk_layout.setContentsMargins(0, 0, 0, 0)
        risk_layout.addWidget(QLabel("当前 SKU 风险原因"))
        self.risk_reason_text = QTextEdit()
        self.risk_reason_text.setReadOnly(True)
        risk_layout.addWidget(self.risk_reason_text)
        right_splitter.addWidget(risk_panel)

        summary_panel = QWidget()
        summary_layout = QVBoxLayout(summary_panel)
        summary_layout.setContentsMargins(0, 0, 0, 0)
        summary_layout.addWidget(QLabel("当前 SKU 关键库存/销量摘要"))
        self.summary_detail_text = QTextEdit()
        self.summary_detail_text.setReadOnly(True)
        summary_layout.addWidget(self.summary_detail_text)
        right_splitter.addWidget(summary_panel)

        right_splitter.setSizes([180, 260, 220])
        right_layout.addWidget(right_splitter)
        content_layout.addWidget(right_panel, 2)

        self.status_label = QLabel("就绪")
        main_layout.addWidget(self.status_label)

        self.btn_generate.clicked.connect(self.on_generate_plan)
        self.btn_export.clicked.connect(self.on_export_excel)
        self.result_table.itemSelectionChanged.connect(self._render_selected_row_detail)

    def _set_busy(self, busy: bool, message: str = ""):
        for widget in (
            self.store_combo,
            self.brand_combo,
            self.report_group_combo,
            self.start_date_input,
            self.end_date_input,
            self.cycle_input,
            self.btn_generate,
        ):
            widget.setEnabled(not busy)
        self.btn_export.setEnabled(bool(self.current_payload) and not busy)
        self.status_label.setText(message or ("处理中..." if busy else "就绪"))
        QApplication.processEvents()

    def _load_filter_options(self):
        options = self.replenishment_service.get_filter_options()

        self.store_combo.clear()
        self.store_combo.addItem("全部店铺", "")
        for store in self.store_service.get_store_list():
            self.store_combo.addItem(f"{store['store_name']} ({store['store_code']})", store["store_code"])

        self.brand_combo.clear()
        self.brand_combo.addItem("全部品牌", "")
        for brand in options.get("brands", []):
            self.brand_combo.addItem(brand, brand)

        self.report_group_combo.clear()
        self.report_group_combo.addItem("全部汇报分组", "")
        for group in options.get("report_groups", []):
            self.report_group_combo.addItem(group, group)

    def on_generate_plan(self):
        self._set_busy(True, "正在计算备货计划...")

        def task(_progress):
            return self.replenishment_service.build_plan(
                start_date=self.start_date_input.date().toPython(),
                end_date=self.end_date_input.date().toPython(),
                store_code=self.store_combo.currentData() or "",
                brand=self.brand_combo.currentData() or "",
                report_group=self.report_group_combo.currentData() or "",
                replenishment_cycle_days=self.cycle_input.value(),
            )

        def on_success(payload: dict):
            self.current_payload = payload
            self._render_payload(payload)

        def on_error(message: str):
            QMessageBox.critical(self, "生成失败", message)
            self.status_label.setText(message)

        self.task_runner.run(task, on_success=on_success, on_error=on_error, on_finished=lambda: self._set_busy(False, self.status_label.text()))

    def _render_payload(self, payload: dict):
        rows = payload.get("rows", []) or []
        self.current_rows = rows
        self.result_table.setRowCount(len(rows))
        for row_idx, row in enumerate(rows):
            for col_idx, column in enumerate(self.PREVIEW_COLUMNS):
                value = row.get(column, "")
                text = f"{value:.2f}" if isinstance(value, float) else str(value)
                self.result_table.setItem(row_idx, col_idx, QTableWidgetItem(text))

        if rows:
            self.result_table.selectRow(0)
            self._render_selected_row_detail()
        else:
            self.action_text.clear()
            self.risk_reason_text.clear()
            self.summary_detail_text.clear()

        self.summary_label.setText(
            f"SKU {len(rows)} 个 | 周期 {payload.get('replenishment_cycle_days')} 天 | 区间 {payload.get('start_date')} 至 {payload.get('end_date')}"
        )
        self.status_label.setText(f"已生成备货计划，共 {len(rows)} 个 SKU")

    def _render_selected_row_detail(self):
        if not self.current_rows:
            self.action_text.clear()
            self.risk_reason_text.clear()
            self.summary_detail_text.clear()
            return

        row_index = self.result_table.currentRow()
        if row_index < 0 or row_index >= len(self.current_rows):
            self.action_text.clear()
            self.risk_reason_text.clear()
            self.summary_detail_text.clear()
            return

        row = self.current_rows[row_index]
        self.action_text.setPlainText(
            "\n".join(
                [
                    f"SKU: {row.get('sku', '')}",
                    f"建议动作: {row.get('suggested_action', '')}",
                    f"分类模式: {row.get('relaxed_mode', '')}",
                    f"建议发货量: {row.get('rounded_ship_qty', 0)}",
                ]
            )
        )
        self.risk_reason_text.setPlainText(str(row.get("risk_reason", "") or ""))
        self.summary_detail_text.setPlainText(
            "\n".join(
                [
                    f"店铺: {row.get('store', '')}",
                    f"汇报分组: {row.get('report_group', '')}",
                    f"预测日销: {row.get('final_daily_sales', 0)}",
                    f"WFS可售: {row.get('wfs_available_qty', 0)}",
                    f"WFS在途: {row.get('wfs_inbound_qty', 0)}",
                    f"已建计划: {row.get('created_shipment_qty', 0)}",
                    f"当前可售覆盖天数: {row.get('wfs_available_coverage_days', 0)}",
                    f"综合覆盖天数: {row.get('total_coverage_days', 0)}",
                ]
            )
        )

    def on_export_excel(self):
        if not self.current_payload:
            QMessageBox.information(self, "提示", "请先生成备货计划。")
            return

        output_dir = QFileDialog.getExistingDirectory(self, "确认导出目录", str(REPORT_DIR))
        if not output_dir:
            return

        self._set_busy(True, "正在导出 Excel...")

        def task(_progress):
            return self.replenishment_service.export_plan_workbook(
                self.current_payload,
                output_dir=output_dir,
                report_date=self.end_date_input.date().toPython().strftime("%Y-%m-%d"),
                version=1,
            )

        def on_success(output_path: str):
            QMessageBox.information(self, "导出成功", f"备货计划已导出：\n{output_path}")
            self.status_label.setText(f"导出完成：{output_path}")

        def on_error(message: str):
            QMessageBox.critical(self, "导出失败", message)
            self.status_label.setText(message)

        self.task_runner.run(task, on_success=on_success, on_error=on_error, on_finished=lambda: self._set_busy(False, self.status_label.text()))
