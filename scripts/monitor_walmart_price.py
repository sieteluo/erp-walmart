from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib import error, request

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.walmart_order_api_service import WalmartOrderApiService


DEFAULT_CHANNEL_TYPE = "0f3e4dd4-0514-4346-b39d-af0e00ea066d"
DEFAULT_LOG_PATH = Path("data/price_monitor/wmcatpogray_price_monitor.jsonl")


def money(value: object) -> Decimal:
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError):
        raise ValueError(f"Invalid price value: {value!r}")


def build_headers(service: WalmartOrderApiService, config: dict) -> dict:
    headers = service._build_headers(config)
    headers["WM_SEC.ACCESS_TOKEN"] = service._get_access_token(config)
    headers["WM_CONSUMER.CHANNEL.TYPE"] = DEFAULT_CHANNEL_TYPE
    headers["Content-Type"] = "application/json"
    return headers


def get_item_price(service: WalmartOrderApiService, config: dict, sku: str) -> dict:
    base_url = str(config.get("base_url", "https://marketplace.walmartapis.com")).rstrip("/")
    headers = build_headers(service, config)
    req = request.Request(f"{base_url}/v3/items/{sku}", headers=headers, method="GET")
    with request.urlopen(req, timeout=120) as response:
        payload = json.loads(response.read().decode("utf-8"))

    rows = payload.get("ItemResponse") or []
    if not rows:
        raise ValueError(f"No item returned for SKU {sku}")
    item = rows[0]
    price = ((item.get("price") or {}).get("amount"))
    return {
        "sku": item.get("sku") or sku,
        "price": money(price),
        "currency": (item.get("price") or {}).get("currency") or "USD",
        "product_name": item.get("productName") or "",
        "published_status": item.get("publishedStatus") or "",
        "lifecycle_status": item.get("lifecycleStatus") or "",
    }


def update_item_price(service: WalmartOrderApiService, config: dict, sku: str, target_price: Decimal) -> dict:
    base_url = str(config.get("base_url", "https://marketplace.walmartapis.com")).rstrip("/")
    headers = build_headers(service, config)
    body = {
        "sku": sku,
        "pricing": [
            {
                "currentPriceType": "BASE",
                "currentPrice": {
                    "currency": "USD",
                    "amount": float(target_price),
                },
            }
        ],
    }
    req = request.Request(
        f"{base_url}/v3/price",
        data=json.dumps(body).encode("utf-8"),
        headers=headers,
        method="PUT",
    )
    try:
        with request.urlopen(req, timeout=120) as response:
            raw = response.read().decode("utf-8")
            return {
                "http_status": response.status,
                "response": json.loads(raw) if raw else {},
                "request_body": body,
            }
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise ValueError(f"Price update HTTP {exc.code}: {detail}") from exc


def upsert_promotional_price(
    service: WalmartOrderApiService,
    config: dict,
    sku: str,
    promo_price: Decimal,
    comparison_price: Decimal,
    promo_days: int,
) -> dict:
    base_url = str(config.get("base_url", "https://marketplace.walmartapis.com")).rstrip("/")
    headers = build_headers(service, config)
    now = datetime.now(timezone.utc)
    body = {
        "sku": sku,
        "pricing": [
            {
                "currentPriceType": "REDUCED",
                "currentPrice": {
                    "currency": "USD",
                    "amount": float(promo_price),
                },
                "comparisonPriceType": "BASE",
                "comparisonPrice": {
                    "currency": "USD",
                    "amount": float(comparison_price),
                },
                "effectiveDate": (now - timedelta(minutes=5)).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                "expirationDate": (now + timedelta(days=promo_days)).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                "processMode": "UPSERT",
            }
        ],
    }
    req = request.Request(
        f"{base_url}/v3/price?promo=true",
        data=json.dumps(body).encode("utf-8"),
        headers=headers,
        method="PUT",
    )
    try:
        with request.urlopen(req, timeout=120) as response:
            raw = response.read().decode("utf-8")
            return {
                "http_status": response.status,
                "response": json.loads(raw) if raw else {},
                "request_body": body,
            }
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise ValueError(f"Promotional price upsert HTTP {exc.code}: {detail}") from exc


def update_local_price(sku: str, target_price: Decimal, db_path: Path) -> None:
    if not db_path.exists():
        return
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE sku_master SET sale_price_usd = ?, updated_at = ? WHERE sku = ?",
            (float(target_price), datetime.now().strftime("%Y-%m-%d %H:%M:%S"), sku),
        )


def append_log(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor a Walmart item price and reset it when it drifts.")
    parser.add_argument("--store", default="WM_US_002")
    parser.add_argument("--sku", default="WMCATPOGRAY")
    parser.add_argument("--target", default="23.99")
    parser.add_argument("--base-price", default="")
    parser.add_argument("--promo", action="store_true")
    parser.add_argument("--promo-days", type=int, default=30)
    parser.add_argument("--refresh-promo", action="store_true")
    parser.add_argument("--log-path", default=str(DEFAULT_LOG_PATH))
    parser.add_argument("--db-path", default="data/walmart_erp.db")
    parser.add_argument("--sync-local-db", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    target_price = money(args.target)
    base_price = money(args.base_price) if args.base_price else None
    service = WalmartOrderApiService()
    config = service.get_store_config(args.store)

    event = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "store": args.store,
        "sku": args.sku,
        "target_price": str(target_price),
        "base_price": str(base_price) if base_price is not None else None,
        "promo": args.promo,
        "dry_run": args.dry_run,
    }

    try:
        item = get_item_price(service, config, args.sku)
        current_price = item["price"]
        event.update(
            {
                "current_price": str(current_price),
                "currency": item["currency"],
                "product_name": item["product_name"],
                "published_status": item["published_status"],
                "lifecycle_status": item["lifecycle_status"],
            }
        )

        should_update_promo = bool(args.promo and (args.refresh_promo or current_price != target_price))
        should_update_base = bool(args.promo and base_price is not None and (args.refresh_promo or current_price != target_price))

        if args.promo and base_price is None:
            raise ValueError("--base-price is required when --promo is used")

        if current_price == target_price and not should_update_promo and not should_update_base:
            event["action"] = "noop"
            event["status"] = "ok"
        elif args.dry_run:
            event["action"] = "would_update"
            event["would_update_base"] = should_update_base
            event["would_update_promo"] = should_update_promo
            event["status"] = "ok"
        elif args.promo:
            event["action"] = "maintained_promo_price"
            event["status"] = "ok"
            if should_update_base:
                event["base_update_result"] = update_item_price(service, config, args.sku, base_price)
            if should_update_promo:
                event["promo_update_result"] = upsert_promotional_price(
                    service,
                    config,
                    args.sku,
                    target_price,
                    base_price,
                    args.promo_days,
                )
            if args.sync_local_db:
                update_local_price(args.sku, base_price, Path(args.db_path))
                event["local_db_synced"] = True
        else:
            result = update_item_price(service, config, args.sku, target_price)
            event["action"] = "updated_price"
            event["status"] = "ok"
            event["update_result"] = result
            if args.sync_local_db:
                update_local_price(args.sku, target_price, Path(args.db_path))
                event["local_db_synced"] = True
    except Exception as exc:
        event["status"] = "error"
        event["error"] = str(exc)
        append_log(Path(args.log_path), event)
        print(json.dumps(event, ensure_ascii=False, indent=2, default=str))
        return 1

    append_log(Path(args.log_path), event)
    print(json.dumps(event, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
