import re
from typing import Iterable

import pandas as pd


def to_snake_case(value: str) -> str:
    text = "" if value is None else str(value).strip()
    text = re.sub(r"[\r\n\t]+", " ", text)
    text = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("_")
    return text.lower() or "unnamed"


def normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    renamed = []
    seen: dict[str, int] = {}
    for column in df.columns:
        base = to_snake_case(column)
        count = seen.get(base, 0)
        seen[base] = count + 1
        renamed.append(base if count == 0 else f"{base}_{count}")
    result = df.copy()
    result.columns = renamed
    return result


def clean_text(value: object) -> str:
    if pd.isna(value):
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


def join_non_empty(values: Iterable[object], separator: str = "\n") -> str:
    parts = [clean_text(value) for value in values]
    parts = [part for part in parts if part]
    return separator.join(parts)


def append_error(df: pd.DataFrame, row_index: int, message: str) -> None:
    existing = clean_text(df.at[row_index, "error"])
    if not existing:
        df.at[row_index, "error"] = message
        return
    if message in existing:
        return
    df.at[row_index, "error"] = f"{existing} | {message}"
