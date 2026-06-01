import json
import os
from datetime import datetime, timedelta

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QFileDialog,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.services.export_service import ExportService
from app.services.sku_service import SkuService
from app.ui.display_name_map import field_label, group_label
from app.ui.managed_page_helper import active_filter_count, open_number_range_dialog, open_value_filter_dialog, set_busy, update_pager
from app.ui.selection_summary import set_status_with_selection_summary
from app.ui.table_controller import TableController
from app.ui.task_runner import TaskRunner
from config.settings import EXPORT_DIR, PROMOTION_LOCKED_SKUS_PATH


class SkuWindow(QWidget):
    FIELD_GROUPS = [
        (
            "Identity",
            (
                "store",
                "sku",
                "parent_sku",
                "product_id",
                "warehouse_code",
                "primary_category_path",
                "product_name_en",
                "product_name_cn",
                "product_group",
                "total_available_qty",
                "total_inbound_units",
                "listing_quality_score",
                "listing_issue_count",
                "listing_quality_updated_at",
            ),
        ),
        (
            "Cost And Profit",
            (
                "exchange_rate",
                "sale_price_usd",
                "volume",
                "weight_kg",
                "product_cost_rmb",
                "product_cost_usd",
                "first_leg_usd",
                "platform_commission_rate",
                "monthly_storage_usd",
                "transaction_fee_usd",
                "base_cost_usd",
                "wfs_fee_usd",
                "seller_tail_shipping_usd",
                "wfs_total_cost_usd",
                "seller_total_cost_usd",
                "tax_usd",
                "total_cost_usd",
                "gross_profit_usd",
                "offer_start_date",
                "reviews_count",
                "average_rating",
                "platform_gross_margin",
                "gross_profit_rmb",
                "ad_rate",
                "return_rate",
                "net_margin",
                "net_profit_rmb",
            ),
        ),
        (
            "Media And Links",
            (
                "primary_image_url",
                "item_page_url",
            ),
        ),
    ]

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

    COMPUTED_FIELDS = {
        "platform_commission_rate",
        "ad_rate",
        "return_rate",
        "listing_quality_score",
        "listing_issue_count",
        "listing_quality_updated_at",
        "total_available_qty",
        "total_inbound_units",
        "base_cost_usd",
        "wfs_total_cost_usd",
        "seller_total_cost_usd",
        "total_cost_usd",
        "gross_profit_usd",
        "platform_gross_margin",
        "gross_profit_rmb",
        "net_margin",
        "net_profit_rmb",
    }

    FIELD_DEFS = [
        ("store", field_label("store")),
        ("sku", field_label("sku")),
        ("parent_sku", field_label("parent_sku")),
        ("product_id", field_label("product_id")),
        ("warehouse_code", field_label("warehouse_code")),
        ("primary_category_path", field_label("primary_category_path")),
        ("product_name_en", field_label("product_name_en")),
        ("product_name_cn", field_label("product_name_cn")),
        ("product_group", field_label("product_group")),
        ("total_available_qty", field_label("total_available_qty")),
        ("total_inbound_units", field_label("total_inbound_units")),
        ("listing_quality_score", field_label("listing_quality_score")),
        ("listing_issue_count", field_label("listing_issue_count")),
        ("listing_quality_updated_at", field_label("listing_quality_updated_at")),
        ("exchange_rate", field_label("exchange_rate")),
        ("sale_price_usd", field_label("sale_price_usd")),
        ("volume", field_label("volume")),
        ("weight_kg", field_label("weight_kg")),
        ("product_cost_rmb", field_label("product_cost_rmb")),
        ("product_cost_usd", field_label("product_cost_usd")),
        ("first_leg_usd", field_label("first_leg_usd")),
        ("platform_commission_rate", field_label("platform_commission_rate")),
        ("monthly_storage_usd", field_label("monthly_storage_usd")),
        ("transaction_fee_usd", field_label("transaction_fee_usd")),
        ("base_cost_usd", field_label("base_cost_usd")),
        ("wfs_fee_usd", field_label("wfs_fee_usd")),
        ("seller_tail_shipping_usd", field_label("seller_tail_shipping_usd")),
        ("wfs_total_cost_usd", field_label("wfs_total_cost_usd")),
        ("seller_total_cost_usd", field_label("seller_total_cost_usd")),
        ("tax_usd", field_label("tax_usd")),
        ("total_cost_usd", field_label("total_cost_usd")),
        ("gross_profit_usd", field_label("gross_profit_usd")),
        ("offer_start_date", field_label("offer_start_date")),
        ("reviews_count", field_label("reviews_count")),
        ("average_rating", field_label("average_rating")),
        ("primary_image_url", field_label("primary_image_url")),
        ("item_page_url", field_label("item_page_url")),
        ("platform_gross_margin", field_label("platform_gross_margin")),
        ("gross_profit_rmb", field_label("gross_profit_rmb")),
        ("ad_rate", field_label("ad_rate")),
        ("return_rate", field_label("return_rate")),
        ("net_margin", field_label("net_margin")),
        ("net_profit_rmb", field_label("net_profit_rmb")),
    ]
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SKU\u6570\u636e\u7ba1\u7406")
        self.resize(1820, 980)
        self._adjust_window_position()

        self.sku_service = SkuService()
        self.export_service = ExportService()
        self.task_runner = TaskRunner(self)
        self.current_sku = ""
        self.form_inputs = {}
        self.sku_rows = []
        self.selected_category = SkuService.CATEGORY_WFS
        self.promotion_locked_skus = self._load_promotion_locked_skus()
        self.sku_numeric_columns = {9, 10, 11, 15, 16, 17, 18, 19, 20, 21, 22, 25, 26, 27}
        self.sku_table_controller = TableController(page_size=100)
        self.sku_column_keys = [
            "store",
            "sku",
            "parent_sku",
            "product_id",
            "warehouse_code",
            "primary_category_path",
            "product_name_en",
            "product_name_cn",
            "product_group",
            "total_available_qty",
            "total_inbound_units",
            "listing_quality_score",
            "listing_quality_updated_at",
            "latest_order_id",
            "latest_order_time",
            "sale_price_usd",
            "product_cost_usd",
            "base_cost_usd",
            "seller_tail_shipping_usd",
            "wfs_total_cost_usd",
            "seller_total_cost_usd",
            "total_cost_usd",
            "gross_profit_usd",
            "offer_start_date",
            "reviews_count",
            "average_rating",
            "primary_image_url",
            "item_page_url",
            "platform_gross_margin",
            "net_profit_rmb",
            "is_active",
        ]
        self.sku_header_labels = [field_label(key) for key in self.sku_column_keys]

        self._build_ui()
        self.load_skus()

    def _adjust_window_position(self):
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        target_width = min(max(available.width() - 60, 1180), 1820)
        target_height = min(max(available.height() - 80, 760), 980)
        self.resize(target_width, target_height)
        x = available.x() + max(20, (available.width() - target_width) // 2)
        y = available.y() + max(20, (available.height() - target_height) // 2)
        self.move(x, y)

    def _apply_window_style(self):
        self.setStyleSheet(
            """
            QWidget {
                background: #f4f7fb;
            }
            QLabel {
                color: #1f2937;
            }
            QLineEdit, QComboBox {
                min-height: 34px;
                padding: 0 10px;
                border: 1px solid #cbd5e1;
                border-radius: 8px;
                background: #ffffff;
            }
            QLineEdit:focus, QComboBox:focus {
                border: 1px solid #2563eb;
            }
            QPushButton {
                min-height: 34px;
                padding: 0 14px;
                border: 1px solid #bfdbfe;
                border-radius: 9px;
                background: #ffffff;
                color: #0f172a;
            }
            QPushButton:hover {
                background: #eff6ff;
                border-color: #93c5fd;
            }
            QPushButton:pressed {
                background: #dbeafe;
            }
            QTabWidget::pane {
                border: 0;
                background: transparent;
            }
            QTabBar::tab {
                min-width: 138px;
                min-height: 30px;
                margin-right: 6px;
                padding: 4px 14px;
                border: 1px solid #cbd5e1;
                border-bottom: 0;
                border-top-left-radius: 10px;
                border-top-right-radius: 10px;
                background: #e5edf8;
                color: #334155;
                font-weight: 600;
            }
            QTabBar::tab:selected {
                background: #ffffff;
                color: #0f172a;
                border-color: #93c5fd;
            }
            QTabBar::tab:hover:!selected {
                background: #dce8f8;
            }
            QTableWidget#skuTable {
                background: #ffffff;
                border: 1px solid #dbe4f0;
                border-radius: 12px;
                gridline-color: #e5e7eb;
                alternate-background-color: #f8fbff;
                selection-background-color: #dbeafe;
                selection-color: #0f172a;
            }
            QHeaderView::section {
                background: #eff6ff;
                color: #0f172a;
                border: 0;
                border-right: 1px solid #dbe4f0;
                border-bottom: 1px solid #dbe4f0;
                padding: 10px 8px;
                font-weight: 700;
            }
            QWidget#skuRightPanel {
                background: #ffffff;
                border: 1px solid #dbe4f0;
                border-radius: 14px;
            }
            QScrollArea#skuRightScroll {
                border: 0;
                background: transparent;
            }
            QLabel#summaryLabel {
                padding: 7px 12px;
                border-radius: 10px;
                background: #e8f1ff;
                color: #1d4ed8;
                font-weight: 600;
            }
            QLabel#statusLabel {
                color: #475569;
                padding-left: 2px;
            }
            """
        )

    def _build_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(12, 10, 12, 12)
        main_layout.setSpacing(8)
        self._apply_window_style()

        filter_bar = QHBoxLayout()
        filter_bar.setSpacing(8)
        self.keyword_input = QLineEdit()
        self.keyword_input.setPlaceholderText("可搜索 SKU / 产品ID / WFS仓库号 / 品名；多个关键词可用空格、逗号或换行分隔")
        self.keyword_input.setMinimumWidth(360)
        self.active_only_checkbox = QCheckBox("\u4ec5\u770b\u542f\u7528")
        self.active_only_checkbox.setChecked(True)
        self.missing_cost_only_checkbox = QCheckBox("\u53ea\u770b\u7f3a\u6210\u672c(\u84dd\u8272)")
        self.btn_search = QPushButton("\u641c\u7d22")
        self.btn_refresh = QPushButton("\u5237\u65b0")
        self.summary_label = QLabel("\u542f\u7528SKU\uff1a0\uff0cWFS\uff1a0\uff0cFBM\uff1a0\uff0c\u5386\u53f2\uff1a0\uff0c\u7f3a\u5c11\u603b\u6210\u672c\uff1a0")
        self.btn_import = QPushButton("\u624b\u52a8\u5bfc\u5165SKU\u4ea7\u54c1\u8868")
        self.btn_import_report_group = QPushButton("\u5bfc\u5165\u6c47\u62a5\u5206\u7ec4")
        self.btn_new = QPushButton("\u65b0\u5efaSKU")
        self.btn_sync_listing = QPushButton("\u540c\u6b65Listing\u5206\u6570")
        self.btn_auto_disable = QPushButton("\u624b\u52a8\u6267\u884cSKU\u505c\u7528")
        self.btn_export = QPushButton("\u5bfc\u51faSKU\u4e3b\u6570\u636e")
        self.summary_label.setObjectName("summaryLabel")
        self.status_label = QLabel("\u5c31\u7eea")
        self.status_label.setObjectName("statusLabel")

        filter_bar.addWidget(QLabel("\u67e5\u8be2\uff1a"))
        filter_bar.addWidget(self.keyword_input, 1)
        filter_bar.addWidget(self.active_only_checkbox)
        filter_bar.addWidget(self.missing_cost_only_checkbox)
        filter_bar.addWidget(self.btn_search)
        filter_bar.addWidget(self.btn_refresh)
        main_layout.addLayout(filter_bar)

        action_bar = QHBoxLayout()
        action_bar.setSpacing(8)
        action_bar.addWidget(self.summary_label)
        action_bar.addStretch()
        action_bar.addWidget(self.btn_import)
        action_bar.addWidget(self.btn_import_report_group)
        action_bar.addWidget(self.btn_new)
        action_bar.addWidget(self.btn_sync_listing)
        action_bar.addWidget(self.btn_auto_disable)
        action_bar.addWidget(self.btn_export)
        main_layout.addLayout(action_bar)

        self.category_tabs = QTabWidget()
        self.category_tabs.setDocumentMode(True)
        self.category_tabs.setMovable(False)
        self.category_tabs.setTabPosition(QTabWidget.North)
        self.category_tabs.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.category_tabs.setMaximumHeight(42)
        self.category_tab_categories = [
            SkuService.CATEGORY_WFS,
            SkuService.CATEGORY_FBM,
            SkuService.CATEGORY_HISTORY,
        ]
        self.category_tab_indexes = {}
        for category in self.category_tab_categories:
            tab = QWidget()
            index = self.category_tabs.addTab(tab, category)
            self.category_tab_indexes[category] = index
        self.category_tabs.setCurrentIndex(self.category_tab_indexes[self.selected_category])
        main_layout.addWidget(self.category_tabs)

        pager_layout = QHBoxLayout()
        pager_layout.setSpacing(8)
        self.btn_prev_page = QPushButton("\u4e0a\u4e00\u9875")
        self.btn_next_page = QPushButton("\u4e0b\u4e00\u9875")
        self.page_label = QLabel("\u7b2c 1 / 1 \u9875")
        pager_layout.addWidget(self.status_label)
        pager_layout.addStretch()
        pager_layout.addWidget(self.btn_prev_page)
        pager_layout.addWidget(self.page_label)
        pager_layout.addWidget(self.btn_next_page)
        main_layout.addLayout(pager_layout)

        content_layout = QHBoxLayout()
        content_layout.setSpacing(12)
        main_layout.addLayout(content_layout, 1)

        self.sku_table = QTableWidget()
        self.sku_table.setObjectName("skuTable")
        self.sku_table.setColumnCount(len(self.sku_header_labels))
        self.sku_table.setHorizontalHeaderLabels(self.sku_header_labels)
        self.sku_table.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.sku_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.sku_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.sku_table.setAlternatingRowColors(True)
        header = self.sku_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.sectionClicked.connect(self.on_header_clicked)
        header.setContextMenuPolicy(Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self.on_header_menu)
        widths = {0: 110, 1: 170, 2: 130, 3: 120, 4: 150, 5: 240, 6: 220, 7: 220, 8: 140, 9: 120, 10: 100, 11: 90, 12: 150, 13: 170, 14: 150, 15: 90, 16: 90, 17: 90, 18: 110, 19: 110, 20: 110, 21: 110, 22: 100, 23: 100, 24: 240, 25: 260, 26: 110, 27: 110, 28: 70}
        for col, width in widths.items():
            self.sku_table.setColumnWidth(col, width)

        right_panel = QWidget()
        right_panel.setObjectName("skuRightPanel")
        right_panel.setMinimumWidth(340)
        right_panel.setMaximumWidth(460)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(14, 14, 14, 14)
        right_layout.setSpacing(10)
        field_def_map = dict(self.FIELD_DEFS)

        for section_title, field_names in self.FIELD_GROUPS:
            section_label = QLabel(group_label(section_title, section_title))
            section_label.setStyleSheet(
                "font-weight: 700; color: #1f2937; padding: 10px 0 4px 0; "
                "border-bottom: 1px solid #d0d7de;"
            )
            right_layout.addWidget(section_label)

            form_layout = QFormLayout()
            form_layout.setVerticalSpacing(6)
            form_layout.setContentsMargins(0, 2, 0, 8)

            for field_name in field_names:
                label = field_def_map[field_name]
                row_layout = QHBoxLayout()
                if field_name == "product_group":
                    input_widget = QComboBox()
                    input_widget.addItems(self.REPORT_GROUP_OPTIONS)
                else:
                    input_widget = QLineEdit()
                if field_name in self.COMPUTED_FIELDS and isinstance(input_widget, QLineEdit):
                    input_widget.setReadOnly(True)
                    input_widget.setStyleSheet("background-color: #f5f5f5; color: #666;")
                self.form_inputs[field_name] = input_widget
                row_layout.addWidget(input_widget)

                if field_name in {"sku", "product_id", "warehouse_code", "product_name_en", "product_name_cn", "primary_image_url", "item_page_url"}:
                    copy_btn = QPushButton("\u590d\u5236")
                    copy_btn.setFixedWidth(60)
                    copy_btn.clicked.connect(lambda _=False, name=field_name, text=label: self.on_copy_field(name, text))
                    row_layout.addWidget(copy_btn)

                form_layout.addRow(label, row_layout)

            right_layout.addLayout(form_layout)

        self.is_active_combo = QComboBox()
        self.is_active_combo.addItem("\u542f\u7528", 1)
        self.is_active_combo.addItem("\u505c\u7528", 0)
        status_layout = QFormLayout()
        status_layout.setContentsMargins(0, 4, 0, 0)
        status_layout.addRow("\u72b6\u6001", self.is_active_combo)
        right_layout.addLayout(status_layout)

        action_row = QHBoxLayout()
        self.btn_save = QPushButton("\u4fdd\u5b58SKU")
        self.btn_delete = QPushButton("\u5220\u9664SKU")
        action_row.addWidget(self.btn_save)
        action_row.addWidget(self.btn_delete)
        action_row.addStretch()
        right_layout.addLayout(action_row)
        right_layout.addStretch()

        right_scroll = QScrollArea()
        right_scroll.setObjectName("skuRightScroll")
        right_scroll.setWidgetResizable(True)
        right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        right_scroll.setWidget(right_panel)

        content_layout.addWidget(self.sku_table, 9)
        content_layout.addWidget(right_scroll, 4)

        self.btn_search.clicked.connect(self.load_skus)
        self.btn_refresh.clicked.connect(self.load_skus)
        self.btn_import.clicked.connect(self.on_import_sku_master)
        self.btn_import_report_group.clicked.connect(self.on_import_report_groups)
        self.btn_new.clicked.connect(self.on_new_sku)
        self.btn_sync_listing.clicked.connect(self.on_sync_listing_quality)
        self.btn_auto_disable.clicked.connect(self.on_apply_auto_disable)
        self.btn_export.clicked.connect(self.on_export_skus)
        self.btn_prev_page.clicked.connect(self.on_prev_page)
        self.btn_next_page.clicked.connect(self.on_next_page)
        self.active_only_checkbox.checkStateChanged.connect(self.load_skus)
        self.missing_cost_only_checkbox.checkStateChanged.connect(self.load_skus)
        self.category_tabs.currentChanged.connect(self.on_category_tab_changed)
        self.sku_table.itemSelectionChanged.connect(self.on_sku_selected)
        self.btn_save.clicked.connect(self.on_save_sku)
        self.btn_delete.clicked.connect(self.on_delete_sku)

    def load_skus(self):
        self.promotion_locked_skus = self._load_promotion_locked_skus()
        self.sku_rows = self.sku_service.get_sku_list(
            keyword=self.keyword_input.text().strip(),
            active_only=False,
            category=SkuService.CATEGORY_ALL,
        )
        self._update_category_button_texts()
        self.sku_table_controller.current_page = 1
        self.refresh_sku_table()
        if not self.sku_rows:
            self.on_new_sku(clear_status=False)

    def on_category_tab_changed(self, index: int):
        if 0 <= index < len(self.category_tab_categories):
            self.selected_category = self.category_tab_categories[index]
        self.sku_table_controller.current_page = 1
        self.refresh_sku_table()

    def refresh_sku_table(self):
        rows = self._get_filtered_sorted_rows()
        self._update_summary_label(rows)
        total_rows = len(rows)
        page_rows, total_pages = self.sku_table_controller.page_slice(rows)

        self.sku_table.setRowCount(len(page_rows))
        for row_idx, row in enumerate(page_rows):
            for col_idx in range(len(self.sku_column_keys)):
                self.sku_table.setItem(row_idx, col_idx, QTableWidgetItem(str(self._get_cell_value(row, col_idx) or "")))
            self._apply_inactive_old_sku_style(row_idx, row)
            self._apply_promotion_locked_style(row_idx, row)

        self._update_header_labels()
        filter_count = active_filter_count(self.sku_table_controller)
        self.page_label.setText(f"\u7b2c {self.sku_table_controller.current_page} / {total_pages} \u9875")
        update_pager(
            self.page_label,
            self.btn_prev_page,
            self.btn_next_page,
            self.sku_table_controller,
            total_pages,
        )
        self.status_label.setText(f"\u5df2\u52a0\u8f7dSKU\uff1a{len(page_rows)} / {total_rows}\uff0c\u6bcf\u9875 {self.sku_table_controller.page_size}\uff0c\u5217\u7b5b\u9009 {filter_count}")

    def _update_summary_label(self, rows: list[dict]) -> None:
        enabled_rows = [row for row in rows if not self._is_effectively_inactive(row)]
        missing_total_cost_rows = [
            row for row in enabled_rows
            if self._safe_float(row.get("total_cost_usd", 0)) <= 0
        ]
        wfs_count = sum(1 for row in rows if row.get("sku_category") == SkuService.CATEGORY_WFS)
        fbm_count = sum(1 for row in rows if row.get("sku_category") == SkuService.CATEGORY_FBM)
        history_count = sum(1 for row in rows if row.get("sku_category") == SkuService.CATEGORY_HISTORY)
        self.summary_label.setText(
            f"\u542f\u7528SKU\uff1a{len(enabled_rows)}\uff0cWFS\uff1a{wfs_count}\uff0cFBM\uff1a{fbm_count}\uff0c\u5386\u53f2\uff1a{history_count}\uff0c\u7f3a\u5c11\u603b\u6210\u672c\uff1a{len(missing_total_cost_rows)}"
        )

    def _update_category_button_texts(self) -> None:
        counts = {
            SkuService.CATEGORY_WFS: 0,
            SkuService.CATEGORY_FBM: 0,
            SkuService.CATEGORY_HISTORY: 0,
        }
        for row in self.sku_rows:
            category = row.get("sku_category")
            if category in counts:
                counts[category] += 1
        self.category_tabs.setTabText(
            self.category_tab_indexes[SkuService.CATEGORY_WFS],
            f"WFS\u4ea7\u54c1 ({counts[SkuService.CATEGORY_WFS]})",
        )
        self.category_tabs.setTabText(
            self.category_tab_indexes[SkuService.CATEGORY_FBM],
            f"FBM\u4ea7\u54c1 ({counts[SkuService.CATEGORY_FBM]})",
        )
        self.category_tabs.setTabText(
            self.category_tab_indexes[SkuService.CATEGORY_HISTORY],
            f"\u5386\u53f2\u4ea7\u54c1 ({counts[SkuService.CATEGORY_HISTORY]})",
        )

    def on_sku_selected(self):
        selected = self.sku_table.selectedItems()
        if not selected:
            return

        selected_rows = sorted({item.row() for item in selected})
        if len(selected_rows) > 1:
            self.current_sku = ""
            set_status_with_selection_summary(
                self.status_label,
                f"\u5df2\u9009\u4e2d {len(selected_rows)} \u4e2aSKU\uff0c\u53ef\u6279\u91cf\u8bbe\u7f6e\u6c47\u62a5\u5206\u7ec4",
                self.sku_table,
            )
            return

        sku_col = self.sku_column_keys.index("sku")
        sku_item = self.sku_table.item(selected[0].row(), sku_col)
        sku = sku_item.text().strip() if sku_item else ""
        detail = self.sku_service.get_sku_detail(sku)
        if not detail:
            return

        self.current_sku = sku
        for field_name, _ in self.FIELD_DEFS:
            value = str(detail.get(field_name, "") or "")
            widget = self.form_inputs[field_name]
            if isinstance(widget, QComboBox):
                idx = widget.findText(value)
                widget.setCurrentIndex(idx if idx >= 0 else 0)
            else:
                widget.setText(value)
        effective_is_active = 0 if self._should_highlight_abandoned_sku(detail) else int(detail.get("is_active", 1) or 1)
        self.is_active_combo.setCurrentIndex(0 if effective_is_active == 1 else 1)
        latest_order_id = str(detail.get("latest_order_id", "") or "")
        latest_order_time = str(detail.get("latest_order_time", "") or "")
        if latest_order_id:
            base_status = f"\u5df2\u9009\u4e2dSKU\uff1a{sku}\uff0c\u6700\u65b0\u8ba2\u5355\uff1a{latest_order_id} {latest_order_time}".strip()
        else:
            base_status = f"\u5df2\u9009\u4e2dSKU\uff1a{sku}"
        set_status_with_selection_summary(self.status_label, base_status, self.sku_table)

    def on_new_sku(self, clear_status: bool = True):
        self.current_sku = ""
        for field_name, _ in self.FIELD_DEFS:
            widget = self.form_inputs[field_name]
            if isinstance(widget, QComboBox):
                widget.setCurrentIndex(0)
            else:
                widget.clear()
        if "exchange_rate" in self.form_inputs:
            self.form_inputs["exchange_rate"].setText("6.6")
        if "platform_commission_rate" in self.form_inputs:
            self.form_inputs["platform_commission_rate"].setText("0.15")
        if "ad_rate" in self.form_inputs:
            self.form_inputs["ad_rate"].setText("0.07")
        if "return_rate" in self.form_inputs:
            self.form_inputs["return_rate"].setText(f"{self.sku_service.get_last_month_return_rate():.4f}")
        self.is_active_combo.setCurrentIndex(0)
        self.sku_table.clearSelection()
        if clear_status:
            self.status_label.setText("\u5df2\u5207\u6362\u5230\u65b0\u5efaSKU\u6a21\u5f0f")

    def on_save_sku(self):
        data = {}
        for field_name, widget in self.form_inputs.items():
            if isinstance(widget, QComboBox):
                data[field_name] = widget.currentText()
            else:
                data[field_name] = widget.text()
        data["is_active"] = self.is_active_combo.currentData()
        try:
            result = self.sku_service.save_sku(data)
            QMessageBox.information(self, "\u4fdd\u5b58\u6210\u529f", result["message"])
            self.status_label.setText(result["message"])
            self.load_skus()
            self.current_sku = data.get("sku", "").strip()
        except Exception as e:
            QMessageBox.critical(self, "\u4fdd\u5b58\u5931\u8d25", str(e))
            self.status_label.setText(f"SKU\u4fdd\u5b58\u5931\u8d25\uff1a{e}")

    def on_delete_sku(self):
        sku = self.form_inputs["sku"].text().strip() or self.current_sku.strip()
        if not sku:
            QMessageBox.warning(self, "\u63d0\u793a", "\u8bf7\u5148\u9009\u62e9\u8981\u5220\u9664\u7684SKU")
            return

        usage = self.sku_service.get_sku_usage_summary(sku)
        warning_lines = [
            f"\u786e\u5b9a\u5220\u9664 SKU\uff1a{sku}",
            "",
            f"\u8ba2\u5355\u5f15\u7528\u660e\u7ec6\u6570\uff1a{usage['order_item_count']}",
            f"\u6d89\u53ca\u8ba2\u5355\u6570\uff1a{usage['order_count']}",
            f"\u5e93\u5b58\u5f15\u7528\u8bb0\u5f55\u6570\uff1a{usage['inventory_count']}",
            f"\u6d89\u53ca\u5e93\u5b58\u5e97\u94fa\u6570\uff1a{usage['inventory_store_count']}",
        ]
        if usage["order_item_count"] > 0 or usage["inventory_count"] > 0:
            warning_lines.extend(
                [
                    "",
                    "\u8be5 SKU \u5df2\u88ab\u8ba2\u5355\u6216\u5e93\u5b58\u5f15\u7528\uff0c\u8bf7\u786e\u8ba4\u5220\u9664\u4e0d\u4f1a\u5f71\u54cd\u540e\u7eed\u67e5\u8be2\u4e0e\u5206\u6790\u3002",
                ]
            )
        warning_lines.extend(["", "\u5220\u9664\u540e\u5c06\u65e0\u6cd5\u6062\u590d\u3002"])

        reply = QMessageBox.question(
            self,
            "\u786e\u8ba4\u5220\u9664",
            "\n".join(warning_lines),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        try:
            result = self.sku_service.delete_sku(sku)
            QMessageBox.information(self, "\u5220\u9664\u6210\u529f", result["message"])
            self.status_label.setText(result["message"])
            self.load_skus()
            self.on_new_sku(clear_status=False)
        except Exception as e:
            QMessageBox.critical(self, "\u5220\u9664\u5931\u8d25", str(e))
            self.status_label.setText(f"SKU\u5220\u9664\u5931\u8d25\uff1a{e}")

    def on_copy_field(self, field_name: str, label: str):
        value = self.form_inputs[field_name].text().strip()
        if not value:
            QMessageBox.information(self, "\u63d0\u793a", f"\u5f53\u524d\u6ca1\u6709\u53ef\u590d\u5236\u7684{label}")
            return
        QApplication.clipboard().setText(value)
        self.status_label.setText(f"{label}\u5df2\u590d\u5236\uff1a{value}")

    def on_export_skus(self):
        try:
            rows = self._get_filtered_sorted_rows()
            if not rows:
                QMessageBox.information(self, "\u63d0\u793a", "\u5f53\u524d\u7b5b\u9009\u7ed3\u679c\u4e3a\u7a7a\uff0c\u6ca1\u6709\u53ef\u5bfc\u51fa\u7684SKU")
                return
            output_path = self.export_service.export_sku_rows(rows, header_language="zh")
            os.startfile(str(EXPORT_DIR))
            QMessageBox.information(self, "\u5bfc\u51fa\u6210\u529f", f"SKU\u4e3b\u6570\u636e\u5df2\u5bfc\u51fa\uff1a\n{output_path}")
            self.status_label.setText(f"SKU\u4e3b\u6570\u636e\u5df2\u5bfc\u51fa\uff1a{output_path}")
        except Exception as e:
            QMessageBox.critical(self, "\u5bfc\u51fa\u5931\u8d25", str(e))
            self.status_label.setText(f"SKU\u4e3b\u6570\u636e\u5bfc\u51fa\u5931\u8d25\uff1a{e}")

    def on_import_sku_master(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "\u9009\u62e9SKU\u4e3b\u6570\u636e\u6587\u4ef6",
            "",
            "Excel Files (*.xlsx *.xls);;CSV Files (*.csv)"
        )
        if not file_path:
            return

        try:
            preview = self.sku_service.preview_sku_import_columns(file_path)
            recognized = preview.get("recognized_columns", [])
            missing_required = preview.get("missing_required", [])
            missing_optional = preview.get("missing_optional", [])

            preview_lines = [
                f"File: {preview.get('file_name', '')}",
                f"Detected columns: {preview.get('total_columns', 0)}",
                f"Recognized fields: {len(recognized)}",
                f"Missing required fields: {len(missing_required)}",
                f"Missing optional fields: {len(missing_optional)}",
                "",
                "Recognized fields:",
                ", ".join(recognized) if recognized else "(none)",
            ]
            if missing_required:
                preview_lines.extend(
                    [
                        "",
                        "Missing required fields:",
                        ", ".join(missing_required),
                    ]
                )
            if missing_optional:
                preview_lines.extend(
                    [
                        "",
                        "Missing optional fields:",
                        ", ".join(missing_optional[:12]) + (" ..." if len(missing_optional) > 12 else ""),
                    ]
                )

            preview_box = QMessageBox(self)
            preview_box.setIcon(QMessageBox.Information if not missing_required else QMessageBox.Warning)
            preview_box.setWindowTitle("导入预览")
            preview_box.setText("\n".join(preview_lines))
            if missing_required:
                preview_box.setInformativeText("Import cannot continue until all required fields are present.")
                preview_box.setStandardButtons(QMessageBox.Ok)
                preview_box.button(QMessageBox.Ok).setText("关闭")
            else:
                preview_box.setInformativeText("Review the detected fields before continuing to the import step.")
                preview_box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
                preview_box.button(QMessageBox.Yes).setText("继续导入")
                preview_box.button(QMessageBox.Cancel).setText("取消")
                preview_box.setDefaultButton(QMessageBox.Yes)
            preview_box.setDetailedText("\n".join(preview.get("original_columns", [])))
            choice = preview_box.exec()

            if missing_required:
                self.status_label.setText("SKU导入已停止：缺少必要字段")
                return
            if choice != QMessageBox.Yes:
                self.status_label.setText("SKU字段预览后已取消导入")
                return

            price_preview = self.sku_service.preview_sku_price_changes(file_path)
            price_conflict_mode = "use_new"
            if price_preview["price_changed_count"] > 0:
                preview_items = price_preview["price_changed_items"][:10]
                preview_lines = [
                    f"\u68c0\u6d4b\u5230 {price_preview['price_changed_count']} \u4e2aSKU\u552e\u4ef7\u53d1\u751f\u53d8\u5316\u3002",
                    "",
                    "\u793a\u4f8b\uff1a",
                ]
                preview_lines.extend(
                    f"{item['sku']}: {item['old_price']:.2f} -> {item['new_price']:.2f}"
                    for item in preview_items
                )
                if price_preview["price_changed_count"] > len(preview_items):
                    preview_lines.append("...")
                preview_lines.extend(
                    [
                        "",
                        "\u9009\u62e9\u201c\u662f\u201d\u4fdd\u7559\u539f\u4ef7\u683c\uff0c\u9009\u62e9\u201c\u5426\u201d\u7528\u65b0\u4ef7\u683c\u8986\u76d6\uff0c\u9009\u62e9\u201c\u53d6\u6d88\u201d\u4e2d\u6b62\u5bfc\u5165\u3002",
                    ]
                )
                msg_box = QMessageBox(self)
                msg_box.setIcon(QMessageBox.Question)
                msg_box.setWindowTitle("SKU\u4ef7\u683c\u53d8\u52a8\u5904\u7406")
                msg_box.setText("\n".join(preview_lines))
                msg_box.setStandardButtons(QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
                msg_box.setDefaultButton(QMessageBox.No)
                msg_box.button(QMessageBox.Yes).setText("\u4fdd\u7559\u539f\u4ef7\u683c")
                msg_box.button(QMessageBox.No).setText("\u4f7f\u7528\u65b0\u4ef7\u683c")
                msg_box.button(QMessageBox.Cancel).setText("\u53d6\u6d88\u5bfc\u5165")
                choice = msg_box.exec()
                if choice == QMessageBox.Cancel:
                    self.status_label.setText("\u5df2\u53d6\u6d88SKU\u4e3b\u6570\u636e\u5bfc\u5165")
                    return
                if choice == QMessageBox.Yes:
                    price_conflict_mode = "keep_old"
            self._set_busy(True, "\u6b63\u5728\u5bfc\u5165SKU\u4e3b\u6570\u636e...")

            def task():
                return self.sku_service.import_sku_master_with_price_mode(
                    file_path,
                    price_conflict_mode=price_conflict_mode,
                )

            def on_success(result):
                QMessageBox.information(self, "\u5bfc\u5165\u6210\u529f", result["message"])
                self.status_label.setText(result["message"])
                self.load_skus()

            def on_error(message: str):
                QMessageBox.critical(self, "\u5bfc\u5165\u5931\u8d25", message)
                self.status_label.setText(f"SKU\u4e3b\u6570\u636e\u5bfc\u5165\u5931\u8d25\uff1a{message}")

            self.task_runner.run(
                task,
                on_success=on_success,
                on_error=on_error,
                on_finished=lambda: self._set_busy(False),
            )
        except Exception as e:
            QMessageBox.critical(self, "\u5bfc\u5165\u5931\u8d25", str(e))
            self.status_label.setText(f"SKU\u4e3b\u6570\u636e\u5bfc\u5165\u5931\u8d25\uff1a{e}")

    def on_import_report_groups(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "\u9009\u62e9\u6c47\u62a5\u5206\u7ec4\u6587\u4ef6",
            "",
            "Excel Files (*.xlsx *.xls);;CSV Files (*.csv)"
        )
        if not file_path:
            return

        self._set_busy(True, "\u6b63\u5728\u5bfc\u5165\u6c47\u62a5\u5206\u7ec4...")

        def task():
            return self.sku_service.import_report_groups(file_path)

        def on_success(result):
            QMessageBox.information(self, "\u5bfc\u5165\u6210\u529f", result["message"])
            self.status_label.setText(result["message"])
            self.load_skus()

        def on_error(message: str):
            QMessageBox.critical(self, "\u5bfc\u5165\u5931\u8d25", message)
            self.status_label.setText(f"\u6c47\u62a5\u5206\u7ec4\u5bfc\u5165\u5931\u8d25\uff1a{message}")

        self.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_finished=lambda: self._set_busy(False),
        )

    def on_sync_listing_quality(self):
        store_options = self.sku_service.get_listing_sync_store_options()
        if not store_options:
            QMessageBox.information(self, "\u63d0\u793a", "\u5f53\u524d\u6ca1\u6709\u53ef\u7528\u7684 Walmart \u540c\u6b65\u5e97\u94fa\u914d\u7f6e\u3002")
            return

        labels = [f"{item['store_name']} ({item['store_code']})" for item in store_options]
        selected_label, ok = QInputDialog.getItem(
            self,
            "\u9009\u62e9\u5e97\u94fa",
            "\u8bf7\u9009\u62e9\u9700\u8981\u540c\u6b65Listing\u5206\u6570\u7684\u5e97\u94fa\uff1a",
            labels,
            0,
            False,
        )
        if not ok or not selected_label:
            return

        target_store = store_options[labels.index(selected_label)]
        self._set_busy(True, f"\u6b63\u5728\u540c\u6b65Listing\u5206\u6570\uff1a{target_store['store_name']}...")

        def task(progress_callback):
            return self.sku_service.sync_listing_quality(
                target_store["store_code"],
                progress_callback=progress_callback,
            )

        def on_progress(payload):
            if isinstance(payload, dict):
                message = str(payload.get("message", "")).strip()
                if message:
                    self.status_label.setText(message)

        def on_success(result):
            QMessageBox.information(self, "\u540c\u6b65\u5b8c\u6210", result["message"])
            self.status_label.setText(result["message"])
            self.load_skus()

        def on_error(message: str):
            QMessageBox.critical(self, "\u540c\u6b65\u5931\u8d25", message)
            self.status_label.setText(f"Listing\u5206\u6570\u540c\u6b65\u5931\u8d25\uff1a{message}")

        self.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_progress=on_progress,
            on_finished=lambda: self._set_busy(False),
        )

    def on_apply_auto_disable(self):
        reply = QMessageBox.question(
            self,
            "\u786e\u8ba4\u6267\u884c",
            "\u5c06\u6309\u201c90\u5929\u65e0\u8ba2\u5355 + \u65e0\u5e93\u5b58 + \u65e0\u5728\u9014\u201d\u89c4\u5219\uff0c\u628a\u7b26\u5408\u6761\u4ef6\u7684SKU\u5199\u5165\u505c\u7528\u72b6\u6001\u3002\u662f\u5426\u7ee7\u7eed\uff1f",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        self._set_busy(True, "\u6b63\u5728\u6267\u884cSKU\u505c\u7528...")

        def task():
            return self.sku_service.apply_auto_disable_skus()

        def on_success(result):
            QMessageBox.information(self, "\u6267\u884c\u5b8c\u6210", result["message"])
            self.status_label.setText(result["message"])
            self.load_skus()

        def on_error(message: str):
            QMessageBox.critical(self, "\u6267\u884c\u5931\u8d25", message)
            self.status_label.setText(f"SKU\u505c\u7528\u6267\u884c\u5931\u8d25\uff1a{message}")

        self.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_finished=lambda: self._set_busy(False),
        )

    def _set_busy(self, busy: bool, text: str = ""):
        set_busy((
            self.active_only_checkbox,
            self.missing_cost_only_checkbox,
            self.category_tabs,
            self.btn_search,
            self.btn_refresh,
            self.btn_import,
            self.btn_import_report_group,
            self.btn_new,
            self.btn_sync_listing,
            self.btn_auto_disable,
            self.btn_export,
            self.btn_prev_page,
            self.btn_next_page,
            self.btn_save,
            self.btn_delete,
        ), busy, self.status_label, text)

    @staticmethod
    def _safe_float(value) -> float:
        try:
            if value in ("", None):
                return 0.0
            return float(str(value).strip().replace(",", ""))
        except Exception:
            return 0.0

    def _should_highlight_abandoned_sku(self, row: dict) -> bool:
        return str(row.get("sku_category", "") or "") == SkuService.CATEGORY_HISTORY

    def _should_highlight_missing_cost_sku(self, row: dict) -> bool:
        if self._is_effectively_inactive(row):
            return False
        return (
            self._safe_float(row.get("total_cost_usd", 0)) <= 0
            and self._safe_float(row.get("product_cost_usd", 0)) <= 0
            and self._safe_float(row.get("first_leg_usd", 0)) <= 0
            and self._safe_float(row.get("monthly_storage_usd", 0)) <= 0
            and self._safe_float(row.get("transaction_fee_usd", 0)) <= 0
            and self._safe_float(row.get("wfs_fee_usd", 0)) <= 0
        )

    def _is_effectively_inactive(self, row: dict) -> bool:
        return self._should_highlight_abandoned_sku(row) or int(row.get("is_active", 1) or 1) != 1

    def _load_promotion_locked_skus(self) -> set[str]:
        try:
            if not PROMOTION_LOCKED_SKUS_PATH.exists():
                return set()
            with open(PROMOTION_LOCKED_SKUS_PATH, "r", encoding="utf-8") as f:
                payload = json.load(f)
            raw_skus = payload.get("skus", []) if isinstance(payload, dict) else payload
            return {
                str(value or "").strip().upper()
                for value in (raw_skus or [])
                if str(value or "").strip()
            }
        except Exception:
            return set()

    def _apply_inactive_old_sku_style(self, row_idx: int, row: dict) -> None:
        if self._should_highlight_abandoned_sku(row):
            bg_color = QColor("#fecdca")
            fg_color = QColor("#b42318")
        elif self._should_highlight_missing_cost_sku(row):
            bg_color = QColor("#dbeafe")
            fg_color = QColor("#1d4ed8")
        else:
            return

        for col_idx in range(self.sku_table.columnCount()):
            item = self.sku_table.item(row_idx, col_idx)
            if item is None:
                continue
            item.setBackground(bg_color)
            item.setForeground(fg_color)

    def _apply_promotion_locked_style(self, row_idx: int, row: dict) -> None:
        sku = str(row.get("sku", "") or "").strip().upper()
        if not sku or sku not in self.promotion_locked_skus:
            return

        fg_color = QColor("#c62828")
        for key in ("sku", "product_id", "sale_price_usd"):
            if key not in self.sku_column_keys:
                continue
            col_idx = self.sku_column_keys.index(key)
            item = self.sku_table.item(row_idx, col_idx)
            if item is None:
                continue
            item.setForeground(fg_color)

    def _get_cell_value(self, row: dict, col_idx: int):
        key = self.sku_column_keys[col_idx]
        value = row.get(key, "")
        if key == "is_active":
            effective_is_active = 0 if self._should_highlight_abandoned_sku(row) else int(value or 1)
            return "\u662f" if effective_is_active == 1 else "\u5426"
        return value

    def _get_filtered_sorted_rows(self) -> list[dict]:
        rows = list(self.sku_rows)
        rows = [row for row in rows if row.get("sku_category") == self.selected_category]
        if self.active_only_checkbox.isChecked() and self.selected_category != SkuService.CATEGORY_HISTORY:
            rows = [row for row in rows if int(row.get("is_active", 1) or 1) == 1 and not self._should_highlight_abandoned_sku(row)]
        if self.missing_cost_only_checkbox.isChecked():
            rows = [row for row in rows if self._should_highlight_missing_cost_sku(row)]
        return self.sku_table_controller.apply(
            rows,
            match_filter=self._match_filter,
            sort_value=self._get_sort_value,
        )

    def _get_sort_value(self, row: dict, col_idx: int):
        value = self._get_cell_value(row, col_idx)
        if col_idx in self.sku_numeric_columns:
            return self._safe_float(value)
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
        return str(filter_value or "").strip().lower() in str(cell_value or "").strip().lower()

    def _update_header_labels(self):
        labels = []
        for idx, base in enumerate(self.sku_header_labels):
            label = base
            if self.sku_table_controller.column_filters.get(idx):
                label += " [\u7b5b]"
            if idx == self.sku_table_controller.sort_column:
                label += " \u2191" if self.sku_table_controller.sort_order == Qt.AscendingOrder else " \u2193"
            labels.append(label)
        self.sku_table.setHorizontalHeaderLabels(labels)

    def on_header_clicked(self, logical_index: int):
        self.sku_table_controller.set_sort(logical_index)
        self.refresh_sku_table()

    def on_header_menu(self, pos):
        header = self.sku_table.horizontalHeader()
        logical_index = header.logicalIndexAt(pos)
        if logical_index < 0:
            return

        menu = QMenu(self)
        action_sort_asc = menu.addAction("\u5347\u5e8f")
        action_sort_desc = menu.addAction("\u964d\u5e8f")
        menu.addSeparator()
        action_values = menu.addAction("\u503c\u5217\u8868\u7b5b\u9009...")
        action_range = menu.addAction("\u6570\u5b57\u533a\u95f4\u7b5b\u9009...") if logical_index in self.sku_numeric_columns else None
        action_text = menu.addAction("\u7b5b\u9009\u5f53\u524d\u5217...")
        action_clear = menu.addAction("\u6e05\u9664\u5f53\u524d\u5217\u7b5b\u9009")
        action_clear_all = menu.addAction("\u6e05\u9664\u5168\u90e8\u7b5b\u9009")
        chosen = menu.exec(header.mapToGlobal(pos))

        if chosen == action_sort_asc:
            self.sku_table_controller.sort_column = logical_index
            self.sku_table_controller.sort_order = Qt.AscendingOrder
        elif chosen == action_sort_desc:
            self.sku_table_controller.sort_column = logical_index
            self.sku_table_controller.sort_order = Qt.DescendingOrder
        elif chosen == action_values:
            self._open_value_filter_dialog(logical_index)
            return
        elif action_range is not None and chosen == action_range:
            self._open_number_range_dialog(logical_index)
            return
        elif chosen == action_text:
            text, ok = QInputDialog.getText(
                self,
                "\u5217\u7b5b\u9009",
                f"\u8bf7\u8f93\u5165\u201c{self.sku_header_labels[logical_index]}\u201d\u7684\u7b5b\u9009\u5185\u5bb9\uff1a",
            )
            if ok:
                self.sku_table_controller.column_filters[logical_index] = text.strip()
            else:
                return
        elif chosen == action_clear:
            self.sku_table_controller.column_filters.pop(logical_index, None)
        elif chosen == action_clear_all:
            self.sku_table_controller.clear_all_filters()
        else:
            return

        self.sku_table_controller.current_page = 1
        self.refresh_sku_table()

    def _open_value_filter_dialog(self, logical_index: int):
        values = []
        seen = set()
        for row in self.sku_rows:
            value = str(self._get_cell_value(row, logical_index) or "")
            if value in seen:
                continue
            seen.add(value)
            values.append(value)
        values.sort(key=lambda x: x.lower())
        current_filter = self.sku_table_controller.column_filters.get(logical_index, {})
        checked_values = open_value_filter_dialog(
            self,
            f"{self.sku_header_labels[logical_index]} \u503c\u7b5b\u9009",
            values,
            current_filter,
        )
        if checked_values is None:
            return
        if len(checked_values) == len(values):
            self.sku_table_controller.column_filters.pop(logical_index, None)
        else:
            self.sku_table_controller.column_filters[logical_index] = {"type": "values", "values": checked_values}
        self.sku_table_controller.current_page = 1
        self.refresh_sku_table()
        return

        dialog = QDialog(self)
        dialog.setWindowTitle(f"{self.sku_header_labels[logical_index]} \u503c\u7b5b\u9009")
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
            self.sku_table_controller.column_filters.pop(logical_index, None)
        else:
            self.sku_table_controller.column_filters[logical_index] = {"type": "values", "values": checked_values}
        self.sku_table_controller.current_page = 1
        self.refresh_sku_table()

    def _open_number_range_dialog(self, logical_index: int):
        current_filter = self.sku_table_controller.column_filters.get(logical_index, {})
        result = open_number_range_dialog(
            self,
            f"{self.sku_header_labels[logical_index]} \u6570\u5b57\u533a\u95f4\u7b5b\u9009",
            current_filter,
        )
        if result is None:
            return
        min_value, max_value = result
        if not min_value and not max_value:
            self.sku_table_controller.column_filters.pop(logical_index, None)
        else:
            self.sku_table_controller.column_filters[logical_index] = {"type": "number_range", "min": min_value, "max": max_value}
        self.sku_table_controller.current_page = 1
        self.refresh_sku_table()
        return

        dialog = QDialog(self)
        dialog.setWindowTitle(f"{self.sku_header_labels[logical_index]} \u6570\u5b57\u533a\u95f4\u7b5b\u9009")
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
            self.sku_table_controller.column_filters.pop(logical_index, None)
        else:
            self.sku_table_controller.column_filters[logical_index] = {"type": "number_range", "min": min_value, "max": max_value}
        self.sku_table_controller.current_page = 1
        self.refresh_sku_table()

    def on_prev_page(self):
        if self.sku_table_controller.previous_page():
            self.refresh_sku_table()

    def on_next_page(self):
        if self.sku_table_controller.next_page(len(self._get_filtered_sorted_rows())):
            self.refresh_sku_table()
