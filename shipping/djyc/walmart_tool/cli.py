from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

from .pipeline import SpreadsheetPipeline, SpreadsheetPipelineConfig


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate Walmart content review and upload files from factory sheets.")
    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser("run", help="Run the main factory-to-template pipeline.")
    run_parser.add_argument("--factory-file", required=True, help="Path to the factory Excel/CSV file.")
    run_parser.add_argument("--template-file", required=True, help="Path to the Walmart template Excel/CSV file.")
    run_parser.add_argument("--factory-sheet", default=0, help="Factory sheet name or index.")
    run_parser.add_argument("--template-sheet", default=0, help="Template sheet name or index.")
    run_parser.add_argument("--output-dir", default="output", help="Directory for generated files.")
    run_parser.add_argument("--template-merge-key", default=None, help="Optional template key column name.")
    run_parser.add_argument("--review-merge-key", default=None, help="Optional review key column name.")
    run_parser.add_argument("--provider", default="mock", help="AI provider: mock or openai.")

    regenerate_parser = subparsers.add_parser("regenerate", help="Regenerate one field for one review row.")
    regenerate_parser.add_argument("--input", required=True, help="Path to review_output.xlsx.")
    regenerate_parser.add_argument("--output", required=True, help="Output path for updated review file.")
    regenerate_parser.add_argument("--row-id", type=int, default=None, help="Target row_id value.")
    regenerate_parser.add_argument("--source-sku", default=None, help="Target source SKU or item_code.")
    regenerate_parser.add_argument("--field", required=True, choices=["title", "bullets", "description"], help="Field to regenerate.")
    regenerate_parser.add_argument("--provider", default="mock", help="AI provider: mock or openai.")

    return parser


def parse_sheet_name(value: str):
    try:
        return int(value)
    except ValueError:
        return value


def run_pipeline(args: argparse.Namespace) -> None:
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    config = SpreadsheetPipelineConfig(
        factory_sheet_name=parse_sheet_name(str(args.factory_sheet)),
        template_sheet_name=parse_sheet_name(str(args.template_sheet)),
        template_merge_key=args.template_merge_key,
        review_merge_key=args.review_merge_key,
    )
    pipeline = SpreadsheetPipeline(config=config, ai_provider=args.provider)

    review_path = output_dir / "review_output.xlsx"
    upload_path = output_dir / "walmart_upload.xlsx"

    review_df, upload_df = pipeline.run(
        factory_path=args.factory_file,
        template_path=args.template_file,
        review_output_path=str(review_path),
        upload_output_path=str(upload_path),
    )

    print(f"review rows: {len(review_df)}")
    print(f"upload rows: {len(upload_df)}")
    print(f"review output: {review_path}")
    print(f"upload output: {upload_path}")


def regenerate_field(args: argparse.Namespace) -> None:
    if args.row_id is None and not args.source_sku:
        raise ValueError("either --row-id or --source-sku is required")

    review_df = pd.read_excel(args.input)
    pipeline = SpreadsheetPipeline(ai_provider=args.provider)
    row_index = resolve_target_row(review_df, args.row_id, args.source_sku)
    updated_df = pipeline.regenerate_field(review_df, row_index=row_index, field=args.field)
    updated_df.to_excel(args.output, index=False)

    print(f"updated row index: {row_index}")
    print(f"updated field: {args.field}")
    print(f"output: {args.output}")


def resolve_target_row(review_df: pd.DataFrame, row_id: int | None, source_sku: str | None) -> int:
    matched_rows = review_df

    if row_id is not None:
        if "row_id" not in review_df.columns:
            raise KeyError("row_id column not found in review file")
        matched_rows = matched_rows.loc[matched_rows["row_id"] == row_id]

    if source_sku:
        sku_columns = [column for column in ("source_sku", "item_code", "raw_sku") if column in matched_rows.columns]
        if not sku_columns:
            raise KeyError("no SKU-like column found in review file")
        sku_column = sku_columns[0]
        matched_rows = matched_rows.loc[matched_rows[sku_column].astype(str) == str(source_sku)]

    if matched_rows.empty:
        raise ValueError("target row not found")
    if len(matched_rows) > 1:
        raise ValueError("multiple rows matched; narrow the target with --row-id or --source-sku")

    return int(matched_rows.index[0])


def main() -> None:
    parser = build_parser()
    raw_args = sys.argv[1:]
    known_commands = {"run", "regenerate"}
    if raw_args and raw_args[0] not in known_commands:
        raw_args = ["run", *raw_args]
    args = parser.parse_args(raw_args)

    if args.command == "run":
        run_pipeline(args)
        return

    if args.command == "regenerate":
        regenerate_field(args)
        return

    parser.error(f"unsupported command: {args.command}")


if __name__ == "__main__":
    main()
