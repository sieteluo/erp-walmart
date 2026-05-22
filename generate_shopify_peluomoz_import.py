from __future__ import annotations

import csv
import hashlib
import html
import math
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd


TEMPLATE_PATH = Path(r"C:\Users\Administrator\Desktop\Super Browser\Shopify\product_template.csv")
OUTPUT_PATH = Path(r"C:\Users\Administrator\Desktop\Super Browser\Shopify\shopify_002_products_import.csv")
AUDIT_PATH = Path(r"C:\Users\Administrator\Desktop\Super Browser\Shopify\shopify_002_price_audit.csv")

SOURCE_PATH = Path(r"D:\Lucas\important\上传表\Peluomoz WFS产品表格0415.xlsx")
ORDERS_PATH = Path(r"D:\Lucas\三月数据\peluomoz\orders-WFS订单.xlsx")
INVENTORY_HEALTH_PATH = Path(r"D:\Lucas\三月数据\peluomoz\inventoryHealth-wfs库存.csv")
INVENTORY_DAILY_PATH = Path(r"D:\Lucas\download\inventory-peluomoz.xlsx")
ITEM_SALES_PATH = Path(
    r"C:\Users\Administrator\Desktop\Super Browser\Peluomoz-walmart\压缩"
    r"\ItemSalesReport_10002595484_2026-04-01T031014.494000"
    r"\ItemSalesReport_10002595484_2026-04-01T031014.494000.csv"
)

TRUE = "TRUE"
FALSE = "FALSE"

TEXT_REPLACEMENTS = {
    "\u00a0": " ",
    "&amp;": "&",
    "＊": "'",
    "〞": '"',
    "“": '"',
    "”": '"',
    "’": "'",
    "‘": "'",
    "–": "-",
    "—": "-",
    "每": "-",
    "℅": ' x ',
    "×": ' x ',
    "脳": ' x ',
    "§": '"',
    "•": "-",
}

CATEGORY_MAP = {
    "Cat Hammocks": "Animals & Pet Supplies > Pet Supplies > Cat Supplies > Cat Furniture",
    "Cat Houses": "Animals & Pet Supplies > Pet Supplies > Cat Supplies > Cat Furniture",
    "Cat Perches": "Animals & Pet Supplies > Pet Supplies > Cat Supplies > Cat Furniture",
    "Cat Scratching Posts": "Animals & Pet Supplies > Pet Supplies > Cat Supplies > Cat Furniture",
    "Cat Trees": "Animals & Pet Supplies > Pet Supplies > Cat Supplies > Cat Furniture",
    "Pet Stairs & Steps": "Animals & Pet Supplies > Pet Supplies > Pet Steps & Ramps",
}

LIVE_PRICE_OVERRIDES: dict[str, tuple[Decimal, str]] = {
    "886697415201-MWHDKLS41*41*35": (Decimal("22.99"), "walmart_current_page_2026-04-28"),
    "886697415201-MWGZKLS41*41*35": (Decimal("22.99"), "walmart_current_page_2026-04-28"),
    "WM21CPGRAY": (Decimal("59.99"), "walmart_current_page_2026-04-28"),
    "WM21CPGRAYFELT": (Decimal("59.99"), "walmart_current_page_2026-04-28"),
    "WM21CPGREEN": (Decimal("59.99"), "walmart_current_page_2026-04-28"),
    "WMBEFOCU": (Decimal("26.99"), "walmart_current_page_2026-04-28"),
    "WMBEFOCU12": (Decimal("39.99"), "walmart_current_page_2026-04-28"),
    "WMBEFOCU1124STEP": (Decimal("51.99"), "walmart_current_page_2026-04-28"),
    "WMBESQ2P": (Decimal("21.99"), "walmart_current_page_2026-04-28"),
    "WMGRFOCU": (Decimal("26.59"), "walmart_current_page_2026-04-28"),
    "WMGRFOCU12": (Decimal("39.69"), "walmart_current_page_2026-04-28"),
    "WMGRSICU": (Decimal("29.99"), "walmart_current_page_2026-04-28"),
    "WMGRSICU12": (Decimal("52.99"), "walmart_current_page_2026-04-28"),
    "WMGRSQ2P": (Decimal("26.39"), "walmart_current_page_2026-04-28"),
    "WMOCHBLUEF": (Decimal("30.99"), "walmart_current_page_2026-04-28"),
    "WMOCHGREENF": (Decimal("30.99"), "walmart_current_page_2026-04-28"),
    "WMSICU": (Decimal("24.39"), "walmart_current_page_2026-04-28"),
    "WMSICU1124STEP": (Decimal("49.99"), "walmart_current_page_2026-04-28"),
}


def clean_text(value: Any) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    text = html.unescape(str(value)).strip()
    for old, new in TEXT_REPLACEMENTS.items():
        text = text.replace(old, new)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def clean_plain_text(value: Any) -> str:
    text = clean_text(value)
    return text.replace("<", "").replace(">", "")


def to_decimal(value: Any) -> Decimal | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    text = str(value).strip().replace("$", "").replace(",", "")
    if not text:
        return None
    try:
        return Decimal(text)
    except Exception:
        return None


def to_int_string(value: Any) -> str:
    dec = to_decimal(value)
    if dec is None:
        return ""
    return str(int(dec))


def slugify(text: str) -> str:
    text = clean_plain_text(text).lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    return text


def markup_rate_for_sku(sku: str) -> Decimal:
    bucket = int(hashlib.sha256(sku.encode("utf-8")).hexdigest()[:8], 16)
    ratio = Decimal(bucket) / Decimal(0xFFFFFFFF)
    return Decimal("0.40") + (ratio * Decimal("0.10"))


def final_price_from_base(base_price: Decimal, sku: str) -> tuple[Decimal, Decimal]:
    rate = markup_rate_for_sku(sku)
    raw_price = base_price * (Decimal("1") + rate)
    floor_int = int(raw_price)
    shopify_price = Decimal(floor_int) + Decimal("0.99")
    if shopify_price < raw_price:
        shopify_price = Decimal(floor_int + 1) + Decimal("0.99")
    return rate, shopify_price


def load_wfs_products() -> pd.DataFrame:
    products = pd.read_excel(SOURCE_PATH, sheet_name="Product Content And Site Exp", header=4, skiprows=[5])
    products = products[[c for c in products.columns if not str(c).startswith("Unnamed:")]]
    trade = pd.read_excel(SOURCE_PATH, sheet_name="Trade Item Configurations", header=4, skiprows=[5])
    trade = trade[[c for c in trade.columns if not str(c).startswith("Unnamed:")]]
    trade = trade[["sku", "eachWeight"]].copy()
    trade.rename(columns={"eachWeight": "weight_lb"}, inplace=True)
    merged = products.merge(trade, on="sku", how="left")
    return merged


def load_orders_price_map() -> dict[str, Decimal]:
    df = pd.read_excel(ORDERS_PATH, sheet_name="Po Details")
    df["Order Date"] = pd.to_datetime(df["Order Date"], errors="coerce")
    df["Original Price"] = pd.to_numeric(df["Original Price"], errors="coerce")
    df = df[df["SKU"].notna() & df["Original Price"].notna() & (df["Original Price"] > 0)].copy()
    df.sort_values(["SKU", "Order Date"], inplace=True)
    latest = df.groupby("SKU", as_index=False).tail(1)
    return {str(row["SKU"]): Decimal(str(row["Original Price"])) for _, row in latest.iterrows()}


def load_item_sales_price_map() -> dict[str, Decimal]:
    df = pd.read_csv(ITEM_SALES_PATH)
    df["AUR"] = pd.to_numeric(df["AUR"], errors="coerce")
    df = df[df["SKU"].notna() & df["AUR"].notna() & (df["AUR"] > 0)].copy()
    return {str(row["SKU"]): Decimal(str(row["AUR"])) for _, row in df.iterrows()}


def load_inventory_health() -> tuple[dict[str, int], dict[str, Decimal]]:
    df = pd.read_csv(INVENTORY_HEALTH_PATH)
    df["Available Units"] = pd.to_numeric(df["Available Units"], errors="coerce").fillna(0).astype(int)
    df["Last 30 days units sales"] = pd.to_numeric(df["Last 30 days units sales"], errors="coerce")
    df["Last 30 days sales"] = pd.to_numeric(df["Last 30 days sales"], errors="coerce")
    quantity_map = {str(row["Vendor (Seller) SKU"]): int(row["Available Units"]) for _, row in df.iterrows() if pd.notna(row["Vendor (Seller) SKU"])}
    price_map: dict[str, Decimal] = {}
    valid = df[
        df["Vendor (Seller) SKU"].notna()
        & df["Last 30 days units sales"].notna()
        & df["Last 30 days sales"].notna()
        & (df["Last 30 days units sales"] > 0)
    ].copy()
    valid["price"] = valid["Last 30 days sales"] / valid["Last 30 days units sales"]
    for _, row in valid.iterrows():
        price_map[str(row["Vendor (Seller) SKU"])] = Decimal(str(round(row["price"], 6)))
    return quantity_map, price_map


def load_inventory_daily_price_map() -> dict[str, Decimal]:
    df = pd.read_excel(INVENTORY_DAILY_PATH)
    df["Daily sales"] = pd.to_numeric(df["Daily sales"].astype(str).str.replace("$", "", regex=False).str.replace(",", "", regex=False), errors="coerce")
    df["Daily units sold"] = pd.to_numeric(df["Daily units sold"], errors="coerce")
    df = df[df["SKU"].notna() & df["Daily sales"].notna() & df["Daily units sold"].notna() & (df["Daily units sold"] > 0)].copy()
    df["price"] = df["Daily sales"] / df["Daily units sold"]
    df = df[df["price"].replace([math.inf, -math.inf], pd.NA).notna()]
    return {str(row["SKU"]): Decimal(str(round(row["price"], 6))) for _, row in df.iterrows()}


def get_price_for_sku(
    sku: str,
    live_prices: dict[str, tuple[Decimal, str]],
    order_prices: dict[str, Decimal],
    inventory_30_prices: dict[str, Decimal],
    item_sales_prices: dict[str, Decimal],
    inventory_daily_prices: dict[str, Decimal],
) -> tuple[Decimal, str]:
    if sku in live_prices:
        price, note = live_prices[sku]
        return price, note
    if sku in order_prices:
        return order_prices[sku], "orders_original_price_latest"
    if sku in inventory_30_prices:
        return inventory_30_prices[sku], "inventory_health_last30_avg"
    if sku in item_sales_prices:
        return item_sales_prices[sku], "item_sales_aur"
    if sku in inventory_daily_prices:
        return inventory_daily_prices[sku], "inventory_daily_avg"
    raise KeyError(f"No base price found for SKU: {sku}")


def build_handle(title: str, sku: str) -> str:
    title_slug = slugify(title)[:55].strip("-")
    sku_slug = slugify(sku)
    if title_slug:
        return f"{title_slug}-{sku_slug}".strip("-")
    return sku_slug


def get_image_urls(row: pd.Series) -> list[str]:
    urls: list[str] = []
    for column in row.index:
        if column == "mainImageUrl" or str(column).startswith("productSecondaryImageURL"):
            value = clean_text(row.get(column))
            if value and value not in urls:
                urls.append(value)
    return urls


def get_key_features(row: pd.Series) -> list[str]:
    features: list[str] = []
    for column in row.index:
        if str(column).startswith("keyFeatures"):
            value = clean_plain_text(row.get(column))
            if value and value not in features:
                features.append(value)
    return features


def build_description(row: pd.Series) -> str:
    paragraphs = []
    short_description = clean_plain_text(row.get("shortDescription"))
    if short_description:
        split_paragraphs = [part.strip() for part in re.split(r"(?:\r?\n){2,}", short_description) if part.strip()]
        if split_paragraphs:
            paragraphs.extend(split_paragraphs)
        else:
            paragraphs.append(short_description)
    description_parts = [f"<p>{html.escape(paragraph)}</p>" for paragraph in paragraphs]
    features = get_key_features(row)
    if features:
        bullets = "".join(f"<li>{html.escape(feature)}</li>" for feature in features)
        description_parts.append(f"<ul>{bullets}</ul>")
    return "".join(description_parts)


def build_tags(row: pd.Series) -> str:
    tags = []
    for value in [
        row.get("brand"),
        row.get("specProductType"),
        row.get("color"),
        row.get("material"),
        row.get("theme"),
        "WFS",
    ]:
        cleaned = clean_plain_text(value)
        if cleaned and cleaned not in tags:
            tags.append(cleaned)
    return ", ".join(tags)


def grams_from_lb(weight_lb: Any) -> str:
    weight = to_decimal(weight_lb)
    if weight is None:
        return ""
    grams = int((weight * Decimal("453.59237")).quantize(Decimal("1")))
    return str(grams)


def seo_text(value: str, max_len: int) -> str:
    text = clean_plain_text(value)
    if len(text) <= max_len:
        return text
    return text[: max_len - 3].rstrip() + "..."


def make_main_row(header: list[str], row: pd.Series, quantity_map: dict[str, int], price_info: tuple[Decimal, str]) -> dict[str, str]:
    sku = clean_text(row["sku"])
    title = clean_plain_text(row["productName"])
    base_price, source_note = price_info
    markup_rate, shopify_price = final_price_from_base(base_price, sku)
    category = CATEGORY_MAP.get(clean_plain_text(row.get("specProductType")), "Animals & Pet Supplies > Pet Supplies")
    barcode = to_int_string(row.get("productId"))
    images = get_image_urls(row)
    color_value = clean_plain_text(row.get("color")) or clean_plain_text(row.get("colorCategory"))
    mpn = clean_plain_text(row.get("manufacturerPartNumber")) or sku
    short_description = clean_plain_text(row.get("shortDescription"))
    inventory_qty = str(quantity_map.get(sku, 0))

    shopify_row = {column: "" for column in header}
    shopify_row.update(
        {
            "Title": title,
            "URL handle": build_handle(title, sku),
            "Description": build_description(row),
            "Vendor": clean_plain_text(row.get("brand")),
            "Product category": category,
            "Type": clean_plain_text(row.get("specProductType")),
            "Tags": build_tags(row),
            "Published on online store": TRUE,
            "Status": "Active",
            "SKU": sku,
            "Barcode": barcode,
            "Option1 name": "Title",
            "Option1 value": "Default Title",
            "Price": f"{shopify_price:.2f}",
            "Charge tax": TRUE,
            "Inventory tracker": "shopify",
            "Inventory quantity": inventory_qty,
            "Continue selling when out of stock": "DENY",
            "Weight value (grams)": grams_from_lb(row.get("weight_lb")),
            "Weight unit for display": "g",
            "Requires shipping": TRUE,
            "Fulfillment service": "manual",
            "Product image URL": images[0] if images else "",
            "Image position": "1" if images else "",
            "Image alt text": title,
            "Gift card": FALSE,
            "SEO title": seo_text(title, 70),
            "SEO description": seo_text(short_description, 320),
            "Color (product.metafields.shopify.color-pattern)": color_value,
            "Google Shopping / Google product category": category,
            "Google Shopping / Manufacturer part number (MPN)": mpn,
            "Google Shopping / Ad group name": clean_plain_text(row.get("specProductType")),
            "Google Shopping / Ads labels": "PELUOMOZ",
            "Google Shopping / Condition": clean_plain_text(row.get("condition")) or "New",
            "Google Shopping / Custom product": FALSE,
            "Google Shopping / Custom label 0": clean_plain_text(row.get("specProductType")),
            "Google Shopping / Custom label 1": "WFS",
            "Google Shopping / Custom label 2": source_note,
        }
    )
    shopify_row["_audit_base_price"] = f"{base_price:.2f}"
    shopify_row["_audit_markup_rate"] = f"{(markup_rate * 100):.4f}"
    shopify_row["_audit_source"] = source_note
    return shopify_row


def make_image_rows(header: list[str], handle: str, title: str, image_urls: list[str]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for position, image_url in enumerate(image_urls[1:], start=2):
        image_row = {column: "" for column in header}
        image_row.update(
            {
                "URL handle": handle,
                "Product image URL": image_url,
                "Image position": str(position),
                "Image alt text": title,
            }
        )
        rows.append(image_row)
    return rows


def write_csv(path: Path, header: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    with TEMPLATE_PATH.open("r", encoding="utf-8-sig", newline="") as file:
        header = next(csv.reader(file))

    products = load_wfs_products()
    order_prices = load_orders_price_map()
    item_sales_prices = load_item_sales_price_map()
    quantity_map, inventory_30_prices = load_inventory_health()
    inventory_daily_prices = load_inventory_daily_price_map()

    main_rows: list[dict[str, str]] = []
    audit_rows: list[dict[str, str]] = []

    for _, product in products.iterrows():
        sku = clean_text(product["sku"])
        title = clean_plain_text(product["productName"])
        base_price, source_note = get_price_for_sku(
            sku,
            LIVE_PRICE_OVERRIDES,
            order_prices,
            inventory_30_prices,
            item_sales_prices,
            inventory_daily_prices,
        )
        main_row = make_main_row(header, product, quantity_map, (base_price, source_note))
        main_rows.append({column: main_row.get(column, "") for column in header})
        image_rows = make_image_rows(header, main_row["URL handle"], title, get_image_urls(product))
        main_rows.extend(image_rows)

        audit_rows.append(
            {
                "SKU": sku,
                "Title": title,
                "Base Price": main_row["_audit_base_price"],
                "Price Source": main_row["_audit_source"],
                "Markup %": main_row["_audit_markup_rate"],
                "Shopify Price": main_row["Price"],
                "Inventory Qty": main_row["Inventory quantity"],
                "Handle": main_row["URL handle"],
            }
        )

    write_csv(OUTPUT_PATH, header, main_rows)
    audit_header = ["SKU", "Title", "Base Price", "Price Source", "Markup %", "Shopify Price", "Inventory Qty", "Handle"]
    write_csv(AUDIT_PATH, audit_header, audit_rows)

    print(f"Generated Shopify CSV: {OUTPUT_PATH}")
    print(f"Generated price audit CSV: {AUDIT_PATH}")
    print(f"Products exported: {products['sku'].notna().sum()}")
    print(f"Rows written: {len(main_rows)}")


if __name__ == "__main__":
    main()
