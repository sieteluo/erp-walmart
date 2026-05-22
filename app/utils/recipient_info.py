from __future__ import annotations


def clean_recipient_part(value) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return " ".join(text.replace("\r", " ").replace("\n", " ").split())


def build_recipient_info(row: dict) -> str:
    """Build a display-only recipient string without changing stored split fields."""
    name = clean_recipient_part(row.get("customer_name") or row.get("recipient_name"))
    phone = clean_recipient_part(row.get("recipient_phone") or row.get("customer_phone") or row.get("phone"))
    address1 = clean_recipient_part(
        row.get("address1") or row.get("address_1") or row.get("shipping_address1") or row.get("ship_address1")
    )
    address2 = clean_recipient_part(
        row.get("address2") or row.get("address_2") or row.get("shipping_address2") or row.get("ship_address2")
    )
    city = clean_recipient_part(row.get("city") or row.get("shipping_city") or row.get("ship_city"))
    state = clean_recipient_part(
        row.get("state") or row.get("province") or row.get("shipping_state") or row.get("ship_state")
    )
    postal_code = clean_recipient_part(
        row.get("postal_code") or row.get("zip_code") or row.get("postcode") or row.get("shipping_postal_code")
    )
    country = clean_recipient_part(row.get("country") or row.get("shipping_country") or row.get("ship_country"))

    return " | ".join(
        part
        for part in (name, phone, address1, address2, city, state, postal_code, country)
        if part
    )
