from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.services.order_sync_service import OrderSyncService
from app.services.store_service import StoreService
from app.ui.task_runner import TaskRunner


class OrderSyncWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Walmart\u8ba2\u5355\u540c\u6b65")
        self.resize(900, 620)
        self._adjust_window_position()

        self.store_service = StoreService()
        self.order_sync_service = OrderSyncService()
        self.task_runner = TaskRunner(self)

        self._build_ui()
        self._load_store_options()

    def _adjust_window_position(self):
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        target_width = min(max(available.width() - 120, 760), 900)
        target_height = min(max(available.height() - 140, 560), 620)
        self.resize(target_width, target_height)
        x = available.x() + max(20, (available.width() - target_width) // 2)
        y = available.y() + max(20, (available.height() - target_height) // 2)
        self.move(x, y)

    def _build_ui(self):
        main_layout = QVBoxLayout(self)

        form_layout = QFormLayout()
        self.store_combo = QComboBox()
        self.base_url_input = QLineEdit()
        self.base_url_input.setPlaceholderText("\u9ed8\u8ba4 https://marketplace.walmartapis.com")
        self.client_id_input = QLineEdit()
        self.client_secret_input = QLineEdit()
        self.client_secret_input.setEchoMode(QLineEdit.Password)
        self.service_name_input = QLineEdit()
        self.service_name_input.setPlaceholderText("\u9ed8\u8ba4 Walmart Marketplace")

        form_layout.addRow("\u5e97\u94fa", self.store_combo)
        form_layout.addRow("API\u5730\u5740", self.base_url_input)
        form_layout.addRow("Client ID", self.client_id_input)
        form_layout.addRow("Client Secret", self.client_secret_input)
        form_layout.addRow("\u670d\u52a1\u540d", self.service_name_input)
        main_layout.addLayout(form_layout)

        tips = QLabel(
            "Sync modes: latest order sync writes recent order headers first and only refreshes details when needed; "
            "missing-detail refresh scans local recent orders and only backfills incomplete records."
        )
        tips.setStyleSheet("color: #666666;")
        tips.setWordWrap(True)
        main_layout.addWidget(tips)

        action_bar = QHBoxLayout()
        self.btn_save_config = QPushButton("\u4fdd\u5b58\u5e97\u94faAPI\u914d\u7f6e")
        self.btn_sync = QPushButton("同步最近3天订单")
        self.btn_refresh_tracking = QPushButton("补刷缺失详情/物流")
        self.btn_sync_quarter = QPushButton("\u540c\u6b65\u8fd1\u4e09\u4e2a\u6708\u8ba2\u5355")
        action_bar.addWidget(self.btn_save_config)
        action_bar.addWidget(self.btn_sync)
        action_bar.addWidget(self.btn_refresh_tracking)
        action_bar.addWidget(self.btn_sync_quarter)
        action_bar.addStretch()
        main_layout.addLayout(action_bar)

        self.result_text = QPlainTextEdit()
        self.result_text.setReadOnly(True)
        self.result_text.setPlaceholderText("\u540c\u6b65\u7ed3\u679c\u4f1a\u663e\u793a\u5728\u8fd9\u91cc\u3002")
        main_layout.addWidget(self.result_text, 1)

        progress_layout = QHBoxLayout()
        self.progress_label = QLabel("\u5f85\u547d")
        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        progress_layout.addWidget(self.progress_label)
        progress_layout.addWidget(self.progress_bar, 1)
        main_layout.addLayout(progress_layout)

        self.status_label = QLabel("\u5c31\u7eea")
        self.status_label.setAlignment(Qt.AlignLeft)
        main_layout.addWidget(self.status_label)

        self.store_combo.currentIndexChanged.connect(self.on_store_changed)
        self.btn_save_config.clicked.connect(self.on_save_config)
        self.btn_sync.clicked.connect(lambda: self.on_sync(days=3))
        self.btn_refresh_tracking.clicked.connect(self.on_refresh_recent_wfs_tracking)
        self.btn_sync_quarter.clicked.connect(lambda: self.on_sync(days=90))

    def _load_store_options(self):
        self.store_combo.clear()
        for store in self.store_service.get_store_list():
            self.store_combo.addItem(
                f"{store['store_name']} ({store['store_code']})",
                {"store_code": store["store_code"], "store_name": store["store_name"]},
            )
        if self.store_combo.count() > 0:
            self.on_store_changed()

    def _get_current_store(self) -> tuple[str, str]:
        current = self.store_combo.currentData()
        if isinstance(current, dict):
            return current.get("store_code", ""), current.get("store_name", "")
        return "", ""

    def _set_busy(self, busy: bool, text: str = ""):
        for button in (self.btn_sync, self.btn_refresh_tracking, self.btn_sync_quarter, self.btn_save_config):
            button.setEnabled(not busy)
        if text:
            self.status_label.setText(text)
            self.progress_label.setText(text)
        if busy:
            self.progress_bar.setRange(0, 0)
        else:
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(0)

    def _update_progress(self, payload: dict):
        message = str(payload.get("message", "") or "\u5904\u7406\u4e2d...")
        current = payload.get("current")
        total = payload.get("total")
        self.progress_label.setText(message)
        self.status_label.setText(message)
        if current is not None and total:
            self.progress_bar.setRange(0, int(total))
            self.progress_bar.setValue(min(int(current), int(total)))
            detail = f"{message} ({int(current)}/{int(total)})"
        else:
            self.progress_bar.setRange(0, 0)
            detail = message
        self.result_text.setPlainText(f"\u6267\u884c\u4e2d...\n\n{detail}")

    def on_store_changed(self):
        store_code, _ = self._get_current_store()
        config = self.order_sync_service.get_store_api_config(store_code) if store_code else {}
        self.base_url_input.setText(config.get("base_url", "https://marketplace.walmartapis.com"))
        self.client_id_input.setText(config.get("client_id", ""))
        self.client_secret_input.setText(config.get("client_secret", ""))
        self.service_name_input.setText(config.get("service_name", "Walmart Marketplace"))

    def on_save_config(self):
        store_code, _ = self._get_current_store()
        if not store_code:
            QMessageBox.warning(self, "\u63d0\u793a", "\u8bf7\u5148\u9009\u62e9\u5e97\u94fa\u3002")
            return
        self.order_sync_service.save_store_api_config(
            store_code,
            {
                "base_url": self.base_url_input.text().strip(),
                "client_id": self.client_id_input.text().strip(),
                "client_secret": self.client_secret_input.text().strip(),
                "service_name": self.service_name_input.text().strip(),
            },
        )
        self.status_label.setText("\u5e97\u94fa API \u914d\u7f6e\u5df2\u4fdd\u5b58")
        QMessageBox.information(self, "\u4fdd\u5b58\u6210\u529f", "\u5f53\u524d\u5e97\u94fa API \u914d\u7f6e\u5df2\u4fdd\u5b58\u3002")

    def on_sync(self, days: int = 3):
        store_code, store_name = self._get_current_store()
        if not store_code:
            QMessageBox.warning(self, "\u63d0\u793a", "\u8bf7\u5148\u9009\u62e9\u5e97\u94fa\u3002")
            return

        if days >= 90:
            sync_label = "\u8fd1\u4e09\u4e2a\u6708\u8ba2\u5355"
            mode_text = "\u5148\u5199\u8ba2\u5355\u5934\uff0c\u518d\u8865\u62c9\u8be6\u60c5\uff08\u8fd1\u4e09\u4e2a\u6708\uff09"
        else:
            sync_label = f"\u6700\u8fd1{days}\u5929\u8ba2\u5355"
            mode_text = f"\u6700\u65b0\u8ba2\u5355\u540c\u6b65\uff1a\u5148\u5199\u8ba2\u5355\u5934\uff0c\u518d\u6309\u9700\u8865\u62c9\u8be6\u60c5\uff08\u6700\u8fd1{days}\u5929\uff09"

        self._set_busy(True, f"\u6b63\u5728\u540c\u6b65{sync_label}\uff0c\u8bf7\u7a0d\u5019...")

        def task(report_progress):
            return self.order_sync_service.sync_recent_orders(
                store_code,
                store_name,
                days=days,
                progress_callback=report_progress,
            )

        def on_success(result):
            lines = [
                f"\u5e97\u94fa\uff1a{store_name} ({store_code})",
                f"\u540c\u6b65\u6a21\u5f0f\uff1a{mode_text}",
                "\u6267\u884c\u987a\u5e8f\uff1a\u5148\u5199\u8ba2\u5355\u5934 -> \u518d\u6309\u9700\u8865\u62c9\u8be6\u60c5 -> \u6700\u540e\u66f4\u65b0\u8ba2\u5355\u660e\u7ec6",
                f"\u672c\u6b21\u8303\u56f4\uff1a{result['range_start']} \u81f3 {result['range_end']}",
                f"\u6279\u6b21ID\uff1a{result['batch_id']}",
                f"API\u8fd4\u56de\u8ba2\u5355\u6570\uff1a{result.get('api_order_count', 0)}",
                f"\u8865\u62c9\u8be6\u60c5\u6570\uff1a{result.get('api_detail_refresh_count', 0)}",
                f"API\u6700\u65b0\u8ba2\u5355\u65f6\u95f4\uff1a{result.get('api_latest_order_time', '') or 'N/A'}",
                f"API\u8ba2\u5355\u53f7\u6837\u4f8b\uff1a{', '.join(result.get('api_order_ids', [])) or 'N/A'}",
                f"\u65b0\u589e\u8ba2\u5355\uff1a{result['new_order_count']}",
                f"\u66f4\u65b0\u8ba2\u5355\uff1a{result['updated_order_count']}",
                f"\u5931\u8d25\u8ba2\u5355\uff1a{result['failed_order_count']}",
                f"\u672c\u6b21\u72b6\u6001\uff1a{result['status']}",
                "",
                result["message"],
            ]
            self.result_text.setPlainText("\n".join(lines))
            self.status_label.setText(result["message"])
            QMessageBox.information(self, "\u540c\u6b65\u5b8c\u6210", result["message"])

        def on_error(message: str):
            self.result_text.setPlainText(f"\u540c\u6b65\u5931\u8d25\n\n\u9519\u8bef\u4fe1\u606f\uff1a{message}")
            self.status_label.setText(f"\u8ba2\u5355\u540c\u6b65\u5931\u8d25\uff1a{message}")
            QMessageBox.critical(self, "\u540c\u6b65\u5931\u8d25", message)

        self.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_progress=self._update_progress,
            on_finished=lambda: self._set_busy(False),
        )

    def on_refresh_recent_wfs_tracking(self):
        store_code, store_name = self._get_current_store()
        if not store_code:
            QMessageBox.warning(self, "\u63d0\u793a", "\u8bf7\u5148\u9009\u62e9\u5e97\u94fa\u3002")
            return

        self._set_busy(True, "\u6b63\u5728\u8865\u5237\u7f3a\u5c11\u8be6\u60c5/\u7269\u6d41\u7684\u672c\u5730\u8ba2\u5355\uff0c\u8bf7\u7a0d\u5019...")

        def task(report_progress):
            return self.order_sync_service.refresh_recent_order_details(
                store_code,
                store_name,
                days=7,
                progress_callback=report_progress,
            )

        def on_success(result):
            lines = [
                f"\u5e97\u94fa\uff1a{store_name} ({store_code})",
                "\u540c\u6b65\u6a21\u5f0f\uff1a\u8865\u5237\u7f3a\u5c11\u8be6\u60c5/\u7269\u6d41\u7684\u672c\u5730\u8ba2\u5355",
                "\u6267\u884c\u987a\u5e8f\uff1a\u626b\u63cf\u672c\u5730\u5f85\u8865\u8ba2\u5355 -> \u8865\u62c9\u8be6\u60c5 -> \u66f4\u65b0\u7269\u6d41\u548c\u660e\u7ec6",
                f"\u672c\u6b21\u8303\u56f4\uff1a{result['range_start']} \u81f3 {result['range_end']}",
                f"\u6279\u6b21ID\uff1a{result['batch_id']}",
                f"API\u8fd4\u56de\u8ba2\u5355\u6570\uff1a{result.get('api_order_count', 0)}",
                f"\u8865\u62c9\u8be6\u60c5\u6570\uff1a{result.get('api_detail_refresh_count', 0)}",
                f"API\u6700\u65b0\u8ba2\u5355\u65f6\u95f4\uff1a{result.get('api_latest_order_time', '') or 'N/A'}",
                f"API\u8ba2\u5355\u53f7\u6837\u4f8b\uff1a{', '.join(result.get('api_order_ids', [])) or 'N/A'}",
                f"\u65b0\u589e\u8ba2\u5355\uff1a{result['new_order_count']}",
                f"\u66f4\u65b0\u8ba2\u5355\uff1a{result['updated_order_count']}",
                f"\u5931\u8d25\u8ba2\u5355\uff1a{result['failed_order_count']}",
                f"\u672c\u6b21\u72b6\u6001\uff1a{result['status']}",
                "",
                result["message"],
            ]
            self.result_text.setPlainText("\n".join(lines))
            message = (
                f"\u8865\u5237\u7f3a\u8be6\u60c5\u8ba2\u5355\u5b8c\u6210\uff1a\u66f4\u65b0 {result['updated_order_count']}\uff0c"
                f"\u5931\u8d25 {result['failed_order_count']}\uff0c\u8865\u62c9\u8be6\u60c5 {result.get('api_detail_refresh_count', 0)}"
            )
            self.status_label.setText(message)
            QMessageBox.information(self, "\u5b8c\u6210", message)

        def on_error(message: str):
            self.result_text.setPlainText(f"\u8865\u5237\u5931\u8d25\n\n\u9519\u8bef\u4fe1\u606f\uff1a{message}")
            self.status_label.setText(f"\u8865\u5237\u8be6\u60c5/\u7269\u6d41\u5931\u8d25\uff1a{message}")
            QMessageBox.critical(self, "\u5931\u8d25", message)

        self.task_runner.run(
            task,
            on_success=on_success,
            on_error=on_error,
            on_progress=self._update_progress,
            on_finished=lambda: self._set_busy(False),
        )
