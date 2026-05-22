from __future__ import annotations

import re

from PySide6.QtWidgets import QLabel, QTableWidget


_NUMBER_PATTERN = re.compile(r"^\(?[-+]?\$?\s*\d[\d,]*(?:\.\d+)?\s*%?\)?$")


def _parse_visible_number(value: str) -> float | None:
    text = str(value or "").strip()
    if not text or not _NUMBER_PATTERN.match(text):
        return None

    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()").replace("$", "").replace(",", "").replace("%", "").strip()
    try:
        number = float(text)
    except ValueError:
        return None
    return -number if negative else number


def _format_number(value: float) -> str:
    if abs(value) >= 1000:
        return f"{value:,.2f}"
    return f"{value:.2f}"


def build_selection_summary(table: QTableWidget) -> str:
    selected_items = table.selectedItems()
    if not selected_items:
        return ""

    numbers = []
    for item in selected_items:
        number = _parse_visible_number(item.text())
        if number is not None:
            numbers.append(number)

    selected_count = len(selected_items)
    if not numbers:
        return f"Selected: {selected_count} cells | No numeric values"

    total = sum(numbers)
    average = total / len(numbers)
    return (
        f"Selected: {selected_count} cells | Numeric: {len(numbers)} | "
        f"Sum: {_format_number(total)} | Average: {_format_number(average)}"
    )


def set_status_with_selection_summary(status_label: QLabel, base_text: str, table: QTableWidget) -> None:
    summary = build_selection_summary(table)
    if summary:
        status_label.setText(f"{base_text} | {summary}" if base_text else summary)
    else:
        status_label.setText(base_text)
