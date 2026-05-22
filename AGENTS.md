# Project Instructions for Codex

## Project Context

- This repository is a local Walmart ERP tool built with Python.
- Main stack: `PySide6`, `pandas`, `openpyxl`, `SQLAlchemy`, and local SQLite data under `data/`.
- Primary workflows include Walmart order management, SKU analysis, inventory/ad analysis, Excel export, and Chinese business report generation.
- Important business outputs are usually:
  - Excel spreadsheets in `data/exports/`, `data/reports/`, or temporary spreadsheet folders such as `tmp_excel/`
  - Markdown reports in `data/reports/`

## Working Style

- Prefer modifying existing services and utilities instead of creating parallel export/report flows.
- Before changing export behavior, check existing logic in:
  - `app/services/excel_export_service.py`
  - `app/services/export_service.py`
  - `app/services/report_service.py`
  - `config/settings.py`
- Keep business-facing outputs stable and easy for operators to find.
- When a task touches Excel generation, pay attention to output path, file naming, and whether the result is a formal deliverable or only a temporary file.

## Output Directory Rule

- Do not create a new spreadsheet file until the user confirms the target output directory.
- This applies even if a default directory already exists, including `data/exports/`, `data/reports/`, `tmp_excel/`, or any new folder.
- If the task will generate a new spreadsheet, first tell the user the proposed directory and wait for confirmation.
- If the user has not confirmed the directory yet, ask a concise question instead of generating the file.

## Spreadsheet Naming Rule

- Every newly generated spreadsheet must use this filename pattern:
  - `{report_word}_{YYYYMMDD}_{sku_count}sku_v{n}.xlsx`
- `report_word` must be an English reporting term in lowercase snake case, such as:
  - `daily_report`
  - `weekly_report`
  - `monthly_report`
  - `sku_analysis`
  - `exception_report`
- `YYYYMMDD` should use the business date of the report, not a random timestamp.
- `sku_count` must be the actual SKU count represented by the spreadsheet.
- `v{n}` is the version number, such as `v1`, `v2`, `v3`.
- Do not use Chinese filenames, and do not append extra timestamp fragments unless the user explicitly asks for them.

## Naming Examples

- `daily_report_20260509_48sku_v1.xlsx`
- `weekly_report_20260509_126sku_v2.xlsx`
- `sku_analysis_20260509_312sku_v3.xlsx`

## Report and Spreadsheet Safety

- For formal deliverables, prefer `data/exports/` or `data/reports/` after user confirmation.
- Use `tmp_excel/` only for intermediate or debugging spreadsheets, and still require user confirmation before writing new files there.
- If the task is ambiguous between a temporary spreadsheet and a formal report, ask before generating.
