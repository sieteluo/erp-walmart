from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path


def normalize_business_date(value: date | datetime | str | None) -> str:
    if isinstance(value, datetime):
        return value.strftime("%Y%m%d")
    if isinstance(value, date):
        return value.strftime("%Y%m%d")

    text = str(value or "").strip()
    if not text:
        return datetime.now().strftime("%Y%m%d")

    compact = re.sub(r"\D", "", text)
    if len(compact) >= 8:
        return compact[:8]
    return datetime.now().strftime("%Y%m%d")


def normalize_report_word(value: str) -> str:
    text = re.sub(r"[^a-zA-Z0-9]+", "_", str(value or "").strip().lower())
    text = re.sub(r"_+", "_", text).strip("_")
    return text or "report"


def build_spreadsheet_path(
    output_dir: Path,
    report_word: str,
    business_date: date | datetime | str | None,
    sku_count: int,
) -> Path:
    output_dir = Path(output_dir)
    normalized_word = normalize_report_word(report_word)
    date_part = normalize_business_date(business_date)
    safe_sku_count = max(0, int(sku_count or 0))
    prefix = f"{normalized_word}_{date_part}_{safe_sku_count}sku_v"
    existing_versions = []

    for path in output_dir.glob(f"{prefix}*.xlsx"):
        match = re.fullmatch(rf"{re.escape(prefix)}(\d+)\.xlsx", path.name)
        if match:
            existing_versions.append(int(match.group(1)))

    next_version = max(existing_versions, default=0) + 1
    return output_dir / f"{prefix}{next_version}.xlsx"
