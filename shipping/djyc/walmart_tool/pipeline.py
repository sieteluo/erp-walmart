from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import pandas as pd

from .ai import AiClient, OpenAICompatibleClient, get_ai_client
from .constants import (
    CONTENT_FIELDS,
    FACTORY_BULLET_COLUMNS,
    FACTORY_CONTENT_FIELD_MAP,
    FIELD_STATUS_COLUMNS,
    TEMPLATE_EXPORT_MAP,
)
from .io_utils import load_table, save_table
from .utils import clean_text, join_non_empty, normalize_columns


@dataclass(slots=True)
class SpreadsheetPipelineConfig:
    factory_sheet_name: str | int | None = 0
    template_sheet_name: str | int | None = 0
    template_merge_key: str | None = None
    review_merge_key: str | None = None


class SpreadsheetPipeline:
    def __init__(
        self,
        ai_client: AiClient | OpenAICompatibleClient | None = None,
        config: SpreadsheetPipelineConfig | None = None,
        ai_provider: str = "mock",
    ) -> None:
        self.ai_client = ai_client or get_ai_client(ai_provider)
        self.config = config or SpreadsheetPipelineConfig()

    def load_factory_table(self, path: str) -> pd.DataFrame:
        df = load_table(path, sheet_name=self.config.factory_sheet_name)
        df = self._promote_embedded_header_row(df)
        df = normalize_columns(df)
        df = self._drop_duplicate_header_row(df)
        return df

    def load_template_table(self, path: str) -> pd.DataFrame:
        return load_table(path, sheet_name=self.config.template_sheet_name)

    def build_review_table(self, factory_df: pd.DataFrame) -> pd.DataFrame:
        review_df = factory_df.copy().reset_index(drop=True)

        raw_title = self._get_series(factory_df, FACTORY_CONTENT_FIELD_MAP["source_title"])
        raw_description = self._get_series(factory_df, FACTORY_CONTENT_FIELD_MAP["source_description"])
        raw_bullets = factory_df.apply(
            lambda row: join_non_empty((row.get(self._normalize_name(name), "") for name in FACTORY_BULLET_COLUMNS), "\n"),
            axis=1,
        )

        review_df["row_id"] = review_df.index + 1
        review_df["raw_title"] = raw_title.map(clean_text)
        review_df["raw_bullets"] = raw_bullets.map(clean_text)
        review_df["raw_description"] = raw_description.map(clean_text)

        review_df["source_title"] = review_df["raw_title"]
        review_df["source_bullets"] = review_df["raw_bullets"]
        review_df["source_description"] = review_df["raw_description"]

        for field in CONTENT_FIELDS:
            review_df[f"ai_{field}"] = ""
            review_df[f"final_{field}"] = review_df[f"source_{field}"]
            review_df[f"{field}_status"] = "pending"
            review_df[f"{field}_error"] = ""

        review_df["status"] = "pending"
        review_df["error"] = ""
        return review_df

    def generate_candidates(
        self,
        review_df: pd.DataFrame,
        row_indices: Iterable[int] | None = None,
        fields: Iterable[str] | None = None,
    ) -> pd.DataFrame:
        target_rows = list(review_df.index if row_indices is None else row_indices)
        target_fields = tuple(CONTENT_FIELDS if fields is None else fields)

        for field in target_fields:
            self._validate_field(field)
            self._ensure_object_column(review_df, f"ai_{field}")
            self._ensure_object_column(review_df, f"{field}_status")
            self._ensure_object_column(review_df, f"{field}_error")

        self._ensure_object_column(review_df, "status")
        self._ensure_object_column(review_df, "error")

        for row_index in target_rows:
            row_context = review_df.loc[row_index].to_dict()
            for field in target_fields:
                try:
                    source_value = clean_text(review_df.at[row_index, f"source_{field}"])
                    if not source_value:
                        review_df.at[row_index, f"ai_{field}"] = ""
                        review_df.at[row_index, f"{field}_status"] = "failed"
                        self._set_field_error(review_df, row_index, field, "source text is empty")
                        continue

                    generated = self._generate_field_content(field, source_value, row_context)
                    review_df.at[row_index, f"ai_{field}"] = clean_text(generated)
                    review_df.at[row_index, f"{field}_status"] = "generated"
                    self._set_field_error(review_df, row_index, field, "")
                except Exception as exc:
                    review_df.at[row_index, f"{field}_status"] = "failed"
                    self._set_field_error(review_df, row_index, field, str(exc))

            self._refresh_row_status(review_df, row_index)
            self._refresh_error_summary(review_df, row_index)

        return review_df

    def regenerate_field(self, review_df: pd.DataFrame, row_index: int, field: str) -> pd.DataFrame:
        self._validate_field(field)
        return self.generate_candidates(review_df, row_indices=[row_index], fields=[field])

    def select_final_from_ai(
        self,
        review_df: pd.DataFrame,
        row_indices: Iterable[int] | None = None,
        fields: Iterable[str] | None = None,
    ) -> pd.DataFrame:
        target_rows = list(review_df.index if row_indices is None else row_indices)
        target_fields = tuple(CONTENT_FIELDS if fields is None else fields)
        for field in target_fields:
            self._validate_field(field)

        for row_index in target_rows:
            for field in target_fields:
                ai_value = clean_text(review_df.at[row_index, f"ai_{field}"])
                if not ai_value:
                    continue
                review_df.at[row_index, f"final_{field}"] = ai_value
                if review_df.at[row_index, f"{field}_status"] not in {"failed", "edited", "approved"}:
                    review_df.at[row_index, f"{field}_status"] = "generated"
            self._refresh_row_status(review_df, row_index)
        return review_df

    def set_final_value(self, review_df: pd.DataFrame, row_index: int, field: str, value: str) -> pd.DataFrame:
        self._validate_field(field)
        review_df.at[row_index, f"final_{field}"] = clean_text(value)
        review_df.at[row_index, f"{field}_status"] = "edited"
        self._refresh_row_status(review_df, row_index)
        return review_df

    def approve_row(self, review_df: pd.DataFrame, row_index: int) -> pd.DataFrame:
        for field in CONTENT_FIELDS:
            if review_df.at[row_index, f"{field}_status"] != "failed":
                review_df.at[row_index, f"{field}_status"] = "approved"
        self._refresh_row_status(review_df, row_index)
        return review_df

    def export_review_table(self, review_df: pd.DataFrame, path: str) -> None:
        save_table(review_df, path)

    def export_upload_table(self, review_df: pd.DataFrame, template_df: pd.DataFrame, path: str) -> pd.DataFrame:
        upload_df = template_df.copy()

        merge_ready = bool(self.config.template_merge_key and self.config.review_merge_key)
        auto_merge_ready = "SKU" in upload_df.columns and "item_code" in review_df.columns

        if merge_ready:
            upload_df = self._fill_template_by_key(upload_df, review_df)
        elif auto_merge_ready:
            temp_config = SpreadsheetPipelineConfig(
                factory_sheet_name=self.config.factory_sheet_name,
                template_sheet_name=self.config.template_sheet_name,
                template_merge_key="SKU",
                review_merge_key="item_code",
            )
            upload_df = SpreadsheetPipeline(self.ai_client, temp_config)._fill_template_by_key(upload_df, review_df)
        else:
            if len(upload_df) != len(review_df):
                raise ValueError("template row count must match review row count when merge keys are not provided")
            for final_column, template_column in TEMPLATE_EXPORT_MAP.items():
                upload_df[template_column] = review_df[final_column].values

        save_table(upload_df, path)
        return upload_df

    def run(
        self,
        factory_path: str,
        template_path: str,
        review_output_path: str,
        upload_output_path: str,
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        factory_df = self.load_factory_table(factory_path)
        template_df = self.load_template_table(template_path)
        review_df = self.build_review_table(factory_df)
        review_df = self.generate_candidates(review_df)
        review_df = self.select_final_from_ai(review_df)
        self.export_review_table(review_df, review_output_path)
        upload_df = self.export_upload_table(review_df, template_df, upload_output_path)
        return review_df, upload_df

    def _fill_template_by_key(self, template_df: pd.DataFrame, review_df: pd.DataFrame) -> pd.DataFrame:
        template_key = self.config.template_merge_key
        review_key = self.config.review_merge_key
        assert template_key is not None
        assert review_key is not None

        if template_key not in template_df.columns:
            raise KeyError(f"template key column not found: {template_key}")
        if review_key not in review_df.columns:
            raise KeyError(f"review key column not found: {review_key}")

        review_lookup = review_df.set_index(review_key)
        for template_column in TEMPLATE_EXPORT_MAP.values():
            if template_column in template_df.columns:
                template_df[template_column] = template_df[template_column].astype("object")
        for row_index, key_value in template_df[template_key].items():
            if key_value not in review_lookup.index:
                continue
            for final_column, template_column in TEMPLATE_EXPORT_MAP.items():
                template_df.at[row_index, template_column] = review_lookup.at[key_value, final_column]
        return template_df

    def _refresh_row_status(self, review_df: pd.DataFrame, row_index: int) -> None:
        statuses = [review_df.at[row_index, column] for column in FIELD_STATUS_COLUMNS]
        if any(status == "failed" for status in statuses):
            review_df.at[row_index, "status"] = "failed"
        elif any(status == "pending" for status in statuses):
            review_df.at[row_index, "status"] = "pending"
        elif any(status == "edited" for status in statuses):
            review_df.at[row_index, "status"] = "edited"
        elif all(status == "approved" for status in statuses):
            review_df.at[row_index, "status"] = "approved"
        else:
            review_df.at[row_index, "status"] = "generated"

    def _refresh_error_summary(self, review_df: pd.DataFrame, row_index: int) -> None:
        messages = []
        for field in CONTENT_FIELDS:
            message = clean_text(review_df.at[row_index, f"{field}_error"])
            if message:
                messages.append(f"{field}: {message}")
        review_df.at[row_index, "error"] = " | ".join(messages)

    def _set_field_error(self, review_df: pd.DataFrame, row_index: int, field: str, message: str) -> None:
        self._ensure_object_column(review_df, f"{field}_error")
        review_df.at[row_index, f"{field}_error"] = clean_text(message)

    def _generate_field_content(self, field: str, source_value: str, row_context: dict[str, object]) -> str:
        if isinstance(self.ai_client, OpenAICompatibleClient):
            prompt = self._build_generation_prompt(field, source_value, row_context)
            return self.ai_client.generate(prompt)
        return self.ai_client.generate(field, source_value, row_context)

    def _build_generation_prompt(self, field: str, source_value: str, row_context: dict[str, object]) -> str:
        item_code = clean_text(row_context.get("item_code", ""))
        title = clean_text(row_context.get("source_title", ""))
        instructions = {
            "title": "Rewrite the product title for Walmart listing usage. Return plain text only.",
            "bullets": "Rewrite the product bullet points. Return plain text only, one bullet per line.",
            "description": "Rewrite the long description for Walmart listing usage. Return plain text only.",
        }
        return "\n".join(
            [
                "You are generating Walmart listing content.",
                "Only process the requested content field.",
                "Do not add JSON, labels, or commentary.",
                f"Target field: {field}",
                f"Item code: {item_code}",
                f"Reference title: {title}",
                instructions[field],
                "",
                "Source content:",
                source_value,
            ]
        )

    def _get_series(self, df: pd.DataFrame, source_column: str) -> pd.Series:
        normalized = self._normalize_name(source_column)
        if normalized in df.columns:
            return df[normalized]
        return pd.Series([""] * len(df), index=df.index, dtype="object")

    def _drop_duplicate_header_row(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return df
        first_row = df.iloc[0].fillna("").astype(str).str.strip().str.lower()
        special_checks = (
            ("item_code", "item code"),
            ("产品名称", "产品名称"),
            ("产品描述", "产品描述"),
        )
        for column_name, expected in special_checks:
            normalized = self._normalize_name(column_name)
            if normalized in df.columns and first_row.get(normalized) == expected:
                return df.iloc[1:].reset_index(drop=True)
        matches = sum(first_row.iloc[i] == str(df.columns[i]).strip().lower() for i in range(len(df.columns)))
        if matches >= max(3, len(df.columns) // 5):
            return df.iloc[1:].reset_index(drop=True)
        return df

    def _promote_embedded_header_row(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return df

        unnamed_count = sum(str(column).lower().startswith("unnamed:") for column in df.columns)
        first_row = df.iloc[0].fillna("").astype(str).str.strip()
        non_empty_cells = int((first_row != "").sum())

        if unnamed_count < 5 or non_empty_cells < 5:
            return df

        promoted_columns = []
        for column, first_value in zip(df.columns, first_row):
            header_value = first_value if first_value else str(column)
            promoted_columns.append(str(header_value).strip())

        promoted_df = df.iloc[1:].reset_index(drop=True).copy()
        promoted_df.columns = promoted_columns
        return promoted_df

    def _normalize_name(self, column_name: str) -> str:
        return normalize_columns(pd.DataFrame(columns=[column_name])).columns[0]

    def _validate_field(self, field: str) -> None:
        if field not in CONTENT_FIELDS:
            raise ValueError(f"unsupported content field: {field}")

    def _ensure_object_column(self, review_df: pd.DataFrame, column_name: str) -> None:
        if column_name not in review_df.columns:
            review_df[column_name] = ""
            return
        if str(review_df[column_name].dtype) != "object":
            review_df[column_name] = review_df[column_name].astype("object")
