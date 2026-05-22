from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt


class TableController:
    def __init__(self, page_size: int = 100):
        self.page_size = page_size
        self.current_page = 1
        self.sort_column = -1
        self.sort_order = Qt.AscendingOrder
        self.column_filters: dict[int, object] = {}

    def reset_view_state(self) -> None:
        self.current_page = 1
        self.sort_column = -1
        self.sort_order = Qt.AscendingOrder
        self.column_filters.clear()

    def apply(
        self,
        rows: list[dict],
        match_filter: Callable[[dict, int, object], bool],
        sort_value: Callable[[dict, int], object],
    ) -> list[dict]:
        filtered_rows = list(rows)

        for col_idx, filter_value in self.column_filters.items():
            if not filter_value:
                continue
            filtered_rows = [
                row for row in filtered_rows
                if match_filter(row, col_idx, filter_value)
            ]

        if self.sort_column >= 0:
            reverse = self.sort_order == Qt.DescendingOrder
            filtered_rows.sort(
                key=lambda row: sort_value(row, self.sort_column),
                reverse=reverse,
            )

        return filtered_rows

    def total_pages(self, total_rows: int) -> int:
        return max(1, (total_rows + self.page_size - 1) // self.page_size)

    def normalize_page(self, total_rows: int) -> int:
        total_pages = self.total_pages(total_rows)
        if self.current_page < 1:
            self.current_page = 1
        if self.current_page > total_pages:
            self.current_page = total_pages
        return total_pages

    def page_slice(self, rows: list[dict]) -> tuple[list[dict], int]:
        total_pages = self.normalize_page(len(rows))
        start_idx = (self.current_page - 1) * self.page_size
        end_idx = start_idx + self.page_size
        return rows[start_idx:end_idx], total_pages

    def set_sort(self, logical_index: int) -> None:
        if self.sort_column == logical_index:
            self.sort_order = (
                Qt.DescendingOrder
                if self.sort_order == Qt.AscendingOrder
                else Qt.AscendingOrder
            )
        else:
            self.sort_column = logical_index
            self.sort_order = Qt.AscendingOrder
        self.current_page = 1

    def clear_filter(self, logical_index: int) -> None:
        self.column_filters.pop(logical_index, None)
        self.current_page = 1

    def clear_all_filters(self) -> None:
        self.column_filters.clear()
        self.sort_column = -1
        self.current_page = 1

    def previous_page(self) -> bool:
        if self.current_page <= 1:
            return False
        self.current_page -= 1
        return True

    def next_page(self, total_rows: int) -> bool:
        total_pages = self.total_pages(total_rows)
        if self.current_page >= total_pages:
            return False
        self.current_page += 1
        return True
