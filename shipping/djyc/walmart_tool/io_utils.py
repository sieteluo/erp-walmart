from __future__ import annotations

from pathlib import Path

import pandas as pd


def load_table(path: str, sheet_name: str | int | None = 0) -> pd.DataFrame:
    suffix = Path(path).suffix.lower()
    if suffix in {".xlsx", ".xlsm", ".xls"}:
        return pd.read_excel(path, sheet_name=sheet_name)
    if suffix == ".csv":
        return pd.read_csv(path)
    raise ValueError(f"unsupported file type: {suffix}")


def save_table(df: pd.DataFrame, path: str) -> None:
    suffix = Path(path).suffix.lower()
    if suffix == ".csv":
        df.to_csv(path, index=False)
        return
    if suffix in {".xlsx", ".xlsm", ".xls"}:
        df.to_excel(path, index=False)
        return
    raise ValueError(f"unsupported file type: {suffix}")
