import sys
from pathlib import Path

if __package__ in (None, ""):
    project_root = Path(__file__).resolve().parents[2]
    if str(project_root) not in sys.path:
        sys.path.insert(0, str(project_root))

from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QPushButton,
    QLabel,
    QMessageBox,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QHeaderView,
    QComboBox,
    QAbstractItemView,
    QDateEdit,
    QPlainTextEdit,
    QInputDialog,
    QMenu,
    QDialog,
    QListWidget,
    QListWidgetItem,
    QDialogButtonBox,
    QStackedWidget,
)
from PySide6.QtCore import Qt, QDate, QTimer, QEvent
from PySide6.QtGui import QKeySequence

from app.services.import_service import ImportService
from app.services.order_service import OrderService
from app.services.store_service import StoreService
from app.services.export_service import ExportService
from app.services.sku_service import SkuService
from app.services.order_edit_service import OrderEditService
from app.controllers.order_actions_controller import OrderActionsController
from app.controllers.order_detail_controller import OrderDetailController
from app.controllers.order_detail_panel_controller import OrderDetailPanelController
from app.controllers.order_page_controller import OrderPageController
from app.ui.table_controller import TableController
from app.ui.task_runner import TaskRunner
from app.ui.theme import mark_important_entry
from app.ui.selection_summary import set_status_with_selection_summary
from app.ui.dashboard_widget import DashboardWidget
from app.ui.display_name_map import field_label, text_label


class MainWindow(QMainWindow):
    REPORT_GROUP_OPTIONS = [
        "",
        "\u5851\u6728+\u94c1\u8e0f\u811a\u51f3",
        "\u5957\u4e09",
        "VTL\u5496\u5561\u62bd\u5c49",
        "KD\u5496\u5561\u62bd\u5c49",
        "\u732b\u7802\u76c6",
        "\u732b\u67f1",
        "\u7b11\u8138\u8e0f\u811a\u51f3",
        "\u66f2\u9762\u732b\u722c\u6d45\u8272",
        "\u66f2\u9762\u732b\u722c\u6df1\u8272",
        "\u8001\u6b3e\u5251\u9ebb\u7cfb\u5217",
        "\u540a\u5e8a\u7ec4\u5408",
        "\u4e91\u6735\u65b9\u5f62\u732b\u7a9d",
        "\u5531\u7247\u7bee \u6302\u5899+\u8001\u6b3e 1p+2p",
        "\u676f\u57ab1p+4p+6p \u989c\u8272",
        "\u53cc\u94a91p+4p \u989c\u8272",
        "\u524d\u81c2\u540a\u5e26",
        "\u9a6c\u69fd\u7bee\u52a0\u57ab",
        "\u5851\u6728\u8fb9\u684c",
        "\u5582\u98df\u5c0f\u5c4b",
        "\u9a6c\u69fd\u94a9\u5b50",
        "\u82b1\u56ed\u56f4\u680f",
        "\u8001\u6b3e\u732b\u722c",
    ]


    def __init__(self):
        super().__init__()
        self.setWindowTitle("Walmart Order ERP Lite v1 - \u591a\u5e97\u94fa\u7248")
        self.resize(1950, 980)
        self._adjust_window_position()

        self.import_service = None
        self.order_service = None
        self.store_service = None
        self.export_service = None
        self.sku_service = None
        self.order_edit_service = None
        self.task_runner = TaskRunner(self)
        self.inventory_window = None
        self.order_sync_window = None
        self.sku_window = None
        self.ad_window = None
        self.replenishment_plan_window = None
        self.orders_page = None
        self.orders_page_initialized = False
        self.sku_analysis_widget = None
        self.alert_settings_widget = None

        self.current_selected_store_code = ""
        self.current_selected_platform_order_id = ""
        self.current_selected_sku = ""
        self.current_selected_product_id = ""
        self.current_selected_line_no = ""
        self.order_rows = []
        self.order_numeric_columns = {12, 13, 14, 17, 18, 19, 20, 21}
        self.order_date_columns = {2, 3, 4}
        self.order_table_controller = TableController(page_size=100)
        self.order_column_keys = [
            "store_name",
            "order_type",
            "payment_time",
            "ship_deadline",
            "ship_time",
            "platform_order_id",
            "purchase_order_id",
            "sku",
            "product_group",
            "product_id",
            "product_name",
            "recipient_info",
            "unit_price",
            "quantity",
            "item_amount",
            "shipping_method",
            "tracking_number",
            "order_total_amount",
            "product_cost_usd",
            "total_cost_usd",
            "estimated_profit",
            "estimated_margin",
        ]
        self.order_header_labels = [
            field_label("store_name"),
            field_label("order_type"),
            field_label("payment_time"),
            field_label("ship_deadline"),
            field_label("ship_time"),
            field_label("platform_order_id"),
            field_label("purchase_order_id"),
            field_label("sku"),
            field_label("product_group"),
            field_label("product_id"),
            field_label("product_name"),
            field_label("recipient_info"),
            field_label("unit_price"),
            field_label("quantity"),
            field_label("item_amount"),
            field_label("shipping_method"),
            field_label("tracking_number"),
            field_label("order_total_amount"),
            field_label("line_product_cost_usd"),
            field_label("total_cost_usd"),
            field_label("estimated_profit"),
            field_label("estimated_margin"),
        ]

        self.order_page_controller = OrderPageController(self)
        self.order_actions_controller = OrderActionsController(self)
        self.order_detail_panel_controller = OrderDetailPanelController(self)
        self.order_detail_controller = OrderDetailController(self, self.order_detail_panel_controller)

        self._build_ui()

    def _ensure_order_services(self):
        if self.import_service is None:
            self.import_service = ImportService()
        if self.order_service is None:
            self.order_service = OrderService()
        if self.store_service is None:
            self.store_service = StoreService()
        if self.export_service is None:
            self.export_service = ExportService()
        if self.sku_service is None:
            self.sku_service = SkuService()
        if self.order_edit_service is None:
            self.order_edit_service = OrderEditService()

    def _adjust_window_position(self):
        screen = QApplication.primaryScreen()
        if screen is None:
            return

        available = screen.availableGeometry()
        target_width = min(max(available.width() - 40, 1200), 1950)
        target_height = min(max(available.height() - 60, 760), 980)
        self.resize(target_width, target_height)

        x = available.x() + max(20, (available.width() - target_width) // 2)
        y = available.y() + max(20, (available.height() - target_height) // 2)
        self.move(x, y)

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)

        main_layout = QVBoxLayout(central)

        nav_layout = QHBoxLayout()
        self.btn_nav_dashboard = QPushButton(text_label("dashboard"))
        self.btn_nav_orders = QPushButton(text_label("orders"))
        self.btn_nav_ads = QPushButton(text_label("ads"))
        self.btn_nav_inventory = QPushButton(text_label("inventory"))
        self.btn_nav_sku = QPushButton(text_label("sku_management"))
        self.btn_nav_sku_analysis = QPushButton(text_label("sku_analysis"))
        self.btn_nav_replenishment = QPushButton("WFS备货计划")
        self.btn_nav_alert_settings = QPushButton("预警设置")
        for button in (
            self.btn_nav_dashboard,
            self.btn_nav_orders,
            self.btn_nav_ads,
            self.btn_nav_inventory,
            self.btn_nav_sku,
            self.btn_nav_sku_analysis,
            self.btn_nav_replenishment,
            self.btn_nav_alert_settings,
        ):
            button.setMinimumHeight(34)
            button.setMinimumWidth(130)
            nav_layout.addWidget(button)
            mark_important_entry(button)
        nav_layout.addStretch()
        main_layout.addLayout(nav_layout)

        self.content_stack = QStackedWidget()
        main_layout.addWidget(self.content_stack, 1)

        self.dashboard_widget = DashboardWidget()
        self.content_stack.addWidget(self.dashboard_widget)
        self.content_stack.setCurrentWidget(self.dashboard_widget)

        self.btn_nav_dashboard.clicked.connect(lambda: self.content_stack.setCurrentWidget(self.dashboard_widget))
        self.btn_nav_orders.clicked.connect(self._show_orders_page)
        self.btn_nav_ads.clicked.connect(self.on_open_ad_window)
        self.btn_nav_inventory.clicked.connect(self.on_open_inventory_window)
        self.btn_nav_sku.clicked.connect(self.on_open_sku_window)
        self.btn_nav_sku_analysis.clicked.connect(self._show_sku_analysis_page)
        self.btn_nav_replenishment.clicked.connect(self.on_open_replenishment_plan_window)
        self.btn_nav_alert_settings.clicked.connect(self._show_alert_settings_page)

    def _show_alert_settings_page(self):
        if self.alert_settings_widget is None:
            from app.ui.alert_settings_window import AlertSettingsWindow

            self.alert_settings_widget = AlertSettingsWindow()
            self.content_stack.addWidget(self.alert_settings_widget)
        self.content_stack.setCurrentWidget(self.alert_settings_widget)

    def _show_sku_analysis_page(self):
        if self.sku_analysis_widget is None:
            from app.ui.sku_analysis_window import SkuAnalysisWindow

            self.sku_analysis_widget = SkuAnalysisWindow()
            self.content_stack.addWidget(self.sku_analysis_widget)
        self.content_stack.setCurrentWidget(self.sku_analysis_widget)
        if not getattr(self.sku_analysis_widget, "_loaded_once", False):
            QTimer.singleShot(0, self._load_sku_analysis_page)

    def _load_sku_analysis_page(self):
        if self.sku_analysis_widget is None:
            return
        try:
            self.sku_analysis_widget.load_data()
        except Exception as exc:
            QMessageBox.critical(self, "SKU分析加载失败", str(exc))

    def _show_orders_page(self):
        self._ensure_orders_page()
        self.content_stack.setCurrentWidget(self.orders_page)
        if not self.order_rows:
            self.load_orders()

    def _ensure_orders_page(self):
        if self.orders_page_initialized:
            return
        self._ensure_order_services()

        self.orders_page = QWidget()
        orders_layout = QVBoxLayout(self.orders_page)
        self.content_stack.addWidget(self.orders_page)

        top_bar = QHBoxLayout()
        self.btn_sync_stores = QPushButton("\u540c\u6b65\u5e97\u94fa\u914d\u7f6e")
        self.btn_import = QPushButton("\u624b\u52a8\u5bfc\u5165\u8ba2\u5355\u6587\u4ef6")
        self.btn_order_sync = QPushButton("Walmart\u8ba2\u5355\u540c\u6b65")
        self.btn_import_tracking = QPushButton("\u624b\u52a8\u5bfc\u5165\u8ddf\u8e2a\u53f7")
        self.btn_sku_manage = QPushButton("SKU\u6570\u636e\u7ba1\u7406")
        self.btn_ad_manage = QPushButton("\u5e7f\u544a\u6570\u636e\u7ba1\u7406")
        self.btn_export = QPushButton("\u5bfc\u51fa\u6807\u51c6\u8ba2\u5355\u8868")
        self.btn_inventory = QPushButton("\u5e93\u5b58\u7ba1\u7406")

        self.store_filter_combo = QComboBox()
        self.store_filter_combo.setMinimumWidth(220)

        self.start_date_input = QDateEdit()
        self.start_date_input.setCalendarPopup(True)
        self.start_date_input.setDisplayFormat("yyyy-MM-dd")
        self.start_date_input.setDate(QDate.currentDate().addDays(-9))
        self.start_date_input.setMinimumWidth(130)

        self.end_date_input = QDateEdit()
        self.end_date_input.setCalendarPopup(True)
        self.end_date_input.setDisplayFormat("yyyy-MM-dd")
        self.end_date_input.setDate(QDate.currentDate())
        self.end_date_input.setMinimumWidth(130)

        self.report_group_filter_combo = QComboBox()
        self.report_group_filter_combo.setMinimumWidth(180)
        self.report_group_filter_combo.addItem("\u5168\u90e8\u6c47\u62a5\u5206\u7ec4", "")
        for option in self.REPORT_GROUP_OPTIONS:
            if option:
                self.report_group_filter_combo.addItem(option, option)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("\u8f93\u5165\u5e73\u53f0\u5355\u53f7 / SKU / \u54c1\u540d / \u6536\u4ef6\u4eba / \u8ba2\u5355\u5546\u54c1ID / \u4ea7\u54c1ID")

        self.btn_search = QPushButton("\u641c\u7d22")
        self.btn_refresh = QPushButton("\u5237\u65b0")
        self.btn_clear_date = QPushButton("\u6309\u65e5\u671f\u7b5b\u9009")

        top_bar.addWidget(self.btn_order_sync)
        top_bar.addWidget(self.btn_export)
        top_bar.addSpacing(16)
        top_bar.addWidget(QLabel("\u5e97\u94fa\uff1a"))
        top_bar.addWidget(self.store_filter_combo)
        top_bar.addSpacing(12)
        top_bar.addWidget(QLabel("\u5f00\u59cb\uff1a"))
        top_bar.addWidget(self.start_date_input)
        top_bar.addWidget(QLabel("\u7ed3\u675f\uff1a"))
        top_bar.addWidget(self.end_date_input)
        top_bar.addWidget(self.btn_clear_date)
        top_bar.addSpacing(12)
        top_bar.addWidget(QLabel("\u67e5\u8be2\uff1a"))
        top_bar.addWidget(self.search_input)
        top_bar.addWidget(self.btn_search)
        top_bar.addWidget(self.btn_refresh)
        orders_layout.addLayout(top_bar)

        self.overdue_warning_label = QLabel("\u8d852\u5929\u672a\u4e0a\u4f20\u8ddf\u8e2a\u53f7\uff1a0\u5355")
        self.overdue_warning_label.setStyleSheet("color: #b42318; font-weight: 600;")
        orders_layout.addWidget(self.overdue_warning_label)

        pager_layout = QHBoxLayout()
        self.btn_prev_page = QPushButton("\u4e0a\u4e00\u9875")
        self.btn_next_page = QPushButton("\u4e0b\u4e00\u9875")
        self.order_page_label = QLabel("\u7b2c 1 / 1 \u9875")
        pager_layout.addStretch()
        pager_layout.addWidget(self.btn_prev_page)
        pager_layout.addWidget(self.order_page_label)
        pager_layout.addWidget(self.btn_next_page)
        pager_layout.addStretch()
        orders_layout.addLayout(pager_layout)

        content_layout = QHBoxLayout()
        orders_layout.addLayout(content_layout)

        self.order_table = QTableWidget()
        self.order_table.setColumnCount(len(self.order_header_labels))
        self.order_table.setHorizontalHeaderLabels(self.order_header_labels)
        header = self.order_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.sectionClicked.connect(self.on_order_header_clicked)
        header.setContextMenuPolicy(Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self.on_order_header_menu)
        self.order_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.order_table.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.order_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.order_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.order_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.order_table.setAlternatingRowColors(True)
        self.order_table.setWordWrap(False)
        self.order_table.installEventFilter(self)
        for col, width in {
            0: 140, 1: 110, 2: 160, 3: 160, 4: 140, 5: 160, 6: 160,
            7: 140, 8: 140, 9: 120, 10: 260, 11: 360, 12: 90, 13: 70,
            14: 100, 15: 120, 16: 180, 17: 110, 18: 110, 19: 110,
            20: 110, 21: 110,
        }.items():
            self.order_table.setColumnWidth(col, width)

        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        self.detail_text = QTextEdit()
        self.detail_text.setReadOnly(True)
        right_layout.addWidget(QLabel("\u8ba2\u5355\u8be6\u60c5"))
        right_layout.addWidget(self.detail_text, 5)
        right_layout.addWidget(QLabel("\u8ba2\u5355\u4fee\u6b63"))

        self.edit_tracking_input = QLineEdit()
        self.edit_tracking_input.setPlaceholderText("\u8ddf\u8e2a\u53f7")
        self.edit_shipping_method_input = QLineEdit()
        self.edit_shipping_method_input.setPlaceholderText("\u7269\u6d41\u65b9\u5f0f")
        self.edit_seller_tail_shipping_input = QLineEdit()
        self.edit_seller_tail_shipping_input.setPlaceholderText("\u81ea\u53d1\u8d27\u5c3e\u7a0b\u8986\u76d6\uff08USD\uff0c\u53ef\u9009\uff09")
        self.edit_exception_combo = QComboBox()
        self.edit_exception_combo.addItem("\u5426", 0)
        self.edit_exception_combo.addItem("\u662f", 1)
        self.edit_exception_remark_input = QPlainTextEdit()
        self.edit_exception_remark_input.setPlaceholderText("\u5f02\u5e38\u5907\u6ce8")
        self.edit_exception_remark_input.setFixedHeight(100)

        self.selected_sku_value = QLineEdit()
        self.selected_sku_value.setReadOnly(True)
        self.selected_product_id_value = QLineEdit()
        self.selected_product_id_value.setReadOnly(True)
        self.selected_line_no_value = QLineEdit()
        self.selected_line_no_value.setReadOnly(True)

        self.btn_copy_sku = QPushButton("\u590d\u5236")
        self.btn_copy_product_id = QPushButton("\u590d\u5236")
        self.btn_copy_line_no = QPushButton("\u590d\u5236")
        for btn in (self.btn_copy_sku, self.btn_copy_product_id, self.btn_copy_line_no):
            btn.setFixedWidth(60)

        sku_row = QHBoxLayout()
        sku_row.addWidget(self.selected_sku_value)
        sku_row.addWidget(self.btn_copy_sku)
        product_id_row = QHBoxLayout()
        product_id_row.addWidget(self.selected_product_id_value)
        product_id_row.addWidget(self.btn_copy_product_id)
        line_no_row = QHBoxLayout()
        line_no_row.addWidget(self.selected_line_no_value)
        line_no_row.addWidget(self.btn_copy_line_no)

        self.btn_save_correction = QPushButton("\u4fdd\u5b58\u8ba2\u5355\u4fee\u6b63")
        for label, widget in (
            ("\u8ddf\u8e2a\u53f7", self.edit_tracking_input),
            ("\u7269\u6d41\u65b9\u5f0f", self.edit_shipping_method_input),
            ("\u81ea\u53d1\u8d27\u5c3e\u7a0b\u8986\u76d6\uff08USD\uff09", self.edit_seller_tail_shipping_input),
            ("\u662f\u5426\u5f02\u5e38", self.edit_exception_combo),
            ("\u5f02\u5e38\u5907\u6ce8", self.edit_exception_remark_input),
        ):
            right_layout.addWidget(QLabel(label))
            right_layout.addWidget(widget)
        right_layout.addWidget(QLabel("SKU"))
        right_layout.addLayout(sku_row)
        right_layout.addWidget(QLabel("\u4ea7\u54c1ID"))
        right_layout.addLayout(product_id_row)
        right_layout.addWidget(QLabel(field_label("platform_order_id")))
        right_layout.addLayout(line_no_row)
        right_layout.addWidget(self.btn_save_correction)
        right_layout.addStretch()

        content_layout.addWidget(self.order_table, 8)
        content_layout.addWidget(right_panel, 4)

        bottom_manage_bar = QHBoxLayout()
        bottom_manage_bar.addStretch()
        bottom_manage_bar.addWidget(self.btn_sync_stores)
        bottom_manage_bar.addWidget(self.btn_import)
        bottom_manage_bar.addWidget(self.btn_import_tracking)
        bottom_manage_bar.addWidget(self.btn_inventory)
        bottom_manage_bar.addWidget(self.btn_sku_manage)
        bottom_manage_bar.addWidget(self.btn_ad_manage)
        orders_layout.addLayout(bottom_manage_bar)

        self.status_label = QLabel("\u5c31\u7eea")
        self.status_label.setAlignment(Qt.AlignLeft)
        orders_layout.addWidget(self.status_label)

        self.btn_sync_stores.clicked.connect(self.on_sync_stores)
        self.btn_import.clicked.connect(self.on_import_orders)
        self.btn_order_sync.clicked.connect(self.on_open_order_sync_window)
        self.btn_import_tracking.clicked.connect(self.on_import_tracking_numbers)
        self.btn_sku_manage.clicked.connect(self.on_open_sku_window)
        self.btn_ad_manage.clicked.connect(self.on_open_ad_window)
        self.btn_export.clicked.connect(self.on_export_standard_orders)
        self.btn_inventory.clicked.connect(self.on_open_inventory_window)
        self.btn_search.clicked.connect(self.on_search)
        self.btn_refresh.clicked.connect(self.load_orders)
        self.btn_clear_date.clicked.connect(self.on_filter_date)
        self.btn_prev_page.clicked.connect(self.on_prev_order_page)
        self.btn_next_page.clicked.connect(self.on_next_order_page)
        self.btn_save_correction.clicked.connect(self.on_save_order_correction)
        self.btn_copy_sku.clicked.connect(self.on_copy_selected_sku)
        self.btn_copy_product_id.clicked.connect(self.on_copy_selected_product_id)
        self.btn_copy_line_no.clicked.connect(self.on_copy_selected_line_no)
        self.store_filter_combo.currentIndexChanged.connect(self.load_orders)
        self.report_group_filter_combo.currentIndexChanged.connect(self.load_orders)
        self.order_table.itemSelectionChanged.connect(self.on_order_selected)

        for button in (
            self.btn_order_sync,
            self.btn_inventory,
            self.btn_sku_manage,
            self.btn_ad_manage,
        ):
            mark_important_entry(button)

        self.orders_page_initialized = True
        self.order_detail_panel_controller.reset_selection()
        self.load_store_options()
        QTimer.singleShot(0, self.initialize_store_data_async)

    def initialize_store_data(self):
        try:
            self.store_service.sync_stores_to_db()
        except Exception as e:
            QMessageBox.warning(self, "\u63d0\u793a", f"\u521d\u59cb\u5316\u5e97\u94fa\u914d\u7f6e\u5931\u8d25\uff1a{e}")

    def initialize_store_data_async(self):
        self.status_label.setText("正在同步店铺配置...")

        def task():
            self._ensure_order_services()
            return self.store_service.sync_stores_to_db()

        def on_success(_count):
            self.load_store_options()
            if not self.order_rows:
                self.load_orders()

        def on_error(message: str):
            self.status_label.setText(f"店铺配置同步失败：{message}")

        self.task_runner.run(task, on_success=on_success, on_error=on_error)

    def load_store_options(self):
        self._ensure_orders_page()
        self._ensure_order_services()
        self.store_filter_combo.blockSignals(True)
        self.store_filter_combo.clear()
        self.store_filter_combo.addItem("\u5168\u90e8\u5e97\u94fa", "")

        try:
            stores = self.store_service.get_store_list()
            for store in stores:
                label = f"{store['store_name']} ({store['store_code']})"
                self.store_filter_combo.addItem(label, store["store_code"])
        finally:
            self.store_filter_combo.blockSignals(False)

    def get_current_store(self):
        if not self.orders_page_initialized:
            return "", ""
        store_code = self.store_filter_combo.currentData()
        store_text = self.store_filter_combo.currentText()

        if not store_code:
            return "", ""

        if " (" in store_text:
            store_name = store_text.split(" (")[0]
        else:
            store_name = store_text

        return store_code, store_name

    def get_date_range(self):
        if not self.orders_page_initialized:
            today = QDate.currentDate()
            return today.addDays(-9).toString("yyyy-MM-dd"), today.toString("yyyy-MM-dd")
        start_date = self.start_date_input.date().toString("yyyy-MM-dd")
        end_date = self.end_date_input.date().toString("yyyy-MM-dd")
        return start_date, end_date

    def on_filter_date(self):
        self.load_orders()

    def on_sync_stores(self):
        self.order_actions_controller.on_sync_stores()

    def on_import_orders(self):
        self.order_actions_controller.on_import_orders()

    def on_import_tracking_numbers(self):
        self.order_actions_controller.on_import_tracking_numbers()

    def on_export_standard_orders(self):
        self.order_actions_controller.on_export_standard_orders()

    def on_search(self):
        self.load_orders()

    def _set_order_actions_enabled(self, enabled: bool):
        if not self.orders_page_initialized:
            return
        for btn in (
            self.btn_import,
            self.btn_order_sync,
            self.btn_import_tracking,
            self.btn_export,
            self.btn_search,
            self.btn_refresh,
            self.btn_clear_date,
            self.btn_prev_page,
            self.btn_next_page,
            self.btn_save_correction,
            self.btn_copy_sku,
            self.btn_copy_product_id,
            self.btn_copy_line_no,
        ):
            btn.setEnabled(enabled)

    def on_open_inventory_window(self):
        self.order_actions_controller.on_open_inventory_window()

    def on_open_order_sync_window(self):
        self.order_actions_controller.on_open_order_sync_window()

    def on_open_ad_window(self):
        self.order_actions_controller.on_open_ad_window()

    def on_open_sku_window(self):
        self.order_actions_controller.on_open_sku_window()

    def on_open_replenishment_plan_window(self):
        self.order_actions_controller.on_open_replenishment_plan_window()

    def load_orders(self):
        self._ensure_orders_page()
        self._ensure_order_services()
        self.order_detail_panel_controller.reset_selection()
        self.order_page_controller.load_orders()

    def refresh_order_table(self):
        self.order_page_controller.refresh_order_table()

    def _get_filtered_sorted_order_rows(self) -> list[dict]:
        return self.order_page_controller.get_filtered_sorted_order_rows()

    def _get_order_cell_value(self, row: dict, col_idx: int):
        return self.order_page_controller._get_order_cell_value(row, col_idx)

    def _get_order_sort_value(self, row: dict, col_idx: int):
        return self.order_page_controller._get_order_sort_value(row, col_idx)

    def _match_order_filter(self, row: dict, col_idx: int, filter_value) -> bool:
        return self.order_page_controller._match_order_filter(row, col_idx, filter_value)

    def _update_order_header_labels(self):
        self.order_page_controller._update_order_header_labels()

    def on_order_header_clicked(self, logical_index: int):
        self.order_page_controller.on_header_clicked(logical_index)

    def on_order_header_menu(self, pos):
        self.order_page_controller.on_header_menu(pos)

    def open_order_value_filter_dialog(self, logical_index: int):
        self.order_page_controller.open_value_filter_dialog(logical_index)

    def open_order_number_range_dialog(self, logical_index: int):
        self.order_page_controller.open_number_range_dialog(logical_index)

    def open_order_date_range_dialog(self, logical_index: int):
        self.order_page_controller.open_date_range_dialog(logical_index)

    def on_prev_order_page(self):
        self.order_page_controller.previous_page()

    def on_next_order_page(self):
        self.order_page_controller.next_page()

    def on_order_selected(self):
        self.order_detail_controller.on_order_selected()

    def update_selection_summary_status(self, base_text: str = ""):
        set_status_with_selection_summary(self.status_label, base_text, self.order_table)

    def on_save_order_correction(self):
        self.order_detail_controller.on_save_order_correction()

    def on_copy_selected_sku(self):
        self.order_detail_panel_controller.copy_selected_sku()

    def on_copy_selected_product_id(self):
        self.order_detail_panel_controller.copy_selected_product_id()

    def on_copy_selected_line_no(self):
        self.order_detail_panel_controller.copy_selected_line_no()

    def eventFilter(self, obj, event):
        if obj is getattr(self, "order_table", None) and event.type() == QEvent.KeyPress and event.matches(QKeySequence.Copy):
            self.copy_selected_order_cells()
            return True
        return super().eventFilter(obj, event)

    def copy_selected_order_cells(self):
        if not self.orders_page_initialized:
            return
        ranges = self.order_table.selectedRanges()
        if not ranges:
            item = self.order_table.currentItem()
            if item is not None:
                QApplication.clipboard().setText(item.text())
            return

        copied_blocks = []
        for selected_range in ranges:
            lines = []
            for row in range(selected_range.topRow(), selected_range.bottomRow() + 1):
                values = []
                for col in range(selected_range.leftColumn(), selected_range.rightColumn() + 1):
                    item = self.order_table.item(row, col)
                    values.append(item.text() if item is not None else "")
                lines.append("\t".join(values))
            copied_blocks.append("\n".join(lines))
        QApplication.clipboard().setText("\n".join(copied_blocks))


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    from app.ui.app_icon import apply_app_icon, apply_window_icon
    apply_app_icon(app)
    apply_window_icon(window)
    window.show()
    sys.exit(app.exec())
