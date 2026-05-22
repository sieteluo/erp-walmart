from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path

from app.utils.export_filename import build_spreadsheet_path, normalize_business_date, normalize_report_word


class ExportFilenameTests(unittest.TestCase):
    def test_build_spreadsheet_path_uses_business_pattern_and_next_version(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            (output_dir / "sku_analysis_20260509_48sku_v1.xlsx").touch()

            path = build_spreadsheet_path(output_dir, "SKU Analysis", date(2026, 5, 9), 48)

        self.assertEqual(path.name, "sku_analysis_20260509_48sku_v2.xlsx")

    def test_normalize_business_date_accepts_hyphenated_date(self) -> None:
        self.assertEqual(normalize_business_date("2026-05-09"), "20260509")

    def test_normalize_report_word_outputs_lower_snake_case(self) -> None:
        self.assertEqual(normalize_report_word("Exception Report"), "exception_report")


if __name__ == "__main__":
    unittest.main()
