import re
import unicodedata


ALLOWED_SKU_PATTERN = re.compile(r"[A-Z0-9\-\*]+")
SKU_CLEAN_PATTERN = re.compile(r"[^A-Z0-9\-\*]+")


def normalize_sku_token(value) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if not text or text.lower() in {"nan", "nat", "none"}:
        return ""

    # Normalize full-width letters, numbers, and punctuation into ASCII.
    text = unicodedata.normalize("NFKC", text)
    # Remove all visible/invisible whitespace so "AB C" and "A\u200bBC" collapse consistently.
    text = re.sub(r"[\s\u200b\u200c\u200d\ufeff]+", "", text)
    text = text.upper()
    # Keep only characters that are part of our supported SKU grammar.
    text = SKU_CLEAN_PATTERN.sub("", text)
    return text


def is_valid_sku_format(value) -> bool:
    return bool(ALLOWED_SKU_PATTERN.fullmatch(normalize_sku_token(value) or ""))
