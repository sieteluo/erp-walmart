from __future__ import annotations

import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.services.alert_service import AlertService
from config.settings import ALERT_CONFIG_PATH


class AlertSettingsWindow(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.alert_service = AlertService()
        self.controls: dict[str, object] = {}
        self._build_ui()
        self.load_config()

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
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("预警阈值设置")
        title.setStyleSheet("font-size: 18px; font-weight: 700;")
        self.path_label = QLabel(f"配置文件：{ALERT_CONFIG_PATH}")
        self.path_label.setStyleSheet("color: #64748b;")
        header.addWidget(title)
        header.addStretch()
        header.addWidget(self.path_label)
        layout.addLayout(header)

        hint = QLabel("修改后保存即可生效。比例类阈值统一用小数填写，例如 0.65 表示 65%。")
        hint.setStyleSheet("color: #475569;")
        layout.addWidget(hint)

        layout.addWidget(self._build_change_rules_group())
        layout.addWidget(self._build_operational_rules_group())

        actions = QHBoxLayout()
        self.btn_reload = QPushButton("重新读取")
        self.btn_reset = QPushButton("恢复默认阈值")
        self.btn_save = QPushButton("保存配置")
        actions.addStretch()
        actions.addWidget(self.btn_reload)
        actions.addWidget(self.btn_reset)
        actions.addWidget(self.btn_save)
        layout.addLayout(actions)

        self.raw_preview = QLabel()
        self.raw_preview.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.raw_preview.setWordWrap(True)
        self.raw_preview.setStyleSheet(
            "QLabel { background: #f8fafc; border: 1px solid #dbe7f3; border-radius: 8px; padding: 10px; color: #334155; }"
        )
        layout.addWidget(self.raw_preview)

        self.status_label = QLabel("就绪")
        self.status_label.setStyleSheet("color: #334155;")
        layout.addWidget(self.status_label)
        layout.addStretch()

        self.btn_reload.clicked.connect(self.load_config)
        self.btn_reset.clicked.connect(self.reset_default_config)
        self.btn_save.clicked.connect(self.save_config)

    def _build_change_rules_group(self) -> QGroupBox:
        box = QGroupBox("趋势类预警")
        layout = QVBoxLayout(box)
        layout.setSpacing(8)
        layout.addWidget(
            self._build_rule_box(
                "订单量异常下滑",
                [
                    ("change_rules.orders_drop.baseline_min", "基线最小订单数", "int", 0, 999999, 1),
                    ("change_rules.orders_drop.trigger_ratio", "触发比例", "float", 0, 10, 0.01),
                    ("change_rules.orders_drop.high_ratio", "高等级比例", "float", 0, 10, 0.01),
                ],
                columns=3,
            )
        )
        layout.addWidget(
            self._build_rule_box(
                "GMV 异常下滑",
                [
                    ("change_rules.gmv_drop.baseline_min", "基线最小 GMV", "float", 0, 99999999, 1),
                    ("change_rules.gmv_drop.trigger_ratio", "触发比例", "float", 0, 10, 0.01),
                    ("change_rules.gmv_drop.high_ratio", "高等级比例", "float", 0, 10, 0.01),
                ],
                columns=3,
            )
        )
        layout.addWidget(
            self._build_rule_box(
                "TACOS / 广告依赖 / 动销率",
                [
                    ("change_rules.tacos_spike.baseline_min", "TACOS 基线最小值", "float", 0, 10, 0.01),
                    ("change_rules.tacos_spike.trigger_ratio", "TACOS 触发比例", "float", 0, 10, 0.01),
                    ("change_rules.tacos_spike.high_ratio", "TACOS 高等级比例", "float", 0, 10, 0.01),
                    ("change_rules.tacos_spike.min_abs_delta", "TACOS 最小绝对增量", "float", 0, 10, 0.01),
                    ("change_rules.ad_dependency_spike.baseline_min", "广告依赖基线最小值", "float", 0, 10, 0.01),
                    ("change_rules.ad_dependency_spike.trigger_ratio", "广告依赖触发比例", "float", 0, 10, 0.01),
                    ("change_rules.ad_dependency_spike.min_abs_delta", "广告依赖最小绝对增量", "float", 0, 10, 0.01),
                    ("change_rules.moving_rate_drop.baseline_min", "动销率基线最小值", "float", 0, 10, 0.01),
                    ("change_rules.moving_rate_drop.trigger_ratio", "动销率触发比例", "float", 0, 10, 0.01),
                    ("change_rules.moving_rate_drop.min_abs_delta", "动销率最小绝对降幅", "float", 0, 10, 0.01),
                ],
                columns=2,
            )
        )
        layout.addWidget(
            self._build_rule_box(
                "库存风险变化",
                [
                    ("change_rules.oos_risk_spike.min_current", "断货风险最小当前值", "int", 0, 999999, 1),
                    ("change_rules.oos_risk_spike.trigger_abs_increase", "断货风险触发绝对增量", "float", 0, 999999, 1),
                    ("change_rules.oos_risk_spike.trigger_ratio", "断货风险触发比例", "float", 0, 10, 0.01),
                    ("change_rules.oos_risk_spike.high_abs_increase", "断货风险高等级绝对增量", "float", 0, 999999, 1),
                    ("change_rules.oos_risk_spike.high_ratio", "断货风险高等级比例", "float", 0, 10, 0.01),
                    ("change_rules.oos_risk_spike.high_min_current", "断货风险高等级最小当前值", "int", 0, 999999, 1),
                    ("change_rules.high_stock_spike.min_current", "高库存最小当前值", "int", 0, 999999, 1),
                    ("change_rules.high_stock_spike.trigger_abs_increase", "高库存触发绝对增量", "float", 0, 999999, 1),
                    ("change_rules.high_stock_spike.trigger_ratio", "高库存触发比例", "float", 0, 10, 0.01),
                    ("change_rules.high_stock_spike.low_severity_max", "高库存低等级上限", "float", 0, 999999, 1),
                ],
                columns=2,
            )
        )
        return box

    def _build_operational_rules_group(self) -> QGroupBox:
        box = QGroupBox("经营类预警")
        layout = QVBoxLayout(box)
        layout.setSpacing(8)
        layout.addWidget(
            self._build_rule_box(
                "超时未上传物流",
                [
                    ("operational_rules.overdue_tracking.enabled", "启用", "bool", 0, 1, 1),
                    ("operational_rules.overdue_tracking.medium_min", "中等级最小单量", "int", 0, 999999, 1),
                    ("operational_rules.overdue_tracking.high_min", "高等级最小单量", "int", 0, 999999, 1),
                ],
                columns=3,
            )
        )
        layout.addWidget(
            self._build_rule_box(
                "异常订单",
                [
                    ("operational_rules.recent_exception_orders.enabled", "启用", "bool", 0, 1, 1),
                    ("operational_rules.recent_exception_orders.lookback_days", "回看天数", "int", 1, 90, 1),
                    ("operational_rules.recent_exception_orders.medium_min", "中等级最小单量", "int", 0, 999999, 1),
                    ("operational_rules.recent_exception_orders.high_min", "高等级最小单量", "int", 0, 999999, 1),
                ],
                columns=4,
            )
        )
        layout.addWidget(
            self._build_rule_box(
                "当前库存结构风险",
                [
                    ("operational_rules.current_oos_risk.enabled", "断货风险启用", "bool", 0, 1, 1),
                    ("operational_rules.current_oos_risk.medium_min", "断货风险中等级阈值", "int", 0, 999999, 1),
                    ("operational_rules.current_oos_risk.high_min", "断货风险高等级阈值", "int", 0, 999999, 1),
                    ("operational_rules.no_movement_with_stock.enabled", "不动销库存启用", "bool", 0, 1, 1),
                    ("operational_rules.no_movement_with_stock.medium_min", "不动销中等级阈值", "int", 0, 999999, 1),
                    ("operational_rules.no_movement_with_stock.high_min", "不动销高等级阈值", "int", 0, 999999, 1),
                ],
                columns=3,
            )
        )
        return box

    def _build_rule_box(
        self,
        title: str,
        fields: list[tuple[str, str, str, float, float, float]],
        columns: int = 2,
    ) -> QGroupBox:
        box = QGroupBox(title)
        grid = QGridLayout(box)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        for index, (key, label, field_type, minimum, maximum, step) in enumerate(fields):
            row = index // columns
            col = index % columns
            grid.addWidget(self._build_field_cell(key, label, field_type, minimum, maximum, step), row, col)
        return box

    def _build_field_cell(
        self,
        key: str,
        label: str,
        field_type: str,
        minimum: float,
        maximum: float,
        step: float,
    ) -> QWidget:
        cell = QWidget()
        layout = QVBoxLayout(cell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        title = QLabel(label)
        title.setStyleSheet("color: #475569; font-size: 12px;")
        layout.addWidget(title)
        layout.addWidget(self._create_control(key, field_type, minimum, maximum, step))
        return cell

    def _create_control(self, key: str, field_type: str, minimum: float, maximum: float, step: float):
        if field_type == "bool":
            control = QCheckBox()
            control.setStyleSheet("padding-top: 4px;")
        elif field_type == "int":
            control = QSpinBox()
            control.setRange(int(minimum), int(maximum))
            control.setSingleStep(int(step))
        else:
            control = QDoubleSpinBox()
            control.setRange(float(minimum), float(maximum))
            control.setDecimals(4)
            control.setSingleStep(float(step))
        control.setMinimumWidth(120)
        self.controls[key] = control
        return control

    @staticmethod
    def _get_nested_value(data: dict, path: str):
        current = data
        for part in path.split("."):
            current = current[part]
        return current

    @staticmethod
    def _set_nested_value(data: dict, path: str, value) -> None:
        current = data
        parts = path.split(".")
        for part in parts[:-1]:
            current = current.setdefault(part, {})
        current[parts[-1]] = value

    def load_config(self) -> None:
        config = self.alert_service.load_config()
        for path, control in self.controls.items():
            value = self._get_nested_value(config, path)
            if isinstance(control, QCheckBox):
                control.setChecked(bool(value))
            elif isinstance(control, QSpinBox):
                control.setValue(int(value))
            elif isinstance(control, QDoubleSpinBox):
                control.setValue(float(value))
        self._refresh_preview(config)
        self.status_label.setText("预警配置已加载")

    def _collect_config(self) -> dict:
        config = self.alert_service.load_config()
        for path, control in self.controls.items():
            if isinstance(control, QCheckBox):
                value = bool(control.isChecked())
            elif isinstance(control, QSpinBox):
                value = int(control.value())
            else:
                value = float(control.value())
            self._set_nested_value(config, path, value)
        return config

    def _refresh_preview(self, config: dict) -> None:
        preview = json.dumps(config, ensure_ascii=False, indent=2)
        self.raw_preview.setText(f"当前配置预览：\n{preview}")

    def save_config(self) -> None:
        try:
            config = self._collect_config()
            self.alert_service.save_config(config)
            self._refresh_preview(config)
            self.status_label.setText("预警配置已保存")
            QMessageBox.information(self, "保存成功", "预警阈值配置已保存。")
        except Exception as exc:
            self.status_label.setText(f"预警配置保存失败：{exc}")
            QMessageBox.critical(self, "保存失败", str(exc))

    def reset_default_config(self) -> None:
        reply = QMessageBox.question(
            self,
            "恢复默认值",
            "这会用系统默认阈值覆盖当前 alert_config.json，是否继续？",
        )
        if reply != QMessageBox.Yes:
            return
        try:
            self.alert_service.save_config(self.alert_service.DEFAULT_CONFIG)
            self.load_config()
            self.status_label.setText("预警配置已恢复默认值")
        except Exception as exc:
            self.status_label.setText(f"恢复默认值失败：{exc}")
            QMessageBox.critical(self, "恢复失败", str(exc))
