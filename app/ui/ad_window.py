from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.services.ad_auto_import_service import AdAutoImportService
from app.services.ad_service import AdService
from app.services.store_service import StoreService
from app.ui.display_name_map import field_label, text_label
from app.ui.selection_summary import set_status_with_selection_summary
from app.ui.task_runner import TaskRunner


class SortableTableWidgetItem(QTableWidgetItem):
    def __lt__(self, other):
        left = self.data(Qt.UserRole)
        right = other.data(Qt.UserRole)
        if left is not None and right is not None:
            return left < right
        return super().__lt__(other)


class AdWindow(QWidget):
    STATUS_OPTIONS = [
        ("\u5168\u90e8\u72b6\u6001", ""),
        ("\u6b63\u5e38", "\u6b63\u5e38"),
        ("\u505c\u6b62\u6295\u653e", "\u505c\u6b62\u6295\u653e"),
        ("\u6709\u66dd\u5149\u4f46\u662f\u6ca1\u6709\u8f6c\u5316", "\u6709\u66dd\u5149\u4f46\u662f\u6ca1\u6709\u8f6c\u5316"),
        ("\u65e0\u5e7f\u544a\u6570\u636e", "\u65e0\u5e7f\u544a\u6570\u636e"),
        ("\u672a\u5339\u914d\u8ba2\u5355SKU", "\u672a\u5339\u914d\u8ba2\u5355SKU"),
    ]

    SUGGESTION_OPTIONS = [
        ("\u5168\u90e8\u5efa\u8bae", ""),
        ("\u5efa\u8bae\u505c\u6295", "\u5efa\u8bae\u505c\u6295"),
        ("\u5efa\u8bae\u964d\u9884\u7b97", "\u5efa\u8bae\u964d\u9884\u7b97"),
        ("\u7ee7\u7eed\u6295\u653e", "\u7ee7\u7eed\u6295\u653e"),
        ("\u7a33\u5b9a\u6295\u653e", "\u7a33\u5b9a\u6295\u653e"),
        ("\u81ea\u7136\u5355\u7ef4\u62a4", "\u81ea\u7136\u5355\u7ef4\u62a4"),
        ("\u7ee7\u7eed\u89c2\u5bdf", "\u7ee7\u7eed\u89c2\u5bdf"),
        ("\u5148\u8865\u5339\u914d", "\u5148\u8865\u5339\u914d"),
    ]

    DETAIL_KEYS = [
        "date", "store", "sku", "localized_name", "item_id", "ad_spend", "ad_sales", "ad_orders",
        "impressions", "clicks", "current_available_inventory", "total_inbound_inventory", "ad_type",
        "source_file", "imported_at", "allocation_status",
    ]
    SUMMARY_KEYS = [
        "store", "sku", "localized_name", "item_id", "impressions", "clicks", "ctr", "cvr", "roas",
        "tacos", "ad_dependency_rate", "current_available_inventory", "total_inbound_inventory",
        "total_ad_spend", "ad_sales", "ad_orders", "sku_order_count", "sku_units", "sku_sales",
        "ad_cost_per_order", "status_flag", "recommendation", "reason_and_action",
    ]
    DETAIL_HEADERS = [field_label(key) for key in DETAIL_KEYS]
    SUMMARY_HEADERS = [field_label(key) for key in SUMMARY_KEYS]

    def __init__(self):
        super().__init__()
        self.setWindowTitle("\u5e7f\u544a\u6570\u636e\u7ba1\u7406")
        self.resize(1860, 1000)
        self._adjust_window_position()

        self.store_service = StoreService()
        self.ad_service = AdService()
        self.ad_auto_import_service = AdAutoImportService()
        self.task_runner = TaskRunner(self)
        self.detail_rows = []
        self.summary_rows = []
        self.summary_row_map = {}

        self._build_ui()
        self._load_store_options()
        self.load_data()
        self._notify_pending_inbox_files()

    @staticmethod
    def _summary_key(row: dict) -> tuple[str, str, str]:
        return (
            str(row.get("store_code", "") or ""),
            str(row.get("sku", "") or ""),
            str(row.get("item_id", "") or ""),
        )

    def _adjust_window_position(self):
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        target_width = min(max(available.width() - 60, 1220), 1860)
        target_height = min(max(available.height() - 80, 780), 1000)
        self.resize(target_width, target_height)
        x = available.x() + max(20, (available.width() - target_width) // 2)
        y = available.y() + max(20, (available.height() - target_height) // 2)
        self.move(x, y)

    def _build_ui(self):
        main_layout = QVBoxLayout(self)

        filter_layout = QHBoxLayout()
        self.store_combo = QComboBox()
        self.store_combo.setMinimumWidth(220)
        self.start_date_input = QDateEdit()
        self.start_date_input.setCalendarPopup(True)
        self.start_date_input.setDisplayFormat("yyyy-MM-dd")
        self.start_date_input.setDate(QDate.currentDate().addDays(-7))
        self.end_date_input = QDateEdit()
        self.end_date_input.setCalendarPopup(True)
        self.end_date_input.setDisplayFormat("yyyy-MM-dd")
        self.end_date_input.setDate(QDate.currentDate())
        self.sku_input = QLineEdit()
        self.sku_input.setPlaceholderText("SKU \u6a21\u7cca\u641c\u7d22")
        self.item_id_input = QLineEdit()
        self.item_id_input.setPlaceholderText("Item ID \u6a21\u7cca\u641c\u7d22")

        self.suggestion_combo = QComboBox()
        for label, value in self.SUGGESTION_OPTIONS:
            self.suggestion_combo.addItem(label, value)
        self.status_combo = QComboBox()
        for label, value in self.STATUS_OPTIONS:
            self.status_combo.addItem(label, value)
        self.quick_group_filter_combo = QComboBox()
        self.quick_group_filter_combo.setMinimumWidth(180)
        for label, value in (
            (text_label("all_quick_groups"), ""),
            ("高风险", "high_risk"),
            ("停止投放", "stop_ads"),
            ("无转化", "no_conversion"),
            ("无广告数据", "no_ad_data"),
            ("未匹配SKU", "unmatched"),
            ("低ROAS", "low_roas"),
            ("低利润", "low_profit"),
        ):
            self.quick_group_filter_combo.addItem(label, value)

        self.abnormal_only_checkbox = QCheckBox("\u4ec5\u770b\u5f02\u5e38\u6570\u636e")
        self.btn_search = QPushButton("\u67e5\u8be2")
        self.btn_apply_status = QPushButton("\u6309\u72b6\u6001\u7b5b\u9009")
        self.btn_reset = QPushButton("\u91cd\u7f6e")

        filter_layout.addWidget(QLabel("\u5e97\u94fa"))
        filter_layout.addWidget(self.store_combo)
        filter_layout.addWidget(QLabel("\u5f00\u59cb\u65e5\u671f"))
        filter_layout.addWidget(self.start_date_input)
        filter_layout.addWidget(QLabel("\u7ed3\u675f\u65e5\u671f"))
        filter_layout.addWidget(self.end_date_input)
        filter_layout.addWidget(self.sku_input)
        filter_layout.addWidget(self.item_id_input)
        filter_layout.addWidget(QLabel("\u72b6\u6001\u6807\u8bb0"))
        filter_layout.addWidget(self.status_combo)
        filter_layout.addWidget(self.btn_apply_status)
        filter_layout.addWidget(QLabel("快速分组"))
        filter_layout.addWidget(self.quick_group_filter_combo)
        filter_layout.addWidget(QLabel("\u5efa\u8bae"))
        filter_layout.addWidget(self.suggestion_combo)
        filter_layout.addWidget(self.abnormal_only_checkbox)
        filter_layout.addWidget(self.btn_search)
        filter_layout.addWidget(self.btn_reset)
        main_layout.addLayout(filter_layout)

        action_layout = QHBoxLayout()
        self.btn_import = QPushButton("\u5bfc\u5165\u5e7f\u544a\u62a5\u8868")
        self.btn_auto_import = QPushButton("\u81ea\u52a8\u5bfc\u5165\u6536\u4ef6\u7bb1")
        self.btn_batches = QPushButton("\u67e5\u770b\u5bfc\u5165\u6279\u6b21")
        self.btn_delete_batch = QPushButton("\u5220\u9664\u5bfc\u5165\u6279\u6b21")
        self.btn_allocate = QPushButton("\u6267\u884c\u6210\u672c\u5206\u644a")
        action_layout.addWidget(self.btn_import)
        action_layout.addWidget(self.btn_auto_import)
        action_layout.addWidget(self.btn_batches)
        action_layout.addWidget(self.btn_delete_batch)
        action_layout.addWidget(self.btn_allocate)
        action_layout.addStretch()
        main_layout.addLayout(action_layout)

        self.guide_label = QLabel(
            "\u5e7f\u544a\u5bfc\u5165\u8bf4\u660e\uff1a\u8bf7\u5728 Walmart Connect \u5e7f\u544a\u540e\u53f0\u8fdb\u5165 Reports -> On-Demand Reports\uff0c"
            "\u9009\u62e9 Item Performance \u62a5\u8868\uff0c\u5efa\u8bae\u56fa\u5b9a 14 \u5929\u5f52\u56e0\uff0c\u6587\u4ef6\u683c\u5f0f\u4f7f\u7528 CSV\u3002"
            "\u8bf7\u6309\u5e97\u94fa\u653e\u5165\u6536\u4ef6\u7bb1\u5b50\u6587\u4ef6\u5939\uff0c\u4f8b\u5982 D:/walmart_erp/ads/inbox/YM \u6216 "
            "D:/walmart_erp/ads/inbox/peluomoz\u3002\u7cfb\u7edf\u4f1a\u4f18\u5148\u6309\u5e97\u94fa\u6587\u4ef6\u5939\u8bc6\u522b\uff0c"
            "\u5982\u679c\u6587\u4ef6\u91cc\u7684 SKU / Item ID \u4e0e\u8be5\u5e97\u94fa\u672c\u5730\u8ba2\u5355\u3001\u5e93\u5b58\u5bf9\u4e0d\u4e0a\uff0c\u4f1a\u63d0\u793a\u5bfc\u5165\u9519\u8bef\u5e97\u94fa\u3002"
        )
        self.guide_label.setWordWrap(True)
        self.guide_label.setStyleSheet(
            "QLabel { background-color: #ffffff; border: 1px solid #c7dff1; "
            "border-radius: 10px; padding: 10px 12px; color: #24435b; }"
        )
        main_layout.addWidget(self.guide_label)

        content_layout = QHBoxLayout()
        main_layout.addLayout(content_layout, 1)
        center_layout = QVBoxLayout()
        content_layout.addLayout(center_layout, 5)

        self.btn_toggle_detail = QPushButton("\u663e\u793a\u5e7f\u544a\u660e\u7ec6")
        self.btn_toggle_detail.setCheckable(True)
        self.btn_toggle_detail.setChecked(False)
        center_layout.addWidget(self.btn_toggle_detail)

        self.detail_label = QLabel("\u5e7f\u544a\u660e\u7ec6\uff08\u65e5\u6c47\u603b\uff09")
        self.detail_label.setVisible(False)
        center_layout.addWidget(self.detail_label)

        self.detail_table = QTableWidget()
        self.detail_table.setVisible(False)
        self.detail_table.setColumnCount(len(self.DETAIL_HEADERS))
        self.detail_table.setHorizontalHeaderLabels(self.DETAIL_HEADERS)
        self.detail_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.detail_table.setSelectionBehavior(QTableWidget.SelectItems)
        self.detail_table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.detail_table.setAlternatingRowColors(True)
        self.detail_table.setSortingEnabled(True)
        self.detail_table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        center_layout.addWidget(self.detail_table, 4)

        center_layout.addWidget(QLabel("\u5e7f\u544a\u6c47\u603b\u7ed3\u679c"))
        self.summary_table = QTableWidget()
        self.summary_table.setColumnCount(len(self.SUMMARY_HEADERS))
        self.summary_table.setHorizontalHeaderLabels(self.SUMMARY_HEADERS)
        self.summary_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.summary_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.summary_table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.summary_table.setAlternatingRowColors(True)
        self.summary_table.setSortingEnabled(True)
        self.summary_table.setStyleSheet(
            "QTableWidget::item:selected {"
            " background-color: #bfdbfe;"
            " color: #0f172a;"
            " border-top: 1px solid #60a5fa;"
            " border-bottom: 1px solid #60a5fa;"
            "}"
        )
        self.summary_table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        center_layout.addWidget(self.summary_table, 6)

        self.status_label = QLabel("\u5c31\u7eea")
        center_layout.addWidget(self.status_label)

        info_panel = QWidget()
        info_panel.setMinimumWidth(320)
        info_panel.setMaximumWidth(420)
        info_panel.setStyleSheet(
            "QWidget { background-color: #ffffff; border: 1px solid #c7dff1; border-radius: 10px; }"
        )
        info_layout = QVBoxLayout(info_panel)
        info_layout.setContentsMargins(12, 12, 12, 12)
        info_layout.setSpacing(8)
        self.info_title_label = QLabel("\u9009\u4e2d\u5e7f\u544a\u4fe1\u606f")
        self.info_title_label.setStyleSheet("QLabel { font-weight: 700; color: #1d4ed8; }")
        info_layout.addWidget(self.info_title_label)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        form.setFormAlignment(Qt.AlignTop)

        self.info_store = QLabel("-")
        self.info_sku = QLabel("-")
        self.info_name_cn = QLabel("-")
        self.info_item_id = QLabel("-")
        self.info_status = QLabel("-")
        self.info_suggestion = QLabel("-")
        self.info_spend = QLabel("-")
        self.info_sales = QLabel("-")
        self.info_ad_orders = QLabel("-")
        self.info_available = QLabel("-")
        self.info_inbound = QLabel("-")
        self.info_order_count = QLabel("-")
        self.info_units = QLabel("-")
        self.info_total_sales = QLabel("-")
        self.info_tacos = QLabel("-")
        self.info_dependency = QLabel("-")
        self.info_roas = QLabel("-")
        self.info_action = QLabel("-")
        self.info_action.setWordWrap(True)

        form.addRow("\u5e97\u94fa", self.info_store)
        form.addRow("SKU", self._with_copy_button(self.info_sku, self.copy_selected_sku))
        form.addRow("\u4e2d\u6587\u540d", self.info_name_cn)
        form.addRow("Item ID", self._with_copy_button(self.info_item_id, self.copy_selected_item_id))
        form.addRow("\u72b6\u6001\u6807\u8bb0", self.info_status)
        form.addRow("\u5efa\u8bae", self.info_suggestion)
        form.addRow("ROAS", self.info_roas)
        form.addRow("TACOS", self.info_tacos)
        form.addRow("\u5e7f\u544a\u4f9d\u8d56\u5ea6", self.info_dependency)
        form.addRow("\u5e7f\u544a\u82b1\u8d39", self.info_spend)
        form.addRow("\u5e7f\u544a\u9500\u552e\u989d", self.info_sales)
        form.addRow("\u5e7f\u544a\u8ba2\u5355\u6570", self.info_ad_orders)
        form.addRow("\u5f53\u524d\u53ef\u7528\u5e93\u5b58", self.info_available)
        form.addRow("\u5728\u9014\u5e93\u5b58", self.info_inbound)
        form.addRow("SKU\u8ba2\u5355\u6570", self.info_order_count)
        form.addRow("SKU\u9500\u91cf", self.info_units)
        form.addRow("SKU\u9500\u552e\u989d", self.info_total_sales)
        form.addRow("\u539f\u56e0\u548c\u64cd\u4f5c", self.info_action)
        info_layout.addLayout(form)

        self.btn_copy_key_info = QPushButton("\u590d\u5236\u5173\u952e\u4fe1\u606f")
        self.btn_copy_key_info.setMaximumWidth(120)
        info_layout.addWidget(self.btn_copy_key_info)
        info_layout.addStretch()
        content_layout.addWidget(info_panel, 2)

        self.btn_search.clicked.connect(self.load_data)
        self.btn_apply_status.clicked.connect(self.load_data)
        self.quick_group_filter_combo.currentIndexChanged.connect(self.load_data)
        self.btn_reset.clicked.connect(self.on_reset_filters)
        self.btn_import.clicked.connect(self.on_import_report)
        self.btn_auto_import.clicked.connect(self.on_auto_import_inbox)
        self.btn_batches.clicked.connect(self.on_view_batches)
        self.btn_delete_batch.clicked.connect(self.on_delete_batch)
        self.btn_allocate.clicked.connect(self.on_allocate_cost)
        self.btn_toggle_detail.toggled.connect(self.on_toggle_detail)
        self.summary_table.itemSelectionChanged.connect(self.on_summary_selection_changed)
        self.detail_table.itemSelectionChanged.connect(
            lambda: set_status_with_selection_summary(self.status_label, "\u5df2\u9009\u4e2d\u5e7f\u544a\u660e\u7ec6", self.detail_table)
        )
        self.btn_copy_key_info.clicked.connect(self.copy_selected_key_info)

    def _with_copy_button(self, label: QLabel, callback):
        wrapper = QWidget()
        layout = QHBoxLayout(wrapper)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(label, 1)
        button = QPushButton("\u590d\u5236")
        button.setMaximumWidth(54)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return wrapper

    def _load_store_options(self):
        self.store_combo.clear()
        self.store_combo.addItem("\u5168\u90e8\u5e97\u94fa", "")
        for store in self.store_service.get_store_list():
            self.store_combo.addItem(f"{store['store_name']} ({store['store_code']})", store["store_code"])

    def _current_filters(self) -> dict:
        return {
            "store_code": self.store_combo.currentData() or "",
            "start_date": self.start_date_input.date().toString("yyyy-MM-dd"),
            "end_date": self.end_date_input.date().toString("yyyy-MM-dd"),
            "sku_keyword": self.sku_input.text().strip(),
            "item_id_keyword": self.item_id_input.text().strip(),
            "abnormal_only": self.abnormal_only_checkbox.isChecked(),
            "status_flag": self.status_combo.currentData() or "",
            "suggestion": self.suggestion_combo.currentData() or "",
            "quick_group": self.quick_group_filter_combo.currentData() or "",
        }

    def _matches_quick_group(self, row: dict, quick_group: str) -> bool:
        if not quick_group:
            return True
        status = str(row.get("status_flag", "") or "")
        suggestion = str(row.get("suggestion", "") or "")
        roas = float(row.get("roas", 0) or 0)
        total_ad_spend = float(row.get("total_ad_spend", 0) or 0)
        total_sales = float(row.get("total_sales", 0) or 0)
        if quick_group == "high_risk":
            return status not in ("", "\u6b63\u5e38") or suggestion in {"\u5efa\u8bae\u505c\u6295", "\u5efa\u8bae\u964d\u9884\u7b97"}
        if quick_group == "stop_ads":
            return status == "\u505c\u6b62\u6295\u653e" or suggestion == "\u5efa\u8bae\u505c\u6295"
        if quick_group == "no_conversion":
            return status == "\u6709\u66dd\u5149\u4f46\u662f\u6ca1\u6709\u8f6c\u5316"
        if quick_group == "no_ad_data":
            return status == "\u65e0\u5e7f\u544a\u6570\u636e"
        if quick_group == "unmatched":
            return status == "\u672a\u5339\u914d\u8ba2\u5355SKU"
        if quick_group == "low_roas":
            return total_ad_spend > 0 and roas < 1
        if quick_group == "low_profit":
            return total_sales > 0 and float(row.get("ad_cost_per_order", 0) or 0) > 0 and suggestion in {"\u5efa\u8bae\u964d\u9884\u7b97", "\u5efa\u8bae\u505c\u6295"}
        return True

    def _set_busy(self, busy: bool, text: str = ""):
        for btn in (
            self.btn_search,
            self.btn_apply_status,
            self.btn_reset,
            self.btn_import,
            self.btn_auto_import,
            self.btn_batches,
            self.btn_delete_batch,
            self.btn_allocate,
            self.btn_toggle_detail,
            self.btn_copy_key_info,
        ):
            btn.setEnabled(not busy)
        if text:
            self.status_label.setText(text)

    def _notify_pending_inbox_files(self):
        summary = self.ad_auto_import_service.get_pending_inbox_summary()
        count = int(summary.get("count", 0) or 0)
        if count <= 0:
            return
        self.status_label.setText(f"\u5e7f\u544a\u6536\u4ef6\u7bb1\u6709 {count} \u4e2a\u5f85\u5bfc\u5165\u6587\u4ef6")
        QMessageBox.information(
            self,
            "\u5f85\u5bfc\u5165\u5e7f\u544a\u6587\u4ef6",
            f"\u5e7f\u544a\u6536\u4ef6\u7bb1\u5f53\u524d\u6709 {count} \u4e2a\u5f85\u5bfc\u5165\u6587\u4ef6\u3002\n\n\u76ee\u5f55\uff1a{summary.get('inbox_dir', '')}\n\n\u4f60\u53ef\u4ee5\u76f4\u63a5\u70b9\u51fb\u201c\u81ea\u52a8\u5bfc\u5165\u6536\u4ef6\u7bb1\u201d\u3002",
        )

    def load_data(self):
        filters = self._current_filters()
        service_filters = {key: value for key, value in filters.items() if key not in {'suggestion', 'status_flag', 'quick_group'}}
        self.detail_rows = self.ad_service.get_ad_detail_rows(**service_filters)
        self.summary_rows = self.ad_service.get_ad_summary_rows(**service_filters)
        self._enrich_summary_rows_with_ad_metrics()

        status_filter = filters.get("status_flag", "")
        if status_filter:
            self.summary_rows = [row for row in self.summary_rows if row.get("status_flag", "") == status_filter]
        suggestion_filter = filters.get("suggestion", "")
        if suggestion_filter:
            self.summary_rows = [row for row in self.summary_rows if row.get("suggestion", "") == suggestion_filter]
        quick_group = filters.get("quick_group", "")
        if quick_group:
            self.summary_rows = [row for row in self.summary_rows if self._matches_quick_group(row, quick_group)]

        self._render_detail_table()
        self._render_summary_table()
        self._clear_info_panel()

        abnormal_count = len([row for row in self.summary_rows if row.get("status_flag") not in ("", "\u6b63\u5e38")])
        self.status_label.setText(
            f"\u5e7f\u544a\u660e\u7ec6 {len(self.detail_rows)} \u6761\uff0c\u5e7f\u544a\u6c47\u603b {len(self.summary_rows)} \u6761\uff0c\u5f02\u5e38SKU {abnormal_count} \u6761"
        )

    def _enrich_summary_rows_with_ad_metrics(self):
        detail_metrics = {}
        for row in self.detail_rows:
            key = self._summary_key(row)
            metric = detail_metrics.setdefault(
                key,
                {"impressions": 0.0, "clicks": 0.0, "ad_spend": 0.0, "ad_sales": 0.0, "ad_orders": 0.0},
            )
            metric["impressions"] += float(row.get("impressions", 0) or 0)
            metric["clicks"] += float(row.get("clicks", 0) or 0)
            metric["ad_spend"] += float(row.get("ad_spend", 0) or 0)
            metric["ad_sales"] += float(row.get("ad_sales", 0) or 0)
            metric["ad_orders"] += float(row.get("ad_orders", 0) or 0)

        for row in self.summary_rows:
            metric = detail_metrics.get(self._summary_key(row), {})
            impressions = float(metric.get("impressions", 0) or 0)
            clicks = float(metric.get("clicks", 0) or 0)
            ad_spend = float(row.get("total_ad_spend", metric.get("ad_spend", 0)) or 0)
            ad_sales = float(row.get("total_ad_sales", metric.get("ad_sales", 0)) or 0)
            ad_orders = float(row.get("total_ad_orders", metric.get("ad_orders", 0)) or 0)
            row["impressions"] = impressions
            row["clicks"] = clicks
            row["ctr"] = (clicks / impressions) if impressions > 0 else 0.0
            row["cvr"] = (ad_orders / clicks) if clicks > 0 else 0.0
            row["roas"] = (ad_sales / ad_spend) if ad_spend > 0 else 0.0

    @staticmethod
    def _make_item(display_value, sort_value=None) -> QTableWidgetItem:
        item = SortableTableWidgetItem(str(display_value))
        if sort_value is not None:
            item.setData(Qt.UserRole, sort_value)
        return item

    def _summary_row_from_table_row(self, row_index: int) -> dict | None:
        if row_index < 0:
            return None
        item = self.summary_table.item(row_index, 0)
        if item is None:
            return None
        row_key = item.data(Qt.UserRole + 1)
        if not row_key:
            return None
        return self.summary_row_map.get(tuple(row_key))

    @staticmethod
    def _get_suggestion_colors(suggestion: str):
        mapping = {
            "\u5efa\u8bae\u505c\u6295": ("#fecdca", "#b42318"),
            "\u5efa\u8bae\u964d\u9884\u7b97": ("#fef0c7", "#b54708"),
            "\u7ee7\u7eed\u6295\u653e": ("#dcfae6", "#067647"),
            "\u7a33\u5b9a\u6295\u653e": ("#ecfdf3", "#027a48"),
            "\u81ea\u7136\u5355\u7ef4\u62a4": ("#eff8ff", "#175cd3"),
            "\u7ee7\u7eed\u89c2\u5bdf": ("#f2f4f7", "#344054"),
            "\u5148\u8865\u5339\u914d": ("#fff7ed", "#c4320a"),
        }
        return mapping.get(suggestion, (None, None))

    @staticmethod
    def _get_status_colors(status_flag: str):
        mapping = {
            "\u505c\u6b62\u6295\u653e": ("#fecdca", "#b42318"),
            "\u6709\u66dd\u5149\u4f46\u662f\u6ca1\u6709\u8f6c\u5316": ("#fef3c7", "#b45309"),
            "\u65e0\u5e7f\u544a\u6570\u636e": ("#dbeafe", "#1d4ed8"),
            "\u672a\u5339\u914d\u8ba2\u5355SKU": ("#fff7ed", "#c2410c"),
        }
        return mapping.get(status_flag, (None, None))

    def _render_detail_table(self):
        self.detail_table.setSortingEnabled(False)
        self.detail_table.setRowCount(len(self.detail_rows))
        for row_idx, row in enumerate(self.detail_rows):
            values = [
                self._make_item(row.get("report_date", ""), row.get("report_date", "")),
                self._make_item(row.get("store_name", ""), row.get("store_name", "")),
                self._make_item(row.get("sku", ""), row.get("sku", "")),
                self._make_item(row.get("product_name_cn", ""), row.get("product_name_cn", "")),
                self._make_item(row.get("item_id", ""), row.get("item_id", "")),
                self._make_item(f"{float(row.get('ad_spend', 0) or 0):.2f}", float(row.get("ad_spend", 0) or 0)),
                self._make_item(f"{float(row.get('ad_sales', 0) or 0):.2f}", float(row.get("ad_sales", 0) or 0)),
                self._make_item(f"{float(row.get('ad_orders', 0) or 0):.2f}", float(row.get("ad_orders", 0) or 0)),
                self._make_item(f"{float(row.get('impressions', 0) or 0):.0f}", float(row.get("impressions", 0) or 0)),
                self._make_item(f"{float(row.get('clicks', 0) or 0):.0f}", float(row.get("clicks", 0) or 0)),
                self._make_item(f"{float(row.get('inventory_available_qty', 0) or 0):.2f}", float(row.get("inventory_available_qty", 0) or 0)),
                self._make_item(f"{float(row.get('inventory_inbound_units', 0) or 0):.2f}", float(row.get("inventory_inbound_units", 0) or 0)),
                self._make_item(row.get("ad_type", ""), row.get("ad_type", "")),
                self._make_item(row.get("source_file", ""), row.get("source_file", "")),
                self._make_item(row.get("batch_created_at", ""), row.get("batch_created_at", "")),
                self._make_item(row.get("allocation_status", ""), row.get("allocation_status", "")),
            ]
            for col_idx, item in enumerate(values):
                self.detail_table.setItem(row_idx, col_idx, item)
        self.detail_table.setSortingEnabled(True)

    def _render_summary_table(self):
        self.summary_table.setSortingEnabled(False)
        self.summary_table.setRowCount(len(self.summary_rows))
        self.summary_row_map = {}
        for row_idx, row in enumerate(self.summary_rows):
            row_key = self._summary_key(row)
            self.summary_row_map[row_key] = row
            values = [
                self._make_item(row.get("store_name", ""), row.get("store_name", "")),
                self._make_item(row.get("sku", ""), row.get("sku", "")),
                self._make_item(row.get("product_name_cn", ""), row.get("product_name_cn", "")),
                self._make_item(row.get("item_id", ""), row.get("item_id", "")),
                self._make_item(f"{float(row.get('impressions', 0) or 0):.0f}", float(row.get("impressions", 0) or 0)),
                self._make_item(f"{float(row.get('clicks', 0) or 0):.0f}", float(row.get("clicks", 0) or 0)),
                self._make_item(f"{float(row.get('ctr', 0) or 0):.2%}", float(row.get("ctr", 0) or 0)),
                self._make_item(f"{float(row.get('cvr', 0) or 0):.2%}", float(row.get("cvr", 0) or 0)),
                self._make_item(f"{float(row.get('roas', 0) or 0):.2f}", float(row.get("roas", 0) or 0)),
                self._make_item(f"{float(row.get('tacos', 0) or 0):.2%}", float(row.get("tacos", 0) or 0)),
                self._make_item(f"{float(row.get('ad_dependency', 0) or 0):.2%}", float(row.get("ad_dependency", 0) or 0)),
                self._make_item(f"{float(row.get('inventory_available_qty', 0) or 0):.2f}", float(row.get("inventory_available_qty", 0) or 0)),
                self._make_item(f"{float(row.get('inventory_inbound_units', 0) or 0):.2f}", float(row.get("inventory_inbound_units", 0) or 0)),
                self._make_item(f"{float(row.get('total_ad_spend', 0) or 0):.2f}", float(row.get("total_ad_spend", 0) or 0)),
                self._make_item(f"{float(row.get('total_ad_sales', 0) or 0):.2f}", float(row.get("total_ad_sales", 0) or 0)),
                self._make_item(f"{float(row.get('total_ad_orders', 0) or 0):.2f}", float(row.get("total_ad_orders", 0) or 0)),
                self._make_item(str(int(row.get("total_order_count", 0) or 0)), int(row.get("total_order_count", 0) or 0)),
                self._make_item(f"{float(row.get('total_units', 0) or 0):.2f}", float(row.get("total_units", 0) or 0)),
                self._make_item(f"{float(row.get('total_sales', 0) or 0):.2f}", float(row.get("total_sales", 0) or 0)),
                self._make_item(f"{float(row.get('ad_cost_per_order', 0) or 0):.4f}", float(row.get("ad_cost_per_order", 0) or 0)),
                self._make_item(row.get("status_flag", ""), row.get("status_flag", "")),
                self._make_item(row.get("suggestion", ""), row.get("suggestion", "")),
                self._make_item(row.get("action_detail", ""), row.get("action_detail", "")),
            ]
            for col_idx, item in enumerate(values):
                item.setData(Qt.UserRole + 1, row_key)
                self.summary_table.setItem(row_idx, col_idx, item)

            bg_color, fg_color = self._get_status_colors(row.get("status_flag", ""))
            if not bg_color and not fg_color:
                bg_color, fg_color = self._get_suggestion_colors(row.get("suggestion", ""))
            if bg_color or fg_color:
                for col_idx in range(self.summary_table.columnCount()):
                    item = self.summary_table.item(row_idx, col_idx)
                    if item is None:
                        continue
                    if bg_color:
                        item.setBackground(QColor(bg_color))
                    if fg_color:
                        item.setForeground(QColor(fg_color))

        self.summary_table.setSortingEnabled(True)

    def _clear_info_panel(self):
        self.info_title_label.setText("选中广告信息")
        for label in (
            self.info_store,
            self.info_sku,
            self.info_name_cn,
            self.info_item_id,
            self.info_status,
            self.info_suggestion,
            self.info_spend,
            self.info_sales,
            self.info_ad_orders,
            self.info_available,
            self.info_inbound,
            self.info_order_count,
            self.info_units,
            self.info_total_sales,
            self.info_tacos,
            self.info_dependency,
            self.info_roas,
            self.info_action,
        ):
            label.setText("-")

    def on_summary_selection_changed(self):
        selected_items = self.summary_table.selectedItems()
        if not selected_items:
            self._clear_info_panel()
            set_status_with_selection_summary(self.status_label, "", self.summary_table)
            return
        row_index = self.summary_table.currentRow()
        if row_index < 0:
            row_index = selected_items[0].row()
        row = self._summary_row_from_table_row(row_index)
        if not row:
            self._clear_info_panel()
            set_status_with_selection_summary(self.status_label, "", self.summary_table)
            return
        self.info_store.setText(str(row.get("store_name", "") or "-"))
        self.info_sku.setText(str(row.get("sku", "") or "-"))
        self.info_name_cn.setText(str(row.get("product_name_cn", "") or "-"))
        self.info_item_id.setText(str(row.get("item_id", "") or "-"))
        sku_text = str(row.get("sku", "") or "").strip()
        item_id_text = str(row.get("item_id", "") or "").strip()
        title_suffix = sku_text or item_id_text or "-"
        if sku_text and item_id_text:
            title_suffix = f"{sku_text} / {item_id_text}"
        self.info_title_label.setText(f"选中广告信息 · {title_suffix}")
        self.info_status.setText(str(row.get("status_flag", "") or "-"))
        self.info_suggestion.setText(str(row.get("suggestion", "") or "-"))
        self.info_roas.setText(f"{float(row.get('roas', 0) or 0):.2f}")
        self.info_tacos.setText(f"{float(row.get('tacos', 0) or 0):.2%}")
        self.info_dependency.setText(f"{float(row.get('ad_dependency', 0) or 0):.2%}")
        self.info_spend.setText(f"{float(row.get('total_ad_spend', 0) or 0):.2f}")
        self.info_sales.setText(f"{float(row.get('total_ad_sales', 0) or 0):.2f}")
        self.info_ad_orders.setText(f"{float(row.get('total_ad_orders', 0) or 0):.2f}")
        self.info_available.setText(f"{float(row.get('inventory_available_qty', 0) or 0):.2f}")
        self.info_inbound.setText(f"{float(row.get('inventory_inbound_units', 0) or 0):.2f}")
        self.info_order_count.setText(str(int(row.get("total_order_count", 0) or 0)))
        self.info_units.setText(f"{float(row.get('total_units', 0) or 0):.2f}")
        self.info_total_sales.setText(f"{float(row.get('total_sales', 0) or 0):.2f}")
        self.info_action.setText(str(row.get("action_detail", "") or "-"))
        set_status_with_selection_summary(
            self.status_label,
            f"\u5df2\u9009\u4e2d\u5e7f\u544aSKU\uff1a{row.get('sku', '') or row.get('item_id', '')}",
            self.summary_table,
        )

    def _copy_to_clipboard(self, value: str, label: str):
        text = str(value or "").strip()
        if not text or text == "-":
            QMessageBox.information(self, "\u63d0\u793a", f"\u5f53\u524d\u6ca1\u6709\u53ef\u590d\u5236\u7684{label}\u3002")
            return
        QApplication.clipboard().setText(text)
        self.status_label.setText(f"{label}\u5df2\u590d\u5236\uff1a{text}")

    def copy_selected_sku(self):
        self._copy_to_clipboard(self.info_sku.text(), "SKU")

    def copy_selected_item_id(self):
        self._copy_to_clipboard(self.info_item_id.text(), "Item ID")

    def copy_selected_key_info(self):
        selected = self.summary_table.selectedItems()
        if not selected:
            QMessageBox.information(self, "\u63d0\u793a", "\u8bf7\u5148\u9009\u4e2d\u4e00\u6761\u5e7f\u544a\u6c47\u603b\u8bb0\u5f55\u3002")
            return
        row_index = self.summary_table.currentRow()
        if row_index < 0:
            row_index = selected[0].row()
        row = self._summary_row_from_table_row(row_index)
        if not row:
            QMessageBox.information(self, "\u63d0\u793a", "\u5f53\u524d\u9009\u4e2d\u884c\u65e0\u6cd5\u89e3\u6790\u5bf9\u5e94\u7684\u5e7f\u544a\u8bb0\u5f55\u3002")
            return
        text = "\n".join(
            [
                f"\u5e97\u94fa\uff1a{row.get('store_name', '')}",
                f"SKU\uff1a{row.get('sku', '')}",
                f"\u4e2d\u6587\u540d\uff1a{row.get('product_name_cn', '')}",
                f"Item ID\uff1a{row.get('item_id', '')}",
                f"\u72b6\u6001\u6807\u8bb0\uff1a{row.get('status_flag', '')}",
                f"\u5efa\u8bae\uff1a{row.get('suggestion', '')}",
                f"ROAS\uff1a{float(row.get('roas', 0) or 0):.2f}",
                f"TACOS\uff1a{float(row.get('tacos', 0) or 0):.2%}",
                f"\u5e7f\u544a\u4f9d\u8d56\u5ea6\uff1a{float(row.get('ad_dependency', 0) or 0):.2%}",
                f"\u5f53\u524d\u53ef\u7528\u5e93\u5b58\uff1a{float(row.get('inventory_available_qty', 0) or 0):.2f}",
                f"\u5728\u9014\u5e93\u5b58\uff1a{float(row.get('inventory_inbound_units', 0) or 0):.2f}",
                f"\u5e7f\u544a\u82b1\u8d39\uff1a{float(row.get('total_ad_spend', 0) or 0):.2f}",
                f"\u5e7f\u544a\u9500\u552e\u989d\uff1a{float(row.get('total_ad_sales', 0) or 0):.2f}",
                f"\u5e7f\u544a\u8ba2\u5355\u6570\uff1a{float(row.get('total_ad_orders', 0) or 0):.2f}",
                f"SKU\u8ba2\u5355\u6570\uff1a{int(row.get('total_order_count', 0) or 0)}",
                f"SKU\u9500\u91cf\uff1a{float(row.get('total_units', 0) or 0):.2f}",
                f"SKU\u9500\u552e\u989d\uff1a{float(row.get('total_sales', 0) or 0):.2f}",
                f"\u539f\u56e0\u548c\u64cd\u4f5c\uff1a{row.get('action_detail', '')}",
            ]
        )
        QApplication.clipboard().setText(text)
        self.status_label.setText("\u5e7f\u544a\u5173\u952e\u4fe1\u606f\u5df2\u590d\u5236")

    def on_toggle_detail(self, checked: bool):
        self.detail_label.setVisible(checked)
        self.detail_table.setVisible(checked)
        self.btn_toggle_detail.setText("\u9690\u85cf\u5e7f\u544a\u660e\u7ec6" if checked else "\u663e\u793a\u5e7f\u544a\u660e\u7ec6")

    def on_reset_filters(self):
        self.store_combo.setCurrentIndex(0)
        self.start_date_input.setDate(QDate.currentDate().addDays(-7))
        self.end_date_input.setDate(QDate.currentDate())
        self.sku_input.clear()
        self.item_id_input.clear()
        self.status_combo.setCurrentIndex(0)
        self.suggestion_combo.setCurrentIndex(0)
        self.quick_group_filter_combo.setCurrentIndex(0)
        self.abnormal_only_checkbox.setChecked(False)
        self.load_data()

    def on_import_report(self):
        store_code = self.store_combo.currentData() or ""
        if not store_code:
            QMessageBox.warning(self, "\u63d0\u793a", "\u8bf7\u5148\u9009\u62e9\u9700\u8981\u5bfc\u5165\u7684\u5e97\u94fa\u3002")
            return
        store_name = self.store_combo.currentText().split(" (")[0]
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "\u9009\u62e9\u5e7f\u544a\u62a5\u8868",
            "",
            "\u5e7f\u544a\u62a5\u8868 (*.csv *.xlsx *.xls);;CSV Files (*.csv);;Excel Files (*.xlsx *.xls)",
        )
        if not file_path:
            return
        try:
            result = self.ad_service.import_ad_report(file_path, store_code, store_name)
            message = (
                f"\u5e7f\u544a\u62a5\u8868\u5bfc\u5165\u5b8c\u6210\uff1a\u65b0\u589e {result.get('inserted_count', 0)} \u6761\uff0c"
                f"\u6279\u6b21 {result.get('batch_id', '')}\uff0c"
                f"\u533a\u95f4 {result.get('start_date', '')} \u81f3 {result.get('end_date', '')}"
            )
            QMessageBox.information(self, "\u5bfc\u5165\u5b8c\u6210", message)
            self.status_label.setText(message)
            self.load_data()
        except Exception as exc:
            QMessageBox.critical(self, "\u5bfc\u5165\u5931\u8d25", str(exc))
            self.status_label.setText(f"\u5e7f\u544a\u62a5\u8868\u5bfc\u5165\u5931\u8d25\uff1a{exc}")

    def on_auto_import_inbox(self):
        self._set_busy(True, "\u6b63\u5728\u626b\u63cf\u5e7f\u544a\u6536\u4ef6\u7bb1\u5e76\u81ea\u52a8\u5165\u5e93...")

        def task():
            return self.ad_auto_import_service.auto_import_inbox()

        def on_success(result):
            if not result.get("success", True):
                message = result.get("message", "Ad inbox import is already running.")
                QMessageBox.warning(self, "\u81ea\u52a8\u5bfc\u5165\u5df2\u5728\u8fd0\u884c", message)
                self.status_label.setText(message)
                return
            detail_lines = []
            failed_lines = []
            for item in result.get("details", [])[:12]:
                store_text = item.get("store_code") or "\u672a\u8bc6\u522b\u5e97\u94fa"
                line = f"[{item.get('status')}] {store_text} | {item.get('file_name')} | {item.get('message')}"
                detail_lines.append(line)
                if item.get("status") == "failed":
                    failed_lines.append(line)
            message = result.get("message", "")
            if detail_lines:
                message = f"{message}\n\n" + "\n".join(detail_lines)
            if failed_lines:
                failed_message = (
                    f"{result.get('message', '')}\n\n"
                    f"\u4ee5\u4e0b\u6587\u4ef6\u5bfc\u5165\u5931\u8d25\uff0c\u8bf7\u6309\u539f\u56e0\u5904\u7406\u540e\u91cd\u65b0\u653e\u5165\u6536\u4ef6\u7bb1\uff1a\n"
                    + "\n".join(failed_lines)
                )
                QMessageBox.warning(self, "\u81ea\u52a8\u5bfc\u5165\u5b58\u5728\u5931\u8d25", failed_message)
            else:
                QMessageBox.information(self, "\u81ea\u52a8\u5bfc\u5165\u5b8c\u6210", message)
            self.status_label.setText(result.get("message", "\u81ea\u52a8\u5bfc\u5165\u5b8c\u6210"))
            self.load_data()

        def on_error(message: str):
            QMessageBox.critical(self, "\u81ea\u52a8\u5bfc\u5165\u5931\u8d25", message)
            self.status_label.setText(f"\u5e7f\u544a\u6536\u4ef6\u7bb1\u81ea\u52a8\u5bfc\u5165\u5931\u8d25\uff1a{message}")

        self.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_finished=lambda: self._set_busy(False),
        )

    def _select_batch_dialog(self) -> str:
        store_code = self.store_combo.currentData() or ""
        batches = self.ad_service.get_import_batches(store_code)
        if not batches:
            QMessageBox.information(self, "\u63d0\u793a", "\u5f53\u524d\u6761\u4ef6\u4e0b\u6ca1\u6709\u53ef\u7528\u5bfc\u5165\u6279\u6b21\u3002")
            return ""

        expired_batches = [batch for batch in batches if int(batch.get("batch_is_expired", 0) or 0) == 1]
        other_batches = [batch for batch in batches if int(batch.get("batch_is_expired", 0) or 0) != 1]
        expired_batches.sort(key=lambda batch: str(batch.get("created_at", "")), reverse=True)
        other_batches.sort(key=lambda batch: str(batch.get("created_at", "")), reverse=True)
        batches = expired_batches + other_batches

        dialog = QDialog(self)
        dialog.setWindowTitle("\u9009\u62e9\u5bfc\u5165\u6279\u6b21")
        dialog.resize(680, 420)
        layout = QVBoxLayout(dialog)
        list_widget = QListWidget()
        for batch in batches:
            label = (
                f"{batch['batch_id']} | {batch.get('batch_status', 'active')} | {batch['store_name']} | {batch['source_file']} | "
                f"{batch['start_date']} \u81f3 {batch['end_date']} | {batch['row_count']} \u884c"
            )
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, batch["batch_id"])
            list_widget.addItem(item)
        layout.addWidget(list_widget)
        for index, batch in enumerate(batches):
            if int(batch.get("batch_is_expired", 0) or 0) == 1:
                list_widget.setCurrentRow(index)
                break

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        layout.addWidget(buttons)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)

        if dialog.exec() != QDialog.Accepted or list_widget.currentItem() is None:
            return ""
        return str(list_widget.currentItem().data(Qt.UserRole) or "")

    def on_view_batches(self):
        store_code = self.store_combo.currentData() or ""
        batches = self.ad_service.get_import_batches(store_code)
        if not batches:
            QMessageBox.information(self, "\u63d0\u793a", "\u5f53\u524d\u6761\u4ef6\u4e0b\u6ca1\u6709\u5bfc\u5165\u6279\u6b21\u3002")
            return
        lines = []
        for batch in batches[:20]:
            lines.append(
                f"{batch['batch_id']} | {batch.get('batch_status', 'active')} | {batch['store_name']} | {batch['source_file']} | "
                f"{batch['start_date']} \u81f3 {batch['end_date']} | {batch['row_count']} \u884c | {batch['created_at']}"
            )
        QMessageBox.information(self, "\u5bfc\u5165\u6279\u6b21", "\n".join(lines))

    def on_delete_batch(self):
        batch_id = self._select_batch_dialog()
        if not batch_id:
            return
        reply = QMessageBox.question(
            self,
            "\u5220\u9664\u786e\u8ba4",
            f"\u786e\u5b9a\u5220\u9664\u5bfc\u5165\u6279\u6b21 {batch_id} \u5417\uff1f\n\u8fd9\u53ea\u4f1a\u5220\u9664\u5e7f\u544a\u539f\u59cb\u6570\u636e\uff0c\u4e0d\u4f1a\u81ea\u52a8\u56de\u6eda\u5df2\u7ecf\u5199\u5165\u8ba2\u5355\u7684\u5e7f\u544a\u6210\u672c\u3002",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return
        try:
            result = self.ad_service.delete_import_batch(batch_id)
            QMessageBox.information(self, "\u5220\u9664\u5b8c\u6210", result["message"])
            self.status_label.setText(result["message"])
            self.load_data()
        except Exception as exc:
            QMessageBox.critical(self, "\u5220\u9664\u5931\u8d25", str(exc))
            self.status_label.setText(f"\u5220\u9664\u5e7f\u544a\u6279\u6b21\u5931\u8d25\uff1a{exc}")

    def on_allocate_cost(self):
        filters = self._current_filters()
        if not filters["store_code"]:
            QMessageBox.warning(self, "\u63d0\u793a", "\u8bf7\u5148\u9009\u62e9\u9700\u8981\u6267\u884c\u5206\u644a\u7684\u5e97\u94fa\u3002")
            return
        self._set_busy(True, "\u6b63\u5728\u6267\u884c\u5e7f\u544a\u6210\u672c\u5206\u644a...")

        def task():
            return self.ad_service.apply_ad_cost_allocation(
                store_code=filters["store_code"],
                start_date=filters["start_date"],
                end_date=filters["end_date"],
                sku_keyword=filters["sku_keyword"],
                item_id_keyword=filters["item_id_keyword"],
            )

        def on_success(result):
            message = result.get("message", "")
            focus_skus = result.get("focus_skus", [])
            if focus_skus:
                focus_lines = []
                for item in focus_skus[:5]:
                    sku_text = item.get("sku") or item.get("item_id") or "-"
                    focus_lines.append(
                        f"{sku_text} | {item.get('status_flag', '')} | \u5e7f\u544a\u82b1\u8d39 {float(item.get('total_ad_spend', 0) or 0):.2f}"
                    )
                message = f"{message}\n\n\u91cd\u70b9\u5173\u6ce8SKU\uff1a\n" + "\n".join(focus_lines)
            QMessageBox.information(self, "\u5206\u644a\u5b8c\u6210", message)
            self.status_label.setText(result.get("message", "\u5e7f\u544a\u6210\u672c\u5206\u644a\u5b8c\u6210"))
            self.load_data()

        def on_error(message: str):
            QMessageBox.critical(self, "\u5206\u644a\u5931\u8d25", message)
            self.status_label.setText(f"\u5e7f\u544a\u6210\u672c\u5206\u644a\u5931\u8d25\uff1a{message}")

        self.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_finished=lambda: self._set_busy(False),
        )
