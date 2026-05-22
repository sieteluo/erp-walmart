from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.services.sku_analysis_service import SkuAnalysisService
from app.ui.dashboard_widget import TrendChartWidget
from app.ui.display_name_map import field_label, group_label, label_options, text_label
from app.ui.table_controller import TableController
from app.ui.task_runner import TaskRunner
from app.utils.export_filename import build_spreadsheet_path
from config.settings import EXPORT_DIR


class FieldSelectorDialog(QDialog):
    def __init__(self, field_groups: list[dict], selected_fields: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle(text_label("select_table_fields"))
        self.resize(520, 620)
        self.checkboxes: dict[str, QCheckBox] = {}
        selected = set(selected_fields or [])

        layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        for group in field_groups:
            box = QGroupBox(group_label(str(group.get("group", ""))))
            box_layout = QGridLayout(box)
            for idx, (key, label) in enumerate(group.get("fields", [])):
                checkbox = QCheckBox(field_label(key, label))
                checkbox.setChecked(key in selected)
                self.checkboxes[key] = checkbox
                box_layout.addWidget(checkbox, idx // 2, idx % 2)
            body_layout.addWidget(box)
        body_layout.addStretch()
        scroll.setWidget(body)
        layout.addWidget(scroll)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def selected_fields(self) -> list[str]:
        return [key for key, checkbox in self.checkboxes.items() if checkbox.isChecked()]


class SkuAnalysisWindow(QWidget):
    FIXED_METRICS = [
        ("orders", field_label("orders"), "int"),
        ("units", field_label("units"), "number"),
        ("gmv", field_label("gmv"), "money"),
        ("ad_spend", field_label("ad_spend"), "money"),
        ("ad_dependency_rate", field_label("ad_dependency_rate"), "percent"),
        ("tacos", field_label("tacos"), "percent"),
        ("current_available_inventory", field_label("current_available_inventory"), "number"),
    ]
    DEFAULT_CUSTOM = [
        "daily_sales_7d",
        "daily_sales_14d",
        "profit",
        "total_inbound_inventory",
        "available_days",
        "risk_level",
    ]
    DEFAULT_CHARTS = ["gmv", "current_available_inventory"]
    DEFAULT_FIELDS = [
        "date",
        "sku",
        "item_id",
        "product_name",
        "orders",
        "units",
        "gmv",
        "ad_spend",
        "ad_sales",
        "ad_dependency_rate",
        "ad_sales_ratio",
        "tacos",
        "current_available_inventory",
        "total_inbound_inventory",
        "available_days",
        "inventory_turnover_days",
        "arrival_gap",
        "risk_level",
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.service = SkuAnalysisService()
        self.table_controller = TableController(page_size=1000)
        self.metric_options: list[dict] = []
        self.chart_options: list[dict] = []
        self.field_groups: list[dict] = []
        self.selected_fields = list(self.DEFAULT_FIELDS)
        self.summary: dict = {}
        self.table_rows: list[dict] = []
        self.task_runner = TaskRunner(self)
        self.fixed_labels: dict[str, QLabel] = {}
        self.custom_selectors: list[QComboBox] = []
        self.custom_labels: list[QLabel] = []
        self.chart_selectors: list[QComboBox] = []
        self.chart_widgets: list[TrendChartWidget] = []
        self._loaded_once = False
        self._loading_payload = False
        self._loading_charts = False
        self._build_ui()

    def load_data(self) -> None:
        self.load_payload_async(refresh_skus=not self._loaded_once)
        self._loaded_once = True

    @staticmethod
    def _safe_float(value) -> float:
        try:
            if value in ("", None):
                return 0.0
            return float(value)
        except Exception:
            return 0.0

    def _format_value(self, value, value_type: str = "number") -> str:
        if value in (None, ""):
            return "-"
        if value_type == "int":
            return str(int(self._safe_float(value)))
        if value_type == "money":
            return f"${self._safe_float(value):,.2f}"
        if value_type == "percent":
            return f"{self._safe_float(value):.2%}"
        if value_type == "number":
            return f"{self._safe_float(value):,.2f}"
        return str(value)

    def _metric_type(self, key: str) -> str:
        for option in self.metric_options:
            if option.get("key") == key:
                return str(option.get("type", "number"))
        return "text"

    def _chart_option(self, key: str) -> dict:
        for option in self.chart_options:
            if option.get("key") == key:
                return dict(option)
        return {"key": key, "label": field_label(key, key or "图表"), "type": "number", "color": "#0ea5e9"}

    def _field_label(self, key: str) -> str:
        for group in self.field_groups:
            for field_key, label in group.get("fields", []):
                if field_key == key:
                    return label
        return field_label(key, key)

    def _build_card(self, label: str) -> tuple[QFrame, QLabel]:
        card = QFrame()
        card.setFixedHeight(66)
        card.setStyleSheet(
            "QFrame { background: #ffffff; border: 1px solid #c7dff1; border-radius: 10px; }"
            "QLabel { background: transparent; border: 0; }"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(2)
        title = QLabel(label)
        title.setStyleSheet("color: #475569; font-size: 12px;")
        value = QLabel("-")
        value.setStyleSheet("color: #0f172a; font-size: 17px; font-weight: 700;")
        layout.addWidget(title)
        layout.addWidget(value)
        return card, value

    def _build_custom_card(self) -> tuple[QFrame, QComboBox, QLabel]:
        card = QFrame()
        card.setFixedHeight(74)
        card.setStyleSheet(
            "QFrame { background: #ffffff; border: 1px solid #c7dff1; border-radius: 10px; }"
            "QLabel, QComboBox { background: transparent; }"
        )
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(2)
        selector = QComboBox()
        value = QLabel("-")
        value.setStyleSheet("color: #0f172a; font-size: 17px; font-weight: 700;")
        layout.addWidget(selector)
        layout.addWidget(value)
        selector.currentIndexChanged.connect(self.refresh_custom_metrics)
        return card, selector, value

    def _build_chart_slot(self) -> tuple[QFrame, QComboBox, TrendChartWidget]:
        frame = QFrame()
        frame.setStyleSheet(
            "QFrame { background: #ffffff; border: 1px solid #c7dff1; border-radius: 10px; }"
            "QComboBox { background: #ffffff; }"
        )
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(4)
        selector = QComboBox()
        chart = TrendChartWidget("图表（最近14天）", "gmv", "#16a34a")
        chart.setMinimumHeight(220)
        layout.addWidget(selector)
        layout.addWidget(chart, 1)
        selector.currentIndexChanged.connect(self.refresh_charts_async)
        return frame, selector, chart

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        scroll.setWidget(body)
        outer.addWidget(scroll)

        layout = QVBoxLayout(body)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        filters = QHBoxLayout()
        filters.setSpacing(8)
        title = QLabel(text_label("sku_analysis"))
        title.setStyleSheet("font-size: 18px; font-weight: 700;")
        self.sku_combo = QComboBox()
        self.sku_combo.setEditable(True)
        self.sku_combo.setMinimumWidth(360)
        self.days_combo = QComboBox()
        for days in (7, 30, 90):
            self.days_combo.addItem(f"{days}D", days)
        self.days_combo.setCurrentIndex(1)
        self.btn_refresh = QPushButton(text_label("refresh"))
        self.btn_fields = QPushButton(text_label("fields"))
        self.btn_export = QPushButton(text_label("export_current_table"))
        self.status_label = QLabel(text_label("ready"))
        filters.addWidget(title)
        filters.addStretch()
        filters.addWidget(QLabel("SKU："))
        filters.addWidget(self.sku_combo)
        filters.addWidget(QLabel(f"{text_label('range')}："))
        filters.addWidget(self.days_combo)
        filters.addWidget(self.btn_refresh)
        filters.addWidget(self.btn_fields)
        filters.addWidget(self.btn_export)
        filters.addWidget(self.status_label)
        layout.addLayout(filters)

        cards = QGridLayout()
        cards.setHorizontalSpacing(8)
        cards.setVerticalSpacing(8)
        for idx, (key, label, _type) in enumerate(self.FIXED_METRICS):
            card, value = self._build_card(label)
            self.fixed_labels[key] = value
            cards.addWidget(card, idx // 6, idx % 6)
        for idx in range(6):
            card, selector, value = self._build_custom_card()
            self.custom_selectors.append(selector)
            self.custom_labels.append(value)
            cards.addWidget(card, 1, idx)
        layout.addLayout(cards)

        charts = QGridLayout()
        charts.setHorizontalSpacing(8)
        for idx in range(2):
            frame, selector, chart = self._build_chart_slot()
            self.chart_selectors.append(selector)
            self.chart_widgets.append(chart)
            charts.addWidget(frame, 0, idx)
        layout.addLayout(charts)

        self.table = QTableWidget()
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().sectionClicked.connect(self.on_table_header_clicked)
        layout.addWidget(self.table)

        self.btn_refresh.clicked.connect(lambda: self.load_payload_async(refresh_skus=False))
        self.days_combo.currentIndexChanged.connect(lambda: self.load_payload_async(refresh_skus=False))
        self.sku_combo.currentIndexChanged.connect(lambda: self.load_payload_async(refresh_skus=False))
        self.sku_combo.lineEdit().returnPressed.connect(lambda: self.load_payload_async(refresh_skus=False))
        self.btn_fields.clicked.connect(self.open_field_selector)
        self.btn_export.clicked.connect(self.export_current_table)

    def load_payload_async(self, refresh_skus: bool = False) -> None:
        if self._loading_payload:
            return
        self._loading_payload = True
        self.status_label.setText("正在加载 SKU 分析...")

        def task():
            return self.service.get_sku_analysis_payload(self._current_sku_scope(), self._current_days())

        def on_success(payload):
            if refresh_skus:
                self._set_sku_options(payload.get("sku_options", []))
            self._set_metric_options(payload.get("metric_options", []))
            self._set_chart_options(payload.get("chart_options", []))
            self.field_groups = list(payload.get("field_groups", []))
            self.summary = dict(payload.get("summary", {}))
            self.table_rows = list(payload.get("table_rows", []))
            self.refresh_fixed_metrics()
            self.refresh_custom_metrics()
            self.refresh_table()
            error = payload.get("error", "")
            self.status_label.setText(f"错误：{error}" if error else f"行数：{len(self.table_rows)}")
            self.refresh_charts_async()

        def on_error(message: str):
            self.summary = {}
            self.table_rows = []
            self.refresh_fixed_metrics()
            self.refresh_custom_metrics()
            for chart in self.chart_widgets:
                chart.set_rows([])
            self.refresh_table()
            self.status_label.setText(f"加载失败：{message}")

        def on_finished():
            self._loading_payload = False

        self.task_runner.run(task, on_success=on_success, on_error=on_error, on_finished=on_finished)

    def refresh_charts_async(self, *_args) -> None:
        if self._loading_charts:
            return
        self._loading_charts = True
        chart_keys = []
        for selector, chart in zip(self.chart_selectors, self.chart_widgets):
            key = str(selector.currentData() or "")
            option = self._chart_option(key)
            chart.configure(
                f"{option.get('label', key)}（最近 {self._current_days()} 天）",
                key,
                str(option.get("color", "#0ea5e9")),
                str(option.get("type", "number")),
            )
            chart_keys.append(key)

        def task():
            return {
                key: self.service.get_chart_series(key, self._current_sku_scope(), self._current_days())
                for key in chart_keys
            }

        def on_success(series_map):
            for selector, chart in zip(self.chart_selectors, self.chart_widgets):
                key = str(selector.currentData() or "")
                chart.set_rows(series_map.get(key, []))

        def on_error(message: str):
            self.status_label.setText(f"图表加载失败：{message}")

        def on_finished():
            self._loading_charts = False

        self.task_runner.run(task, on_success=on_success, on_error=on_error, on_finished=on_finished)

    def _current_sku_scope(self) -> str:
        text = self.sku_combo.currentText().strip()
        index = self.sku_combo.currentIndex()
        if index >= 0 and text == self.sku_combo.itemText(index):
            data = self.sku_combo.itemData(index)
            if data:
                return str(data)
        return text or self.service.ALL_SKU

    def _current_days(self) -> int:
        return int(self.days_combo.currentData() or 14)

    def _set_sku_options(self, options: list[dict]) -> None:
        current = self._current_sku_scope()
        self.sku_combo.blockSignals(True)
        self.sku_combo.clear()
        for option in options:
            self.sku_combo.addItem(str(option.get("label", "")), str(option.get("value", "")))
        index = self.sku_combo.findData(current)
        self.sku_combo.setCurrentIndex(index if index >= 0 else 0)
        self.sku_combo.blockSignals(False)

    def _set_metric_options(self, options: list[dict]) -> None:
        self.metric_options = label_options(list(options or []))
        for idx, selector in enumerate(self.custom_selectors):
            current = selector.currentData() or self.DEFAULT_CUSTOM[idx]
            selector.blockSignals(True)
            selector.clear()
            for option in self.metric_options:
                selector.addItem(str(option.get("label", "")), str(option.get("key", "")))
            selected_index = selector.findData(current)
            selector.setCurrentIndex(selected_index if selected_index >= 0 else min(idx, max(0, selector.count() - 1)))
            selector.blockSignals(False)

    def _set_chart_options(self, options: list[dict]) -> None:
        self.chart_options = label_options(list(options or []))
        for idx, selector in enumerate(self.chart_selectors):
            current = selector.currentData() or self.DEFAULT_CHARTS[idx]
            selector.blockSignals(True)
            selector.clear()
            for option in self.chart_options:
                selector.addItem(str(option.get("label", "")), str(option.get("key", "")))
            selected_index = selector.findData(current)
            selector.setCurrentIndex(selected_index if selected_index >= 0 else min(idx, max(0, selector.count() - 1)))
            selector.blockSignals(False)

    def load_payload(self, refresh_skus: bool = False) -> None:
        try:
            payload = self.service.get_sku_analysis_payload(self._current_sku_scope(), self._current_days())
            if refresh_skus:
                self._set_sku_options(payload.get("sku_options", []))
            self._set_metric_options(payload.get("metric_options", []))
            self._set_chart_options(payload.get("chart_options", []))
            self.field_groups = list(payload.get("field_groups", []))
            self.summary = dict(payload.get("summary", {}))
            self.table_rows = list(payload.get("table_rows", []))
            self.refresh_fixed_metrics()
            self.refresh_custom_metrics()
            self.refresh_charts()
            self.refresh_table()
            error = payload.get("error", "")
            self.status_label.setText(f"错误：{error}" if error else f"行数：{len(self.table_rows)}")
        except Exception as exc:
            self.summary = {}
            self.table_rows = []
            self.refresh_fixed_metrics()
            self.refresh_custom_metrics()
            for chart in self.chart_widgets:
                chart.set_rows([])
            self.refresh_table()
            self.status_label.setText(f"加载失败：{exc}")

    def refresh_fixed_metrics(self) -> None:
        for key, _label, value_type in self.FIXED_METRICS:
            self.fixed_labels[key].setText(self._format_value(self.summary.get(key), value_type))

    def refresh_custom_metrics(self) -> None:
        for selector, label in zip(self.custom_selectors, self.custom_labels):
            key = str(selector.currentData() or "")
            label.setText(self._format_value(self.summary.get(key), self._metric_type(key)))

    def refresh_charts(self) -> None:
        for selector, chart in zip(self.chart_selectors, self.chart_widgets):
            key = str(selector.currentData() or "")
            option = self._chart_option(key)
            chart.configure(
                f"{option.get('label', key)}（最近{self._current_days()}天）",
                key,
                str(option.get("color", "#0ea5e9")),
                str(option.get("type", "number")),
            )
            chart.set_rows(self.service.get_chart_series(key, self._current_sku_scope(), self._current_days()))

    def _cell_value(self, row: dict, col_idx: int):
        if col_idx >= len(self.selected_fields):
            return ""
        value = row.get(self.selected_fields[col_idx])
        return "-" if value in (None, "") else value

    def _sort_value(self, row: dict, col_idx: int):
        value = self._cell_value(row, col_idx)
        key = self.selected_fields[col_idx] if col_idx < len(self.selected_fields) else ""
        value_type = self._metric_type(key)
        if value_type in {"money", "number", "percent", "int"}:
            return self._safe_float(0 if value == "-" else value)
        return str(value).lower()

    def refresh_table(self) -> None:
        rows = self.table_controller.apply(
            list(self.table_rows),
            match_filter=lambda _row, _col, _filter: True,
            sort_value=self._sort_value,
        )
        self.table.setColumnCount(len(self.selected_fields))
        self.table.setHorizontalHeaderLabels([self._field_label(field) for field in self.selected_fields])
        self.table.setRowCount(len(rows))
        for row_idx, row in enumerate(rows):
            for col_idx, field in enumerate(self.selected_fields):
                value_type = self._metric_type(field)
                value = row.get(field)
                text = self._format_value(value, value_type)
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter if value_type == "text" else Qt.AlignCenter)
                self.table.setItem(row_idx, col_idx, item)
        self.table.resizeColumnsToContents()

    def on_table_header_clicked(self, logical_index: int) -> None:
        self.table_controller.set_sort(logical_index)
        self.refresh_table()

    def open_field_selector(self) -> None:
        dialog = FieldSelectorDialog(self.field_groups, self.selected_fields, self)
        if dialog.exec() != QDialog.Accepted:
            return
        fields = dialog.selected_fields()
        if not fields:
            QMessageBox.warning(self, "字段选择", "请至少选择一个字段。")
            return
        self.selected_fields = fields
        self.table_controller.reset_view_state()
        self.refresh_table()

    def export_current_table(self) -> None:
        if not self.table_rows:
            QMessageBox.information(self, "导出", "当前没有可导出的数据。")
            return
        sku_count = len({str(row.get("sku", "")).strip() for row in self.table_rows if str(row.get("sku", "")).strip()})
        default_path = str(build_spreadsheet_path(EXPORT_DIR, "sku_analysis", datetime.now(), sku_count))
        output_path, _ = QFileDialog.getSaveFileName(self, "导出SKU分析", default_path, "Excel Files (*.xlsx)")
        if not output_path:
            return
        try:
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            rows = [
                {self._field_label(field): self._format_value(row.get(field), self._metric_type(field)) for field in self.selected_fields}
                for row in self.table_rows
            ]
            pd.DataFrame(rows).to_excel(output_path, index=False)
            QMessageBox.information(self, "导出成功", f"已导出：{output_path}")
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", str(exc))
