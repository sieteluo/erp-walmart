from __future__ import annotations

import csv
import html
import re
from pathlib import Path
from typing import Any

import pandas as pd


SOURCE_PATH = Path(r"D:\Lucas\important\上传表\Peluomoz WFS产品表格0415.xlsx")
CURRENT_CSV = Path(r"C:\Users\Administrator\Desktop\Super Browser\Shopify\shopify_002_products_import.csv")
OUTPUT_CSV = Path(r"C:\Users\Administrator\Desktop\Super Browser\Shopify\shopify_002_products_beautified.csv")
TOP8_CSV = Path(r"C:\Users\Administrator\Desktop\Super Browser\Shopify\shopify_002_homepage_top8.csv")


TITLE_MAP = {
    "WMOCHBLUEF": "Peluomoz Outdoor Cat Feeding Shelter, Navy Blue",
    "WMOCHGREENF": "Peluomoz Outdoor Cat Feeding Shelter, Green",
    "886697415201-MWHDKLS41*41*35": "Peluomoz Indoor Cat House with Scratch Pad, Green Flower",
    "886697415201-MWGZKLS41*41*35": "Peluomoz Indoor Cat House with Scratch Pad, Green Plaid",
    "WMGRFOCU": "Peluomoz Curved Cat Wall Perch with Foam Mat, Gray",
    "WMCATSH2P": "Peluomoz 2-Piece Cat Wall Shelf Set with Scratching Mat",
    "WMGRSICU": "Peluomoz Curved Cat Wall Perch with Sisal Mat, Gray",
    "WM2P4SS1PSH": "Peluomoz Cat Wall Set with Shelf and Stair Ladders",
    "WMCAT2P2SS": "Peluomoz Reversible Cat Stair Shelf Set with Sisal Rope",
    "WMNEW2P4SS": "Peluomoz 4-Step Reversible Cat Stair Shelf Set",
    "WMGRFOCU12": "Peluomoz Cat Wall Set with Steps and Curved Foam Perch",
    "WMCATSH1P": "Peluomoz Floating Cat Wall Shelf with Scratching Mat",
    "WMBEFOCU": "Peluomoz Curved Cat Wall Perch with Foam Mat, Beige",
    "WMGRSICU12": "Peluomoz Cat Wall Set with Steps and Curved Sisal Perch",
    "WMSICU": "Peluomoz Curved Cat Wall Perch with Sisal Mat",
    "WMBEFOCU1124STEP": "Peluomoz Cat Wall Set with Steps and Curved Foam Perches",
    "WMWCSPBROWN": "Peluomoz 36-Inch Sisal Cat Scratching Post, Brown",
    "WMWCSPGRAY": "Peluomoz 36-Inch Sisal Cat Scratching Post with Perch, Gray",
    "WMCATPOBEIGE": "Peluomoz 36-Inch Cat Scratching Post, Beige",
    "WMCATPOBROWN": "Peluomoz 36-Inch Cat Scratching Post, Brown",
    "WMHAMMOCK": "Peluomoz Wall-Mounted Cat Hammock",
    "WMHAMMOCK12": "Peluomoz 3-Piece Cat Hammock Wall Set",
    "WMHAMMOCK112": "Peluomoz 4-Piece Cat Hammock Wall Set",
    "WM21CPGREEN": "Peluomoz Floor-to-Ceiling Cat Tree with 5 Platforms, Green",
    "WMSICU1124STEP": "Peluomoz Cat Wall Set with Steps and Curved Sisal Perches",
    "WM21CPGRAYFELT": "Peluomoz Floor-to-Ceiling Cat Tree with Felt Shelves, Gray",
    "WMBEFOCU12": "Peluomoz Cat Wall Set with Steps and Curved Foam Perch",
    "WM21CPGRAY": "Peluomoz Floor-to-Ceiling Cat Tree with Plush Pads, Gray",
    "WMGRSQ2P": "Peluomoz 2-Piece Wall-Mounted Cat Stairs, Gray",
    "WMBESQ2P": "Peluomoz 2-Piece Wall-Mounted Cat Stairs, Beige",
}

TOP8_SKUS = [
    "WMBEFOCU12",
    "WMCATPOBROWN",
    "WMCATPOBEIGE",
    "WMWCSPGRAY",
    "WMOCHGREENF",
    "WMCATSH2P",
    "WM2P4SS1PSH",
    "WMHAMMOCK12",
]


def clean_text(value: Any) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    text = str(value)
    replacements = {
        "&amp;": "&",
        "\u00a0": " ",
        "＊": "'",
        "〞": '"',
        "“": '"',
        "”": '"',
        "’": "'",
        "‘": "'",
        "–": "-",
        "—": "-",
        "每": "-",
        "℅": " x ",
        "×": " x ",
        "脳": " x ",
        "§": '"',
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def slugify(text: str) -> str:
    text = clean_text(text).lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return re.sub(r"-{2,}", "-", text).strip("-")


def get_title(row: pd.Series) -> str:
    sku = row["sku"]
    if sku in TITLE_MAP:
        return TITLE_MAP[sku]
    base = clean_text(row.get("productName"))
    base = re.split(r"[,:(-]", base, maxsplit=1)[0].strip()
    if not base.lower().startswith("peluomoz"):
        base = f"Peluomoz {base}"
    return base


def sentence_split(text: str) -> list[str]:
    text = clean_text(text)
    parts = re.split(r"(?<=[.!?])\s+", text)
    return [p.strip() for p in parts if p.strip()]


def get_short_paragraph(row: pd.Series) -> str:
    title = get_title(row)
    short_description = str(row.get("shortDescription") or "")
    paragraphs = [p.strip() for p in re.split(r"(?:\r?\n){2,}", short_description) if p.strip()]
    if paragraphs:
        first = clean_text(paragraphs[0])
        if len(first) > 240:
            pieces = sentence_split(first)
            out = ""
            for piece in pieces:
                candidate = f"{out} {piece}".strip()
                if len(candidate) > 240:
                    break
                out = candidate
            return out or first[:237].rstrip() + "..."
        return first
    fallback = f"{title} is designed to bring comfort, stability, and everyday function to modern cat homes."
    return fallback


def get_features(row: pd.Series) -> list[str]:
    features: list[str] = []
    for col in row.index:
        if str(col).startswith("keyFeatures"):
            value = clean_text(row.get(col))
            if value and value not in features:
                features.append(value.rstrip("."))
    return features[:3]


def get_description(row: pd.Series) -> str:
    paragraph = html.escape(get_short_paragraph(row))
    features = get_features(row)
    if not features:
        spec = clean_text(row.get("specProductType"))
        material = clean_text(row.get("material"))
        features = [
            f"Designed for {spec.lower()}" if spec else "Designed for everyday cat comfort",
            f"Made with {material.lower()}" if material else "Built with practical materials",
            "Easy to place in modern homes",
        ]
    bullets = "".join(f"<li>{html.escape(item)}</li>" for item in features)
    return f"<p>{paragraph}</p><ul>{bullets}</ul>"


def get_preferred_images(row: pd.Series) -> list[str]:
    main = clean_text(row.get("mainImageUrl"))
    secondary = []
    for col in row.index:
        if str(col).startswith("productSecondaryImageURL"):
            value = clean_text(row.get(col))
            if value:
                secondary.append(value)
    images = []
    # Prefer gallery-style images ahead of the SEO-style lead image for a cleaner storefront look.
    for value in secondary + [main]:
        if value and value not in images:
            images.append(value)
    return images


def get_rows_by_sku(df: pd.DataFrame) -> dict[str, pd.Series]:
    rows: dict[str, pd.Series] = {}
    for _, row in df[df["SKU"] != ""].iterrows():
        rows[row["SKU"]] = row
    return rows


def make_blank_row(header: list[str]) -> dict[str, str]:
    return {col: "" for col in header}


def build_rows(current_df: pd.DataFrame, source_df: pd.DataFrame, header: list[str]) -> list[dict[str, str]]:
    current_by_sku = get_rows_by_sku(current_df)
    output_rows: list[dict[str, str]] = []

    for _, source_row in source_df.iterrows():
        sku = clean_text(source_row["sku"])
        current_row = current_by_sku[sku]
        title = get_title(source_row)
        desc = get_description(source_row)
        images = get_preferred_images(source_row)

        main_row = {col: str(current_row.get(col, "")) for col in header}
        main_row["Title"] = title
        main_row["Description"] = desc
        main_row["SEO title"] = title[:70]
        main_row["SEO description"] = clean_text(get_short_paragraph(source_row))[:320]
        main_row["Image alt text"] = title
        main_row["Product image URL"] = images[0] if images else main_row.get("Product image URL", "")
        main_row["Image position"] = "1" if images else main_row.get("Image position", "")
        output_rows.append(main_row)

        handle = main_row["URL handle"]
        for pos, url in enumerate(images[1:], start=2):
            extra = make_blank_row(header)
            extra["URL handle"] = handle
            extra["Product image URL"] = url
            extra["Image position"] = str(pos)
            extra["Image alt text"] = title
            output_rows.append(extra)

    return output_rows


def write_csv(path: Path, header: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    current_df = pd.read_csv(CURRENT_CSV, dtype=str).fillna("")
    with CURRENT_CSV.open("r", encoding="utf-8-sig", newline="") as f:
        header = next(csv.reader(f))

    source_df = pd.read_excel(SOURCE_PATH, sheet_name="Product Content And Site Exp", header=4, skiprows=[5])
    source_df = source_df[[c for c in source_df.columns if not str(c).startswith("Unnamed:")]]

    all_rows = build_rows(current_df, source_df, header)
    write_csv(OUTPUT_CSV, header, all_rows)

    top8_handles = {
        row["URL handle"]
        for row in all_rows
        if row.get("SKU", "") in TOP8_SKUS
    }
    top8_rows = [row for row in all_rows if row.get("SKU", "") in TOP8_SKUS or row.get("URL handle", "") in top8_handles]
    write_csv(TOP8_CSV, header, top8_rows)

    print(f"Wrote beautified catalog CSV: {OUTPUT_CSV}")
    print(f"Wrote homepage top-8 CSV: {TOP8_CSV}")
    print(f"Products: {len(source_df)}")
    print(f"Rows: {len(all_rows)}")


if __name__ == "__main__":
    main()
