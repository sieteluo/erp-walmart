from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QPointF, QTimer, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.services.alert_service import AlertService
from app.services.dashboard_service import DashboardService
from app.services.backend_sync_service import BackendSyncService
from app.ui.display_name_map import field_label, label_options, text_label
from app.ui.table_controller import TableController
from app.ui.task_runner import TaskRunner


class TrendChartWidget(QWidget):
    def __init__(self, title: str, value_key: str, color: str, value_type: str = "number", parent=None):
        super().__init__(parent)
        self.title = title
        self.value_key = value_key
        self.color = QColor(color)
        self.value_type = value_type
        self.rows: list[dict] = []
        self.setMinimumHeight(240)

    def set_rows(self, rows: list[dict]) -> None:
        self.rows = list(rows or [])
        self.update()

    def configure(self, title: str, value_key: str, color: str, value_type: str = "number") -> None:
        self.title = title
        self.value_key = value_key
        self.color = QColor(color)
        self.value_type = value_type
        self.update()

    @staticmethod
    def _safe_float(value) -> float:
        try:
            return float(value or 0)
        except Exception:
            return 0.0

    def _format_axis_value(self, value: float) -> str:
        if self.value_type == "percent":
            return f"{value:.1%}"
        return f"{value:,.0f}"

    def _format_data_label(self, value: float) -> str:
        if self.value_type == "percent":
            return f"{value:.1%}"
        if abs(value) >= 1000:
            return f"{value:,.0f}"
        return f"{value:.2f}".rstrip("0").rstrip(".")

    def _x_axis_label_indexes(self) -> list[int]:
        """Keep long-range chart labels readable when a caller still provides daily rows."""
        if not self.rows:
            return []
        row_count = len(self.rows)
        if row_count < 45:
            return list(range(row_count))

        indexes: list[int] = []
        for index, row in enumerate(self.rows):
            date_text = str(row.get("date", "") or "")
            try:
                day = datetime.strptime(date_text[:10], "%Y-%m-%d")
            except Exception:
                day = None
            if day is not None and day.weekday() == 0:
                indexes.append(index)

        if not indexes:
            indexes = list(range(0, row_count, 7))
        if 0 not in indexes:
            indexes.insert(0, 0)
        if row_count - 1 not in indexes:
            indexes.append(row_count - 1)
        return sorted(set(indexes))

    def _row_date(self, index: int) -> datetime | None:
        if index < 0 or index >= len(self.rows):
            return None
        date_text = str((self.rows[index] or {}).get("date", "") or "").strip()
        if not date_text:
            return None
        for raw_value in (date_text[:19], date_text[:10]):
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
                try:
                    return datetime.strptime(raw_value, fmt)
                except Exception:
                    continue
        return None

    def _is_sunday_index(self, index: int) -> bool:
        day = self._row_date(index)
        return bool(day is not None and day.weekday() == 6)

    def _draw_axes(self, painter: QPainter, plot, max_value: float) -> None:
        painter.setPen(QPen(QColor("#d7e8f7"), 1))
        painter.drawLine(plot.bottomLeft(), plot.bottomRight())
        painter.drawLine(plot.bottomLeft(), plot.topLeft())

        painter.setPen(QColor("#64748b"))
        tick_count = 4
        for tick in range(tick_count + 1):
            ratio = tick / tick_count
            y = plot.bottom() - ratio * plot.height()
            value = max_value * ratio
            painter.drawLine(plot.left() - 4, int(y), plot.left(), int(y))
            painter.drawText(4, int(y) + 4, self._format_axis_value(value))

        if not self.rows:
            return
        labels = [str(row.get("date", "") or "")[5:] for row in self.rows]
        label_indexes = self._x_axis_label_indexes()
        if not labels or not label_indexes:
            return
        count = max(1, len(labels) - 1)
        axis_labels = [labels[index] for index in label_indexes if index < len(labels)]
        max_label_width = max(painter.fontMetrics().horizontalAdvance(label) for label in axis_labels)
        slot_width = plot.width() / max(1, len(axis_labels))
        rotate_labels = max_label_width + 8 > slot_width
        for index in label_indexes:
            if index >= len(labels):
                continue
            label = labels[index]
            x = plot.left() + plot.width() * index / count
            painter.save()
            font = painter.font()
            font.setBold(self._is_sunday_index(index))
            painter.setFont(font)
            if rotate_labels:
                painter.translate(int(x) + 4, plot.bottom() + 52)
                painter.rotate(-90)
                painter.drawText(0, 0, label)
            else:
                text_width = painter.fontMetrics().horizontalAdvance(label)
                painter.drawText(int(x - text_width / 2), self.height() - 8, label)
            painter.restore()

    def _build_points(self, values: list[float], plot, max_value: float) -> list[QPointF]:
        if not values or max_value <= 0:
            return []
        points = []
        count = max(1, len(values) - 1)
        for index, value in enumerate(values):
            x = plot.left() + plot.width() * index / count
            y = plot.bottom() - (value / max_value) * plot.height()
            points.append(QPointF(x, y))
        return points

    def _draw_main_line(self, painter: QPainter, points: list[QPointF]) -> None:
        painter.setPen(QPen(self.color, 2))
        for left, right in zip(points, points[1:]):
            painter.drawLine(left, right)
        painter.setBrush(self.color)
        painter.setPen(Qt.NoPen)
        for point in points:
            painter.drawEllipse(point, 3, 3)

    def _draw_sunday_guides(self, painter: QPainter, plot) -> None:
        if not self.rows:
            return
        count = max(1, len(self.rows) - 1)
        painter.save()
        painter.setPen(QPen(QColor("#f59e0b"), 1, Qt.DashLine))
        for index in range(len(self.rows)):
            if not self._is_sunday_index(index):
                continue
            x = plot.left() + plot.width() * index / count
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        painter.restore()

    def _draw_data_labels(self, painter: QPainter, points: list[QPointF], values: list[float]) -> None:
        painter.setPen(QColor("#334155"))
        for index, (point, value) in enumerate(zip(points, values)):
            label = self._format_data_label(value)
            painter.save()
            font = painter.font()
            font.setBold(self._is_sunday_index(index))
            painter.setFont(font)
            text_width = painter.fontMetrics().horizontalAdvance(label)
            x = int(point.x() - text_width / 2)
            y = int(point.y() - 8)
            painter.drawText(x, y, label)
            painter.restore()

    def _draw_trend_line(self, painter: QPainter, values: list[float], plot, max_value: float) -> None:
        if len(values) < 2 or max_value <= 0:
            return
        n = len(values)
        x_values = list(range(n))
        x_mean = sum(x_values) / n
        y_mean = sum(values) / n
        denominator = sum((x - x_mean) ** 2 for x in x_values)
        if denominator == 0:
            return
        slope = sum((x - x_mean) * (y - y_mean) for x, y in zip(x_values, values)) / denominator
        intercept = y_mean - slope * x_mean
        start_value = max(0.0, intercept)
        end_value = max(0.0, intercept + slope * (n - 1))
        count = max(1, n - 1)
        start = QPointF(plot.left(), plot.bottom() - (start_value / max_value) * plot.height())
        end = QPointF(plot.left() + plot.width() * (n - 1) / count, plot.bottom() - (end_value / max_value) * plot.height())
        trend_pen = QPen(QColor("#64748b"), 2, Qt.DashLine)
        painter.setPen(trend_pen)
        painter.drawLine(start, end)

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor("#ffffff"))
        painter.setPen(QColor("#334155"))
        painter.drawText(12, 16, self.title)

        plot = self.rect().adjusted(58, 32, -24, -70)

        if not self.rows:
            self._draw_axes(painter, plot, 1)
            painter.drawText(plot, Qt.AlignCenter, text_label("no_data"))
            return

        values = [self._safe_float(row.get(self.value_key)) for row in self.rows]
        max_value = max(values) if values else 0
        if max_value <= 0:
            self._draw_axes(painter, plot, 1)
            painter.drawText(plot, Qt.AlignCenter, text_label("no_data"))
            return

        max_value *= 1.15
        points = self._build_points(values, plot, max_value)
        self._draw_axes(painter, plot, max_value)
        self._draw_sunday_guides(painter, plot)
        self._draw_trend_line(painter, values, plot, max_value)
        self._draw_main_line(painter, points)
        self._draw_data_labels(painter, points, values)


class DashboardWidget(QWidget):
    ALERT_COLUMNS = [
        ("severity", "级别"),
        ("category", "分类"),
        ("title", "预警项"),
        ("signal", "异常信号"),
        ("action", "建议动作"),
    ]
    TABLE_COLUMNS = [
        ("store", field_label("store")),
        ("today_orders", field_label("today_orders")),
        ("week_orders", field_label("week_orders")),
        ("today_gmv", field_label("today_gmv")),
        ("yesterday_gmv", field_label("yesterday_gmv")),
        ("week_gmv", field_label("week_gmv")),
        ("week_ad_spend", field_label("week_ad_spend")),
        ("week_ad_sales", field_label("week_ad_sales")),
        ("week_ad_dependency_rate", field_label("week_ad_dependency_rate")),
        ("week_tacos", field_label("week_tacos")),
        ("current_available_inventory", field_label("current_available_inventory")),
        ("reserved_inventory", field_label("reserved_units")),
        ("walmart_inbound_inventory", field_label("walmart_inbound_inventory")),
        ("local_inventory", field_label("local_inventory")),
        ("overseas_warehouse_inventory", field_label("overseas_warehouse_inventory")),
        ("first_leg_inbound_inventory", field_label("first_leg_inbound_inventory")),
        ("total_inbound_inventory", field_label("total_inbound_inventory")),
        ("high_stock_sku_count", field_label("high_stock_sku_count")),
        ("moving_sku_count", field_label("moving_sku_count")),
        ("no_movement_with_stock_sku_count", field_label("no_movement_with_stock_sku_count")),
        ("low_listing_quality_sku_count", field_label("low_listing_quality_sku_count")),
        ("low_profit_sku_count", field_label("low_profit_sku_count")),
        ("last_updated_time", field_label("last_updated_time")),
    ]
    DAILY_COLUMNS = [
        ("date", field_label("date")),
        ("orders", field_label("orders")),
        ("units", field_label("units")),
        ("gmv", field_label("gmv")),
        ("aov", field_label("aov")),
        ("customer_unit_price", field_label("customer_unit_price")),
        ("ad_spend", field_label("ad_spend")),
        ("ad_sales", field_label("ad_sales")),
        ("ad_dependency_rate", field_label("ad_dependency_rate")),
        ("tacos", field_label("tacos")),
        ("moving_sku_count", field_label("moving_sku_count")),
        ("moving_rate", field_label("moving_rate")),
        ("oos_risk_sku_count", field_label("oos_risk_sku_count")),
        ("high_stock_sku_count", field_label("high_stock_sku_count")),
    ]
    FIXED_METRICS = [
        ("today_orders", field_label("today_orders"), "int"),
        ("week_orders", field_label("week_orders"), "int"),
        ("today_gmv", field_label("today_gmv"), "money"),
        ("yesterday_gmv", field_label("yesterday_gmv"), "money"),
        ("week_gmv", field_label("week_gmv"), "money"),
        ("week_ad_spend", field_label("week_ad_spend"), "money"),
        ("week_ad_sales", field_label("week_ad_sales"), "money"),
        ("week_ad_dependency_rate", field_label("week_ad_dependency_rate"), "percent"),
        ("week_tacos", field_label("week_tacos"), "percent"),
        ("current_available_inventory", field_label("current_available_inventory"), "number"),
        ("sku_movement_rate", field_label("sku_movement_rate"), "percent"),
    ]
    DEFAULT_CUSTOM = [
        "week_profit",
        "total_inbound_inventory",
        "moving_sku_count_14d",
        "low_profit_sku_count",
        "sku_count",
    ]
    DEFAULT_CHARTS = ["gmv", "orders"]
    FIXED_METRIC_KEYS = {key for key, _label, _type in FIXED_METRICS}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.dashboard_service = DashboardService()
        self.alert_service = AlertService()
        self.backend_sync_service = BackendSyncService()
        self.task_runner = TaskRunner(self)
        self.table_controller = TableController(page_size=500)
        self.daily_table_controller = TableController(page_size=500)
        self.summary: dict = {}
        self.table_rows: list[dict] = []
        self.daily_rows: list[dict] = []
        self.alert_rows: list[dict] = []
        self.alert_summary: dict = {}
        self.metric_options: list[dict] = []
        self.chart_options: list[dict] = []
        self.fixed_value_labels: dict[str, QLabel] = {}
        self.custom_selectors: list[QComboBox] = []
        self.custom_value_labels: list[QLabel] = []
        self.chart_selectors: list[QComboBox] = []
        self.chart_widgets: list[TrendChartWidget] = []
        self._loading_dashboard = False
        self._loading_dashboard_details = False
        self._sync_running = False
        self._initial_sync_started = False
        self._sync_status_base = ""
        self._sync_status_tick = 0
        self._sync_status_timer = QTimer(self)
        self._sync_status_timer.setInterval(350)
        self._sync_status_timer.timeout.connect(self._advance_sync_status)
        self._build_ui()
        self._show_loading_placeholders()
        QTimer.singleShot(0, self.start_initial_load)

    @staticmethod
    def _safe_float(value) -> float:
        try:
            return float(value or 0)
        except Exception:
            return 0.0

    @staticmethod
    def _local_datetime_text() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def _format_value(self, value, value_type: str = "number") -> str:
        if value in (None, ""):
            return "-"
        if value_type == "int":
            return str(int(self._safe_float(value)))
        if value_type == "money":
            return f"${self._safe_float(value):,.2f}"
        if value_type == "percent":
            return f"{self._safe_float(value):.2%}" if value is not None else "-"
        if value_type == "number":
            return f"{self._safe_float(value):,.2f}"
        return str(value)

    def _metric_type(self, key: str) -> str:
        for option in self.metric_options:
            if option.get("key") == key:
                return str(option.get("type", "number"))
        return "number"

    def _metric_label(self, key: str) -> str:
        for option in self.metric_options:
            if option.get("key") == key:
                return str(option.get("label", key))
        return field_label(key, key)

    def _chart_option(self, key: str) -> dict:
        for option in self.chart_options:
            if option.get("key") == key:
                return dict(option)
        return {"key": key, "label": key or "Chart", "type": "number", "color": "#0ea5e9"}

    def _build_card(self, label: str) -> tuple[QFrame, QLabel]:
        card = QFrame()
        card.setFixedHeight(64)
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
        selector.setMinimumWidth(180)
        chart = TrendChartWidget("Chart (Last 14 Days)", "gmv", "#16a34a")
        chart.setMinimumHeight(220)
        layout.addWidget(selector)
        layout.addWidget(chart, 1)
        selector.currentIndexChanged.connect(self.refresh_charts)
        return frame, selector, chart

    def _alert_severity_text(self, value: str) -> str:
        mapping = {"high": "高", "medium": "中", "low": "低"}
        return mapping.get(str(value or "").strip().lower(), str(value or ""))

    def _alert_category_text(self, value: str) -> str:
        mapping = {
            "sales": "销售",
            "ads": "广告",
            "inventory": "库存",
            "fulfillment": "履约",
            "orders": "订单",
        }
        return mapping.get(str(value or "").strip().lower(), str(value or ""))

    def _build_ui(self) -> None:
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(8, 8, 8, 8)
        outer_layout.setSpacing(6)
        layout = outer_layout
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel(text_label("dashboard"))
        title.setStyleSheet("font-size: 18px; font-weight: 700;")
        self.store_selector = QComboBox()
        self.store_selector.setMinimumWidth(260)
        self.btn_refresh = QPushButton(text_label("refresh_dashboard"))
        self.btn_sync_backend = QPushButton(text_label("sync_backend_data"))
        self.status_label = QLabel(text_label("ready"))
        self.last_sync_label = QLabel("最后同步：-")
        header.addWidget(title)
        header.addStretch()
        header.addWidget(QLabel(f"{text_label('store_scope')}："))
        header.addWidget(self.store_selector)
        header.addWidget(self.btn_sync_backend)
        header.addWidget(self.btn_refresh)
        header.addWidget(self.last_sync_label)
        header.addWidget(self.status_label)
        layout.addLayout(header)

        cards = QGridLayout()
        cards.setHorizontalSpacing(8)
        cards.setVerticalSpacing(8)
        for idx, (key, label, _type) in enumerate(self.FIXED_METRICS):
            card, value = self._build_card(label)
            self.fixed_value_labels[key] = value
            cards.addWidget(card, idx // 5, idx % 5)
        for idx in range(5):
            card, selector, value = self._build_custom_card()
            self.custom_selectors.append(selector)
            self.custom_value_labels.append(value)
            cards.addWidget(card, 2, idx)
        layout.addLayout(cards)

        charts = QGridLayout()
        charts.setHorizontalSpacing(8)
        charts.setVerticalSpacing(8)
        for idx in range(2):
            frame, selector, chart = self._build_chart_slot()
            self.chart_selectors.append(selector)
            self.chart_widgets.append(chart)
            charts.addWidget(frame, 0, idx)
        layout.addLayout(charts)

        table_splitter = QSplitter(Qt.Vertical)
        table_splitter.setChildrenCollapsible(False)
        table_splitter.setMinimumHeight(360)

        summary_section = QWidget()
        summary_layout = QVBoxLayout(summary_section)
        summary_layout.setContentsMargins(0, 0, 0, 0)
        summary_layout.setSpacing(4)
        self.table_summary_label = QLabel(f"{text_label('current_scope_summary')}：-")
        self.table_summary_label.setStyleSheet("color: #334155; font-weight: 600;")
        summary_layout.addWidget(self.table_summary_label)
        self.table = QTableWidget()
        self.table.setColumnCount(len(self.TABLE_COLUMNS))
        self.table.setHorizontalHeaderLabels([label for _key, label in self.TABLE_COLUMNS])
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumHeight(90)
        self.table.horizontalHeader().sectionClicked.connect(self.on_table_header_clicked)
        summary_layout.addWidget(self.table)
        table_splitter.addWidget(summary_section)

        daily_section = QWidget()
        daily_layout = QVBoxLayout(daily_section)
        daily_layout.setContentsMargins(0, 0, 0, 0)
        daily_layout.setSpacing(4)
        self.daily_summary_label = QLabel(f"{text_label('daily_metrics_table')}（最近14天）")
        self.daily_summary_label.setStyleSheet("color: #334155; font-weight: 600;")
        daily_layout.addWidget(self.daily_summary_label)
        self.daily_table = QTableWidget()
        self.daily_table.setColumnCount(len(self.DAILY_COLUMNS))
        self.daily_table.setHorizontalHeaderLabels([label for _key, label in self.DAILY_COLUMNS])
        self.daily_table.setAlternatingRowColors(True)
        self.daily_table.setMinimumHeight(140)
        self.daily_table.horizontalHeader().sectionClicked.connect(self.on_daily_table_header_clicked)
        daily_layout.addWidget(self.daily_table)
        table_splitter.addWidget(daily_section)
        table_splitter.setSizes([140, 320])
        layout.addWidget(table_splitter, 1)

        alert_section = QWidget()
        alert_layout = QVBoxLayout(alert_section)
        alert_layout.setContentsMargins(0, 0, 0, 0)
        alert_layout.setSpacing(4)
        alert_header = QHBoxLayout()
        self.alert_summary_label = QLabel("预警中心：加载中")
        self.alert_summary_label.setStyleSheet("color: #334155; font-weight: 600;")
        self.alert_generated_label = QLabel("-")
        self.alert_generated_label.setStyleSheet("color: #64748b;")
        alert_header.addWidget(self.alert_summary_label)
        alert_header.addStretch()
        alert_header.addWidget(self.alert_generated_label)
        alert_layout.addLayout(alert_header)
        self.alert_table = QTableWidget()
        self.alert_table.setColumnCount(len(self.ALERT_COLUMNS))
        self.alert_table.setHorizontalHeaderLabels([label for _key, label in self.ALERT_COLUMNS])
        self.alert_table.setAlternatingRowColors(True)
        self.alert_table.setMinimumHeight(180)
        alert_layout.addWidget(self.alert_table)
        layout.addWidget(alert_section)

        self.btn_refresh.clicked.connect(lambda: self.load_dashboard(refresh_store_options=False))
        self.btn_sync_backend.clicked.connect(lambda: self.start_backend_sync(manual=True))
        self.store_selector.currentIndexChanged.connect(lambda: self.load_dashboard(refresh_store_options=False))

    def _show_loading_placeholders(self) -> None:
        for label in self.fixed_value_labels.values():
            label.setText(text_label("loading"))
        for label in self.custom_value_labels:
            label.setText(text_label("loading"))
        for chart in self.chart_widgets:
            chart.set_rows([])
        self.alert_summary_label.setText("预警中心：加载中")
        self.alert_generated_label.setText("-")
        self.alert_table.setRowCount(0)
        self.table_summary_label.setText(f"{text_label('current_scope_summary')}：{text_label('loading')}")
        self.table.setRowCount(0)
        self.daily_summary_label.setText(f"{text_label('daily_metrics_table')}（最近14天）：{text_label('loading')}")
        self.daily_table.setRowCount(0)
        self.status_label.setText("看板框架已加载。")

    def _set_sync_status(self, message: str, animated: bool = False) -> None:
        clean_message = str(message or "").strip() or "正在同步后台数据"
        self._sync_status_base = clean_message.rstrip(".。 ")
        self._sync_status_tick = 0
        if animated:
            self.status_label.setText(f"{self._sync_status_base}.")
            if not self._sync_status_timer.isActive():
                self._sync_status_timer.start()
        else:
            if self._sync_status_timer.isActive():
                self._sync_status_timer.stop()
            self.status_label.setText(clean_message)

    def _advance_sync_status(self) -> None:
        if not self._sync_running:
            self._sync_status_timer.stop()
            return
        dots = "." * ((self._sync_status_tick % 3) + 1)
        self.status_label.setText(f"{self._sync_status_base}{dots}")
        self._sync_status_tick += 1

    def start_initial_load(self) -> None:
        if self._initial_sync_started:
            return
        self._initial_sync_started = True
        self.load_dashboard_summary(refresh_store_options=True)

    def _current_scope(self) -> str:
        return str(self.store_selector.currentData() or self.dashboard_service.ALL_STORES)

    def _set_store_options(self, options: list[dict]) -> None:
        current = self._current_scope()
        self.store_selector.blockSignals(True)
        self.store_selector.clear()
        for option in options:
            label = text_label("all_stores") if option.get("value") == self.dashboard_service.ALL_STORES else str(option.get("label", ""))
            self.store_selector.addItem(label, str(option.get("value", "")))
        index = self.store_selector.findData(current)
        self.store_selector.setCurrentIndex(index if index >= 0 else 0)
        self.store_selector.blockSignals(False)

    def _set_metric_options(self, options: list[dict]) -> None:
        self.metric_options = label_options(list(options or []))
        custom_metric_options = [
            option for option in self.metric_options
            if str(option.get("key", "")) not in self.FIXED_METRIC_KEYS
        ]
        for idx, selector in enumerate(self.custom_selectors):
            current = selector.currentData() or (self.DEFAULT_CUSTOM[idx] if idx < len(self.DEFAULT_CUSTOM) else "")
            selector.blockSignals(True)
            selector.clear()
            for option in custom_metric_options:
                selector.addItem(str(option.get("label", "")), str(option.get("key", "")))
            selected_index = selector.findData(current)
            selector.setCurrentIndex(selected_index if selected_index >= 0 else min(idx, max(0, selector.count() - 1)))
            selector.blockSignals(False)

    def _set_chart_options(self, options: list[dict]) -> None:
        self.chart_options = label_options(list(options or []))
        for idx, selector in enumerate(self.chart_selectors):
            current = selector.currentData() or (self.DEFAULT_CHARTS[idx] if idx < len(self.DEFAULT_CHARTS) else "")
            selector.blockSignals(True)
            selector.clear()
            for option in self.chart_options:
                selector.addItem(str(option.get("label", "")), str(option.get("key", "")))
            selected_index = selector.findData(current)
            selector.setCurrentIndex(selected_index if selected_index >= 0 else min(idx, max(0, selector.count() - 1)))
            selector.blockSignals(False)

    def _build_payload_incrementally(self, progress_callback=None) -> dict:
        scope = self._current_scope()
        if progress_callback:
            progress_callback({"step": "summary", "message": "正在加载看板指标..."})
        store_options = self.dashboard_service.get_store_options()
        metric_options = self.dashboard_service.get_available_metric_options()
        chart_options = self.dashboard_service.get_available_chart_options()
        summary = self.dashboard_service.get_dashboard_summary(scope)
        if progress_callback:
            progress_callback({"step": "trends", "message": "正在加载趋势图..."})
        trends = self.dashboard_service.get_dashboard_trends(store_scope=scope, days=14)
        if progress_callback:
            progress_callback({"step": "table", "message": "正在加载汇总表..."})
        table_rows = self.dashboard_service.get_dashboard_table_rows(scope)
        if progress_callback:
            progress_callback({"step": "daily_metrics", "message": "正在加载每日经营数据..."})
        daily_metrics = self.dashboard_service.get_daily_metrics(store_scope=scope, days=14)
        if progress_callback:
            progress_callback({"step": "alerts", "message": "正在加载预警信息..."})
        alerts_payload = self.alert_service.get_alert_payload(store_scope=scope, limit=12)
        return {
            "store_options": store_options,
            "metric_options": metric_options,
            "chart_options": chart_options,
            "summary": summary,
            "trends": trends,
            "table_rows": table_rows,
            "daily_metrics": daily_metrics,
            "alerts": alerts_payload.get("alerts", []),
            "alert_summary": alerts_payload.get("summary", {}),
            "alerts_generated_at": alerts_payload.get("generated_at", ""),
            "generated_at": self._local_datetime_text(),
            "error": "",
        }

    def _build_summary_payload(self) -> dict:
        scope = self._current_scope()
        return {
            "store_options": self.dashboard_service.get_store_options(),
            "metric_options": self.dashboard_service.get_available_metric_options(),
            "chart_options": self.dashboard_service.get_available_chart_options(),
            "summary": self.dashboard_service.get_dashboard_summary(scope),
            "generated_at": self._local_datetime_text(),
        }

    def _build_detail_payload(self, progress_callback=None) -> dict:
        scope = self._current_scope()
        if progress_callback:
            progress_callback({"step": "trends", "message": "正在加载趋势图..."})
        trends = self.dashboard_service.get_dashboard_trends(store_scope=scope, days=14)
        if progress_callback:
            progress_callback({"step": "table", "message": "正在加载汇总表..."})
        table_rows = self.dashboard_service.get_dashboard_table_rows(scope)
        if progress_callback:
            progress_callback({"step": "daily_metrics", "message": "正在加载每日经营数据..."})
        daily_metrics = self.dashboard_service.get_daily_metrics(store_scope=scope, days=14)
        if progress_callback:
            progress_callback({"step": "alerts", "message": "正在加载预警信息..."})
        alerts_payload = self.alert_service.get_alert_payload(store_scope=scope, limit=12)
        return {
            "trends": trends,
            "table_rows": table_rows,
            "daily_metrics": daily_metrics,
            "alerts": alerts_payload.get("alerts", []),
            "alert_summary": alerts_payload.get("summary", {}),
            "alerts_generated_at": alerts_payload.get("generated_at", ""),
        }

    def load_dashboard_summary(self, refresh_store_options: bool = False) -> None:
        if self._loading_dashboard:
            return
        self._loading_dashboard = True
        self.btn_refresh.setEnabled(False)
        self.status_label.setText("正在加载看板首屏...")

        def on_success(payload):
            if refresh_store_options:
                self._set_store_options(payload.get("store_options", []))
            self._set_metric_options(payload.get("metric_options", []))
            self._set_chart_options(payload.get("chart_options", []))
            self.summary = dict(payload.get("summary", {}))
            self._render_fixed_metrics()
            self.refresh_custom_metrics()
            self.status_label.setText(f"已更新：{payload.get('generated_at', '-')}")
            QTimer.singleShot(80, self.load_dashboard_details)

        def on_error(message: str):
            self.status_label.setText(f"看板加载失败：{message}")

        def on_finished():
            self._loading_dashboard = False
            self.btn_refresh.setEnabled(True)

        self.task_runner.run(self._build_summary_payload, on_success=on_success, on_error=on_error, on_finished=on_finished)

    def load_dashboard_details(self) -> None:
        if self._loading_dashboard_details:
            return
        self._loading_dashboard_details = True

        def on_progress(payload):
            message = payload.get("message") if isinstance(payload, dict) else str(payload)
            if message:
                self.status_label.setText(message)

        def on_success(payload):
            self.table_rows = list(payload.get("table_rows", []))
            self.daily_rows = list(payload.get("daily_metrics", []))
            self.alert_rows = list(payload.get("alerts", []))
            self.alert_summary = dict(payload.get("alert_summary", {}))
            self.refresh_charts(payload.get("trends", []))
            self.refresh_alerts(payload.get("alerts_generated_at", ""))
            self.refresh_table_summary()
            self.refresh_table()
            self.refresh_daily_table()
            self.status_label.setText(f"已更新：{self._local_datetime_text()}")

        def on_error(message: str):
            self.status_label.setText(f"看板明细加载失败：{message}")

        def on_finished():
            self._loading_dashboard_details = False

        self.task_runner.run(
            self._build_detail_payload,
            on_success=on_success,
            on_error=on_error,
            on_progress=on_progress,
            on_finished=on_finished,
        )

    def load_dashboard(self, refresh_store_options: bool = False) -> None:
        if self._loading_dashboard:
            return
        self._loading_dashboard = True
        self.btn_refresh.setEnabled(False)
        self.status_label.setText("正在加载看板指标...")

        def task(progress_callback):
            return self._build_payload_incrementally(progress_callback)

        def on_progress(payload):
            message = payload.get("message") if isinstance(payload, dict) else str(payload)
            if message:
                self.status_label.setText(message)

        def on_success(payload):
            self._apply_dashboard_payload(payload, refresh_store_options=refresh_store_options)

        def on_error(message: str):
            self.status_label.setText(f"看板加载失败：{message}")
            self.summary = {}
            self.table_rows = []
            self.daily_rows = []
            self.alert_rows = []
            self.alert_summary = {}
            self._render_fixed_metrics()
            self.refresh_custom_metrics()
            for chart in self.chart_widgets:
                chart.set_rows([])
            self.refresh_alerts()
            self.refresh_table_summary()
            self.refresh_table()
            self.refresh_daily_table()

        def on_finished():
            self._loading_dashboard = False
            self.btn_refresh.setEnabled(True)

        self.task_runner.run(task, on_success=on_success, on_error=on_error, on_progress=on_progress, on_finished=on_finished)

    def _apply_dashboard_payload(self, payload: dict, refresh_store_options: bool = False) -> None:
        try:
            if refresh_store_options:
                self._set_store_options(payload.get("store_options", []))
            self._set_metric_options(payload.get("metric_options", []))
            self._set_chart_options(payload.get("chart_options", []))
            self.summary = dict(payload.get("summary", {}))
            self.table_rows = list(payload.get("table_rows", []))
            self.daily_rows = list(payload.get("daily_metrics", []))
            self.alert_rows = list(payload.get("alerts", []))
            self.alert_summary = dict(payload.get("alert_summary", {}))
            self._render_fixed_metrics()
            self.refresh_custom_metrics()
            self.refresh_charts(payload.get("trends", []))
            self.refresh_alerts(payload.get("alerts_generated_at", ""))
            self.refresh_table_summary()
            self.refresh_table()
            self.refresh_daily_table()
            error = payload.get("error", "")
            self.status_label.setText(f"错误：{error}" if error else f"已更新：{payload.get('generated_at', '-')}")
        except Exception as exc:
            self.summary = {}
            self.table_rows = []
            self.daily_rows = []
            self.alert_rows = []
            self.alert_summary = {}
            self._render_fixed_metrics()
            self.refresh_custom_metrics()
            for chart in self.chart_widgets:
                chart.set_rows([])
            self.refresh_alerts()
            self.refresh_table_summary()
            self.refresh_table()
            self.refresh_daily_table()
            self.status_label.setText(f"看板加载失败：{exc}")

    def start_backend_sync(self, manual: bool = False) -> None:
        if self._sync_running:
            self.status_label.setText("后台同步正在执行。")
            return
        self._sync_running = True
        self.btn_sync_backend.setEnabled(False)
        self._set_sync_status("正在同步后台数据", animated=True)

        def task(progress_callback):
            return self.backend_sync_service.run_dashboard_sync(progress_callback=progress_callback)

        def on_progress(payload):
            message = payload.get("message") if isinstance(payload, dict) else str(payload)
            if message:
                self._set_sync_status(message, animated=True)

        def on_success(result):
            self.last_sync_label.setText(f"最后同步：{self._local_datetime_text()}")
            self._set_sync_status(result.get("message", "后台同步完成。"), animated=False)
            QTimer.singleShot(80, lambda: self.load_dashboard(refresh_store_options=False))

        def on_error(message: str):
            self._set_sync_status(f"后台同步失败：{message}", animated=False)
            QTimer.singleShot(80, lambda: self.load_dashboard(refresh_store_options=False))

        def on_finished():
            self._sync_running = False
            if self._sync_status_timer.isActive():
                self._sync_status_timer.stop()
            self.btn_sync_backend.setEnabled(True)

        self.task_runner.run(task, on_success=on_success, on_error=on_error, on_progress=on_progress, on_finished=on_finished)

    def _render_fixed_metrics(self) -> None:
        for key, _label, value_type in self.FIXED_METRICS:
            self.fixed_value_labels[key].setText(self._format_value(self.summary.get(key), value_type))

    def refresh_custom_metrics(self) -> None:
        for selector, value_label in zip(self.custom_selectors, self.custom_value_labels):
            key = str(selector.currentData() or "")
            value_label.setText(self._format_value(self.summary.get(key), self._metric_type(key)))

    def refresh_charts(self, base_trends=None) -> None:
        if isinstance(base_trends, int):
            base_trends = None
        for selector, chart in zip(self.chart_selectors, self.chart_widgets):
            key = str(selector.currentData() or "")
            option = self._chart_option(key)
            title = f"{option.get('label', key)}（最近14天）"
            chart.configure(
                title,
                key,
                str(option.get("color", "#0ea5e9")),
                str(option.get("type", "number")),
            )
            if key in {"gmv", "orders", "units", "ad_spend", "tacos", "profit"} and base_trends is not None:
                chart.set_rows(base_trends)
            else:
                chart.set_rows(self.dashboard_service.get_chart_series(key, self._current_scope(), days=14))

    def refresh_alerts(self, generated_at: str = "") -> None:
        total = int(self.alert_summary.get("total", 0) or 0)
        high = int(self.alert_summary.get("high", 0) or 0)
        medium = int(self.alert_summary.get("medium", 0) or 0)
        low = int(self.alert_summary.get("low", 0) or 0)
        self.alert_summary_label.setText(f"预警中心：共 {total} 条，高 {high} 条，中 {medium} 条，低 {low} 条")
        self.alert_generated_label.setText(generated_at or "-")
        self.alert_table.setRowCount(len(self.alert_rows))
        for row_idx, row in enumerate(self.alert_rows):
            values = [
                self._alert_severity_text(str(row.get("severity", ""))),
                self._alert_category_text(str(row.get("category", ""))),
                str(row.get("title", "") or ""),
                str(row.get("signal", "") or ""),
                str(row.get("action", "") or ""),
            ]
            for col_idx, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignCenter if col_idx < 2 else Qt.AlignLeft | Qt.AlignVCenter)
                if col_idx == 0:
                    severity = str(row.get("severity", "") or "").lower()
                    if severity == "high":
                        item.setForeground(QColor("#b42318"))
                    elif severity == "medium":
                        item.setForeground(QColor("#b54708"))
                    elif severity == "low":
                        item.setForeground(QColor("#1d4ed8"))
                self.alert_table.setItem(row_idx, col_idx, item)
        self.alert_table.resizeColumnsToContents()

    def refresh_table_summary(self) -> None:
        scope = self.store_selector.currentText() or self.dashboard_service.ALL_STORES
        week_orders = self._format_value(self.summary.get("week_orders"), "int")
        week_gmv = self._format_value(self.summary.get("week_gmv"), "money")
        week_tacos = self._format_value(self.summary.get("week_tacos"), "percent")
        movement_rate = self._format_value(self.summary.get("sku_movement_rate"), "percent")
        self.table_summary_label.setText(
            f"{text_label('current_scope_summary')}：{scope} | {field_label('week_orders')}：{week_orders} | "
            f"{field_label('week_gmv')}：{week_gmv} | {field_label('week_tacos')}：{week_tacos} | "
            f"{field_label('sku_movement_rate')}：{movement_rate}"
        )

    def _cell_value(self, row: dict, col_idx: int):
        value = row.get(self.TABLE_COLUMNS[col_idx][0])
        return "-" if value in (None, "") else value

    def _sort_value(self, row: dict, col_idx: int):
        value = self._cell_value(row, col_idx)
        if col_idx in {0, 22}:
            return str(value).lower()
        return self._safe_float(value)

    def refresh_table(self) -> None:
        rows = self.table_controller.apply(
            list(self.table_rows),
            match_filter=lambda _row, _col, _filter: True,
            sort_value=self._sort_value,
        )
        self.table.setRowCount(len(rows))
        money_cols = {3, 4, 5, 6, 7}
        percent_cols = {8, 9}
        int_cols = {1, 2, 17, 18, 19, 20, 21}
        for row_idx, row in enumerate(rows):
            for col_idx, (_key, _label) in enumerate(self.TABLE_COLUMNS):
                value = self._cell_value(row, col_idx)
                if col_idx in money_cols:
                    text = self._format_value(value, "money")
                elif col_idx in percent_cols:
                    text = self._format_value(None if value == "-" else value, "percent")
                elif col_idx in int_cols:
                    text = self._format_value(value, "int")
                elif col_idx in {0, 22}:
                    text = str(value)
                else:
                    text = self._format_value(value, "number")
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter if col_idx == 0 else Qt.AlignCenter)
                self.table.setItem(row_idx, col_idx, item)
        self.table.resizeColumnsToContents()

    def on_table_header_clicked(self, logical_index: int) -> None:
        self.table_controller.set_sort(logical_index)
        self.refresh_table()

    def _daily_cell_value(self, row: dict, col_idx: int):
        value = row.get(self.DAILY_COLUMNS[col_idx][0])
        return "-" if value in (None, "") else value

    def _daily_sort_value(self, row: dict, col_idx: int):
        value = self._daily_cell_value(row, col_idx)
        if col_idx == 0:
            return str(value).lower()
        return self._safe_float(value)

    def refresh_daily_table(self) -> None:
        rows = self.daily_table_controller.apply(
            list(self.daily_rows),
            match_filter=lambda _row, _col, _filter: True,
            sort_value=self._daily_sort_value,
        )
        self.daily_table.setColumnCount(len(self.DAILY_COLUMNS))
        self.daily_table.setHorizontalHeaderLabels([label for _key, label in self.DAILY_COLUMNS])
        self.daily_table.setRowCount(len(rows))
        money_cols = {3, 4, 5, 6, 7}
        percent_cols = {8, 9, 11}
        int_cols = {1, 10, 12, 13}
        for row_idx, row in enumerate(rows):
            for col_idx, (_key, _label) in enumerate(self.DAILY_COLUMNS):
                value = self._daily_cell_value(row, col_idx)
                if col_idx in money_cols:
                    text = self._format_value(value, "money")
                elif col_idx in percent_cols:
                    text = self._format_value(None if value == "-" else value, "percent")
                elif col_idx in int_cols:
                    text = self._format_value(value, "int")
                elif col_idx == 0:
                    text = str(value)
                else:
                    text = self._format_value(value, "number")
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter if col_idx == 0 else Qt.AlignCenter)
                self.daily_table.setItem(row_idx, col_idx, item)
        self.daily_summary_label.setText(f"{text_label('daily_metrics_table')}（最近14天）：{len(rows)} 行")
        self.daily_table.resizeColumnsToContents()

    def on_daily_table_header_clicked(self, logical_index: int) -> None:
        self.daily_table_controller.set_sort(logical_index)
        self.refresh_daily_table()
