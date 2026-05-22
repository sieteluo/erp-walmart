from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)


def set_busy(buttons, busy: bool, status_label=None, text: str = ""):
    for button in buttons:
        button.setEnabled(not busy)
    if status_label is not None and text:
        status_label.setText(text)


def active_filter_count(table_controller) -> int:
    return len([value for value in table_controller.column_filters.values() if value])


def update_pager(page_label, prev_button, next_button, table_controller, total_pages: int):
    page_label.setText(f"\u7b2c {table_controller.current_page} / {total_pages} \u9875")
    prev_button.setEnabled(table_controller.current_page > 1)
    next_button.setEnabled(table_controller.current_page < total_pages)


def open_value_filter_dialog(parent, title: str, values: list[str], current_filter):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(360, 480)
    layout = QVBoxLayout(dialog)
    list_widget = QListWidget()

    selected_values = set(current_filter.get("values", values) if isinstance(current_filter, dict) else values)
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
        return None

    checked_values = []
    for index in range(list_widget.count()):
        item = list_widget.item(index)
        if item.checkState() == Qt.Checked:
            checked_values.append(item.data(Qt.UserRole))
    return checked_values


def open_number_range_dialog(parent, title: str, current_filter):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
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
        return None
    return min_input.text().strip(), max_input.text().strip()


def open_date_range_dialog(parent, title: str, current_filter):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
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
        return None

    start_value = ""
    end_value = ""
    if start_input.date() != start_input.minimumDate():
        start_value = start_input.date().toString("yyyy-MM-dd")
    if end_input.date() != end_input.minimumDate():
        end_value = end_input.date().toString("yyyy-MM-dd")
    return start_value, end_value
