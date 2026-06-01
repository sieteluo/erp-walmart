from __future__ import annotations

import base64
from http.client import IncompleteRead
import json
import socket
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib import error, parse, request
from uuid import uuid4

from app.utils.secret_store import SecretStore
from app.utils.sku_helper import normalize_sku_token
from app.utils.time_utils import utc_to_est
from config.settings import WALMART_ORDER_SYNC_CONFIG_PATH


class WalmartOrderApiService:
    MAX_REQUEST_RETRIES = 4
    RETRY_BACKOFF_SECONDS = 3
    LISTING_RATE_LIMIT_MESSAGE = (
        "The Walmart Listing Quality API rate limit is still active for this store. "
        "Partial data fetched before the limit was saved when available. "
        "Please wait 10-30 minutes before syncing this store again."
    )

    def __init__(self) -> None:
        self.secret_store = SecretStore()

    def load_all_configs(self) -> dict:
        path = Path(WALMART_ORDER_SYNC_CONFIG_PATH)
        if not path.exists():
            return {}
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        configs = data if isinstance(data, dict) else {}
        changed = False
        for store_code, raw_config in list(configs.items()):
            if not isinstance(raw_config, dict):
                continue
            legacy_client_secret = str(raw_config.get("client_secret", "")).strip()
            if legacy_client_secret:
                self.secret_store.set_secret(f"walmart_sync:{store_code}", "client_secret", legacy_client_secret)
                raw_config.pop("client_secret", None)
                raw_config["has_client_secret"] = True
                changed = True
        if changed:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(configs, f, ensure_ascii=False, indent=2)
        return configs

    def get_store_config(self, store_code: str) -> dict:
        config = dict(self.load_all_configs().get(store_code, {}) or {})
        config["client_secret"] = self.secret_store.get_secret(f"walmart_sync:{store_code}", "client_secret")
        return config

    def save_store_config(self, store_code: str, config: dict) -> None:
        all_configs = self.load_all_configs()
        client_secret = str(config.get("client_secret", "")).strip()
        self.secret_store.set_secret(f"walmart_sync:{store_code}", "client_secret", client_secret)
        all_configs[store_code] = {
            "base_url": str(config.get("base_url", "https://marketplace.walmartapis.com")).strip(),
            "client_id": str(config.get("client_id", "")).strip(),
            "service_name": str(config.get("service_name", "Walmart Marketplace")).strip() or "Walmart Marketplace",
            "has_client_secret": bool(client_secret),
        }
        with open(WALMART_ORDER_SYNC_CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(all_configs, f, ensure_ascii=False, indent=2)

    @staticmethod
    def _to_list(value):
        if value is None:
            return []
        if isinstance(value, list):
            return value
        return [value]

    @staticmethod
    def _first_non_empty(*values) -> str:
        for value in values:
            text = str(value or "").strip()
            if text:
                return text
        return ""

    @staticmethod
    def _epoch_to_text(value) -> str:
        if value in ("", None):
            return ""
        try:
            number = int(float(str(value).strip()))
            if number > 10_000_000_000:
                number = number / 1000
            eastern = utc_to_est(datetime.fromtimestamp(number, tz=timezone.utc))
            return eastern.strftime("%Y-%m-%d %H:%M:%S") if eastern else ""
        except Exception:
            return str(value).strip()

    def _build_headers(self, config: dict) -> dict:
        client_id = str(config.get("client_id", "")).strip()
        client_secret = str(config.get("client_secret", "")).strip()
        service_name = str(config.get("service_name", "Walmart Marketplace")).strip() or "Walmart Marketplace"
        if not client_id or not client_secret:
            raise ValueError("Fill in Client ID and Client Secret for the current store first.")

        token = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("utf-8")
        return {
            "Authorization": f"Basic {token}",
            "WM_SVC.NAME": service_name,
            "WM_QOS.CORRELATION_ID": str(uuid4()),
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    @classmethod
    def _retry_delay(cls, attempt: int) -> int:
        return cls.RETRY_BACKOFF_SECONDS * (attempt + 1)

    @staticmethod
    def _is_retryable_http_status(code: int) -> bool:
        return code == 429 or code >= 500

    @staticmethod
    def _network_error_message(exc: Exception) -> str:
        text = str(exc)
        reason = getattr(exc, "reason", None)
        if reason:
            text = f"{text}; reason={reason}"
        if "10054" in text:
            return "网络连接被 Walmart 远端关闭（WinError 10054），通常是平台网关临时断开或网络抖动。"
        if "timed out" in text.lower() or isinstance(exc, socket.timeout):
            return "请求 Walmart API 超时。"
        return text

    def _urlopen_json_with_retry(self, req_factory, context: str) -> dict:
        last_error: Exception | None = None
        for attempt in range(self.MAX_REQUEST_RETRIES):
            try:
                req = req_factory()
                with request.urlopen(req, timeout=120) as response:
                    raw = response.read().decode("utf-8")
                    return json.loads(raw) if raw else {}
            except error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="ignore")
                if not self._is_retryable_http_status(exc.code) or attempt >= self.MAX_REQUEST_RETRIES - 1:
                    raise ValueError(f"{context} HTTP {exc.code}: {detail}") from exc
                last_error = exc
                time.sleep(self._retry_delay(attempt))
            except (error.URLError, TimeoutError, ConnectionResetError, socket.timeout, OSError, IncompleteRead) as exc:
                last_error = exc
                if attempt >= self.MAX_REQUEST_RETRIES - 1:
                    message = self._network_error_message(exc)
                    raise ValueError(f"{context} network error after {self.MAX_REQUEST_RETRIES} attempts: {message}") from exc
                time.sleep(self._retry_delay(attempt))

        if last_error is not None:
            raise ValueError(f"{context} failed: {self._network_error_message(last_error)}") from last_error
        raise ValueError(f"{context} failed: unknown network error")

    def _get_access_token(self, config: dict) -> str:
        base_url = str(config.get("base_url", "https://marketplace.walmartapis.com")).strip().rstrip("/")
        client_id = str(config.get("client_id", "")).strip()
        client_secret = str(config.get("client_secret", "")).strip()
        service_name = str(config.get("service_name", "Walmart Marketplace")).strip() or "Walmart Marketplace"
        if not client_id or not client_secret:
            raise ValueError("Fill in Client ID and Client Secret for the current store first.")

        auth = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("utf-8")
        token_url = f"{base_url}/v3/token"
        body = parse.urlencode(
            {
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
            }
        ).encode("utf-8")
        def req_factory():
            return request.Request(
                url=token_url,
                data=body,
                headers={
                    "Authorization": f"Basic {auth}",
                    "WM_SVC.NAME": service_name,
                    "WM_QOS.CORRELATION_ID": str(uuid4()),
                    "Accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                method="POST",
            )

        payload = self._urlopen_json_with_retry(req_factory, "Token API")
        access_token = str(payload.get("access_token", "")).strip()
        if not access_token:
            raise ValueError(f"Failed to get access_token: {payload}")
        return access_token

    def _request_json(self, url: str, headers: dict) -> dict:
        def req_factory():
            request_headers = dict(headers or {})
            request_headers["WM_QOS.CORRELATION_ID"] = str(uuid4())
            return request.Request(url=url, headers=request_headers, method="GET")

        return self._urlopen_json_with_retry(req_factory, "Walmart API")

    def _request_json_with_body(self, url: str, headers: dict, payload: dict | None = None, method: str = "POST") -> dict:
        body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")

        def req_factory():
            request_headers = dict(headers or {})
            request_headers["WM_QOS.CORRELATION_ID"] = str(uuid4())
            return request.Request(url=url, data=body, headers=request_headers, method=method.upper())

        return self._urlopen_json_with_retry(req_factory, "Walmart API")

    @staticmethod
    def _is_rate_limit_error(message: str) -> bool:
        value = str(message or "").lower()
        return "429" in value or "request_threshold_violated" in value or "api calls threshold" in value

    @staticmethod
    def _parse_order_datetime(text: str) -> datetime | None:
        raw = str(text or "").strip()
        if not raw:
            return None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.strptime(raw, fmt)
            except Exception:
                continue
        return None

    def fetch_order_detail_by_purchase_order_id(
        self,
        config: dict,
        purchase_order_id: str,
        access_token: str = "",
    ) -> dict:
        base_url = str(config.get("base_url", "https://marketplace.walmartapis.com")).strip().rstrip("/")
        if not base_url:
            raise ValueError("API URL cannot be empty.")
        purchase_order_id = str(purchase_order_id or "").strip()
        if not purchase_order_id:
            raise ValueError("purchase_order_id cannot be empty.")

        headers = self._build_headers(config)
        headers["WM_SEC.ACCESS_TOKEN"] = access_token or self._get_access_token(config)
        detail_url = f"{base_url}/v3/orders/{parse.quote(purchase_order_id)}"
        detail = self._request_json(detail_url, headers)
        order_data = detail.get("order", detail)
        if not isinstance(order_data, dict):
            raise ValueError(f"Unexpected order detail response format: {detail}")
        return order_data

    def fetch_order_details_by_purchase_order_ids(self, config: dict, purchase_order_ids: list[str]) -> list[dict]:
        details = []
        seen_ids = set()
        access_token = self._get_access_token(config)
        for purchase_order_id in purchase_order_ids:
            normalized = str(purchase_order_id or "").strip()
            if not normalized or normalized in seen_ids:
                continue
            seen_ids.add(normalized)
            details.append(self.fetch_order_detail_by_purchase_order_id(config, normalized, access_token=access_token))
        return details

    def fetch_wfs_inventory(self, config: dict, progress_callback=None) -> list[dict]:
        base_url = str(config.get("base_url", "https://marketplace.walmartapis.com")).strip().rstrip("/")
        if not base_url:
            raise ValueError("API URL cannot be empty.")

        headers = self._build_headers(config)
        headers["WM_SEC.ACCESS_TOKEN"] = self._get_access_token(config)

        offset = 0
        limit = 50
        total_count = None
        rows: list[dict] = []

        while True:
            query = parse.urlencode({"offset": offset, "limit": limit})
            url = f"{base_url}/v3/fulfillment/inventory?{query}"
            data = self._request_json(url, headers)
            payload = data.get("payload", {}) or {}
            headers_info = data.get("headers", {}) or {}
            inventory_rows = payload.get("inventory", []) or []
            total_count = int(headers_info.get("totalCount", total_count or 0) or 0)
            rows.extend(inventory_rows)

            if progress_callback is not None:
                progress_callback(
                    {
                        "stage": "fetch_wfs_inventory",
                        "message": f"Fetching WFS inventory page: {offset} - {offset + len(inventory_rows)}",
                        "current": min(len(rows), total_count) if total_count else len(rows),
                        "total": total_count if total_count else None,
                    }
                )

            if not inventory_rows:
                break
            if total_count and len(rows) >= total_count:
                break
            if len(inventory_rows) < limit:
                break
            offset += limit

        return rows

    def fetch_listing_quality_items(self, config: dict, limit: int = 20, progress_callback=None) -> list[dict]:
        base_url = str(config.get("base_url", "https://marketplace.walmartapis.com")).strip().rstrip("/")
        if not base_url:
            raise ValueError("API URL cannot be empty.")

        headers = self._build_headers(config)
        headers["WM_SEC.ACCESS_TOKEN"] = self._get_access_token(config)

        next_cursor = ""
        total_items = None
        rows: list[dict] = []

        while True:
            query = {"limit": limit}
            if next_cursor:
                query["nextCursor"] = next_cursor
            url = f"{base_url}/v3/insights/items/listingQuality/items?{parse.urlencode(query)}"
            for attempt in range(3):
                try:
                    data = self._request_json_with_body(url, headers, payload={})
                    break
                except ValueError as exc:
                    message = str(exc)
                    if not self._is_rate_limit_error(message):
                        raise
                    if rows:
                        if progress_callback is not None:
                            progress_callback(
                                {
                                    "stage": "fetch_listing_quality",
                                    "message": (
                                        f"Listing Quality API rate limit reached after fetching {len(rows)} rows. "
                                        "Saving partial data and stopping this sync."
                                    ),
                                }
                            )
                        return rows
                    if attempt == 2:
                        if self._is_rate_limit_error(message):
                            raise ValueError(self.LISTING_RATE_LIMIT_MESSAGE) from exc
                        raise
                    wait_seconds = 60 * (attempt + 1)
                    if progress_callback is not None:
                        progress_callback(
                            {
                                "stage": "fetch_listing_quality",
                                "message": f"Listing Quality API rate limited. Retrying in {wait_seconds} seconds...",
                            }
                        )
                    time.sleep(wait_seconds)
            payload = data.get("payload", []) or []
            if not isinstance(payload, list):
                payload = []
            rows.extend(payload)
            total_items = int(data.get("totalItems", total_items or 0) or 0)

            if progress_callback is not None:
                progress_callback(
                    {
                        "stage": "fetch_listing_quality",
                        "message": f"Fetching listing quality rows: {len(rows)} / {total_items or '?'}",
                        "current": len(rows),
                        "total": total_items if total_items else None,
                    }
                )

            next_cursor = str(data.get("nextCursor", "") or "").strip()
            if not next_cursor or not payload:
                break
            time.sleep(3.0)

        return rows

    def fetch_listing_quality_items_by_query(
        self,
        config: dict,
        field: str,
        values: list[str],
        limit: int = 200,
        progress_callback=None,
    ) -> list[dict]:
        base_url = str(config.get("base_url", "https://marketplace.walmartapis.com")).strip().rstrip("/")
        if not base_url:
            raise ValueError("API URL cannot be empty.")

        field = str(field or "").strip()
        if field not in {"sku", "itemId"}:
            raise ValueError("Listing Quality query field must be sku or itemId.")

        normalized_values = []
        for value in values or []:
            text = str(value or "").strip()
            if text and text not in normalized_values:
                normalized_values.append(text)
        if not normalized_values:
            return []

        headers = self._build_headers(config)
        headers["WM_SEC.ACCESS_TOKEN"] = self._get_access_token(config)
        rows: list[dict] = []
        batch_size = min(max(int(limit or 200), 1), 200)

        for start in range(0, len(normalized_values), batch_size):
            batch = normalized_values[start:start + batch_size]
            query = {"limit": batch_size}
            url = f"{base_url}/v3/insights/items/listingQuality/items?{parse.urlencode(query)}"
            try:
                data = self._request_json_with_body(
                    url,
                    headers,
                    payload={"query": {"field": field, "value": ",".join(batch)}},
                )
            except ValueError as exc:
                if self._is_rate_limit_error(str(exc)):
                    if progress_callback is not None:
                        progress_callback(
                            {
                                "stage": "fetch_listing_quality_query",
                                "message": (
                                    f"Listing Quality API rate limit reached during {field} backfill. "
                                    f"Fetched {len(rows)} targeted rows before stopping."
                                ),
                            }
                        )
                    return rows
                raise

            payload = data.get("payload", []) or []
            if not isinstance(payload, list):
                payload = []
            rows.extend(payload)

            if progress_callback is not None:
                progress_callback(
                    {
                        "stage": "fetch_listing_quality_query",
                        "message": f"Fetching listing quality by {field}: {min(start + len(batch), len(normalized_values))} / {len(normalized_values)}",
                        "current": min(start + len(batch), len(normalized_values)),
                        "total": len(normalized_values),
                    }
                )
            time.sleep(3.0)

        return rows

    def fetch_wfs_inventory_log(
        self,
        config: dict,
        seller_sku: str = "",
        shipment_id: str = "",
        start_date: str = "",
        end_date: str = "",
        transaction_type: str = "",
        transaction_location: str = "",
        progress_callback=None,
    ) -> dict:
        base_url = str(config.get("base_url", "https://marketplace.walmartapis.com")).strip().rstrip("/")
        if not base_url:
            raise ValueError("API URL cannot be empty.")

        seller_sku = normalize_sku_token(seller_sku)
        shipment_id = str(shipment_id or "").strip()
        if not seller_sku and not shipment_id:
            raise ValueError("seller_sku or shipment_id is required.")

        headers = self._build_headers(config)
        headers["WM_SEC.ACCESS_TOKEN"] = self._get_access_token(config)

        offset = 0
        limit = 50
        total_count = None
        rows: list[dict] = []
        payload_meta: dict = {}

        while True:
            query_params = {
                "offset": offset,
                "limit": limit,
            }
            if seller_sku:
                query_params["sellerSku"] = seller_sku
            if shipment_id:
                query_params["shipmentId"] = shipment_id
            if start_date:
                query_params["startDate"] = start_date
            if end_date:
                query_params["endDate"] = end_date
            if transaction_type:
                query_params["transactionType"] = transaction_type
            if transaction_location:
                query_params["transactionLocation"] = transaction_location

            query = parse.urlencode(query_params)
            url = f"{base_url}/v3/fulfillment/inventory-log?{query}"
            data = self._request_json(url, headers)
            headers_info = data.get("headers", {}) or {}
            payload = data.get("payload", {}) or {}
            inventory_rows = payload.get("inventoryLog", []) or []
            total_count = int(headers_info.get("totalCount", total_count or 0) or 0)
            payload_meta = {
                "gtin": self._safe_str(payload.get("gtin")),
                "vendor_sku": normalize_sku_token(payload.get("vendorSku") or seller_sku),
                "product_name": self._safe_str(payload.get("productName")),
            }
            rows.extend(inventory_rows)

            if progress_callback is not None:
                progress_callback(
                    {
                        "stage": "fetch_wfs_inventory_log",
                        "message": f"Fetching inventory log for {payload_meta['vendor_sku'] or seller_sku or shipment_id}: {offset} - {offset + len(inventory_rows)}",
                        "current": min(len(rows), total_count) if total_count else len(rows),
                        "total": total_count if total_count else None,
                    }
                )

            if not inventory_rows:
                break
            if total_count and len(rows) >= total_count:
                break
            if len(inventory_rows) < limit:
                break
            offset += limit

        return {
            **payload_meta,
            "logs": rows,
        }

    def fetch_recon_report_dates(self, config: dict, report_version: str = "v1") -> list[str]:
        base_url = str(config.get("base_url", "https://marketplace.walmartapis.com")).strip().rstrip("/")
        if not base_url:
            raise ValueError("API URL cannot be empty.")

        headers = self._build_headers(config)
        headers["WM_SEC.ACCESS_TOKEN"] = self._get_access_token(config)
        query = parse.urlencode({"reportVersion": report_version})
        url = f"{base_url}/v3/report/reconreport/availableReconFiles?{query}"
        data = self._request_json(url, headers)
        raw_dates = data.get("availableApReportDates") or data.get("availableAPReportDates") or []
        if not isinstance(raw_dates, list):
            return []
        return [str(value or "").strip() for value in raw_dates if str(value or "").strip()]

    def fetch_recon_report_rows(
        self,
        config: dict,
        report_date: str,
        report_version: str = "v1",
        page_size: int = 200,
        progress_callback=None,
    ) -> list[dict]:
        base_url = str(config.get("base_url", "https://marketplace.walmartapis.com")).strip().rstrip("/")
        if not base_url:
            raise ValueError("API URL cannot be empty.")

        normalized_report_date = str(report_date or "").strip()
        if not normalized_report_date:
            raise ValueError("report_date is required.")

        headers = self._build_headers(config)
        headers["WM_SEC.ACCESS_TOKEN"] = self._get_access_token(config)

        offset = 0
        safe_page_size = max(1, min(int(page_size or 200), 1000))
        total_records = None
        rows: list[dict] = []

        while True:
            query = parse.urlencode(
                {
                    "reportDate": normalized_report_date,
                    "reportVersion": report_version,
                    "offset": offset,
                    "noOfRecords": safe_page_size,
                }
            )
            url = f"{base_url}/v3/report/reconreport/reconFileJson?{query}"
            data = self._request_json(url, headers)
            page_rows = data.get("reportData") or []
            if not isinstance(page_rows, list):
                page_rows = []
            rows.extend(page_rows)
            total_records = int(data.get("totalRecords", total_records or 0) or 0)

            if progress_callback is not None:
                progress_callback(
                    {
                        "stage": "fetch_recon_report",
                        "message": f"Fetching recon report {normalized_report_date}: {offset} - {offset + len(page_rows)}",
                        "current": min(len(rows), total_records) if total_records else len(rows),
                        "total": total_records if total_records else None,
                    }
                )

            next_offset = data.get("nextOffset")
            if not page_rows:
                break
            if total_records and len(rows) >= total_records:
                break
            if next_offset in ("", None):
                if len(page_rows) < safe_page_size:
                    break
                offset += safe_page_size
            else:
                offset = int(next_offset)

        return rows

    @staticmethod
    def _format_order_query_window(days: int) -> tuple[str, str]:
        end_dt = datetime.now(timezone.utc)
        start_dt = end_dt - timedelta(days=days)
        created_start_date = start_dt.strftime("%Y-%m-%d")
        created_end_date = end_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        return created_start_date, created_end_date

    @staticmethod
    def _format_order_query_window_by_datetime(start_dt: datetime, end_dt: datetime) -> tuple[str, str]:
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=timezone.utc)
        else:
            start_dt = start_dt.astimezone(timezone.utc)
        if end_dt.tzinfo is None:
            end_dt = end_dt.replace(tzinfo=timezone.utc)
        else:
            end_dt = end_dt.astimezone(timezone.utc)
        created_start_date = start_dt.strftime("%Y-%m-%d")
        created_end_date = end_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        return created_start_date, created_end_date

    def _fetch_order_list_page(
        self,
        base_url: str,
        headers: dict,
        next_cursor: str | None,
        days: int,
        ship_node_type: str,
    ) -> dict:
        if next_cursor:
            url = f"{base_url}/v3/orders{next_cursor}"
        else:
            created_start_date, created_end_date = self._format_order_query_window(days)
            query = parse.urlencode(
                {
                    "limit": 200,
                    "productInfo": "false",
                    "shipNodeType": ship_node_type,
                    "replacementInfo": "false",
                    "incentiveInfo": "false",
                    "createdStartDate": created_start_date,
                    "createdEndDate": created_end_date,
                }
            )
            url = f"{base_url}/v3/orders?{query}"
        return self._request_json(url, headers)

    def _fetch_order_list_page_by_datetime(
        self,
        base_url: str,
        headers: dict,
        next_cursor: str | None,
        start_dt: datetime,
        end_dt: datetime,
        ship_node_type: str,
    ) -> dict:
        if next_cursor:
            url = f"{base_url}/v3/orders{next_cursor}"
        else:
            created_start_date, created_end_date = self._format_order_query_window_by_datetime(start_dt, end_dt)
            query = parse.urlencode(
                {
                    "limit": 200,
                    "productInfo": "false",
                    "shipNodeType": ship_node_type,
                    "replacementInfo": "false",
                    "incentiveInfo": "false",
                    "createdStartDate": created_start_date,
                    "createdEndDate": created_end_date,
                }
            )
            url = f"{base_url}/v3/orders?{query}"
        return self._request_json(url, headers)

    def fetch_recent_order_summaries(self, config: dict, days: int = 3) -> tuple[list[dict], str, str]:
        base_url = str(config.get("base_url", "https://marketplace.walmartapis.com")).strip().rstrip("/")
        if not base_url:
            raise ValueError("API URL cannot be empty.")

        headers = self._build_headers(config)
        headers["WM_SEC.ACCESS_TOKEN"] = self._get_access_token(config)

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        start_dt = now - timedelta(days=days)
        start_text = start_dt.strftime("%Y-%m-%d %H:%M:%S")
        end_text = now.strftime("%Y-%m-%d %H:%M:%S")

        used_headers = dict(headers)
        summaries: list[dict] = []
        seen_ids = set()
        for ship_node_type in ("SellerFulfilled", "WFSFulfilled", "3PLFulfilled"):
            next_cursor = None
            while True:
                data = self._fetch_order_list_page(
                    base_url=base_url,
                    headers=used_headers,
                    next_cursor=next_cursor,
                    days=days,
                    ship_node_type=ship_node_type,
                )
                orders = self._to_list(
                    data.get("list", {}).get("elements", {}).get("order")
                    or data.get("elements", {}).get("order")
                    or data.get("orders")
                )
                for order in orders:
                    purchase_order_id = str(order.get("purchaseOrderId", "")).strip()
                    if not purchase_order_id or purchase_order_id in seen_ids:
                        continue
                    seen_ids.add(purchase_order_id)
                    order_time_text = self._epoch_to_text(order.get("orderDate"))
                    order_dt = self._parse_order_datetime(order_time_text)
                    if order_dt is not None and order_dt < start_dt:
                        continue
                    summaries.append(
                        {
                            "purchaseOrderId": purchase_order_id,
                            "customerOrderId": str(order.get("customerOrderId", "")).strip(),
                            "orderDate": order.get("orderDate"),
                            "orderDateText": order_time_text,
                            "orderType": str(order.get("orderType", "")).strip(),
                            "shipNodeType": ship_node_type,
                        }
                    )

                next_cursor = (
                    data.get("list", {}).get("meta", {}).get("nextCursor")
                    or data.get("meta", {}).get("nextCursor")
                    or ""
                )
                if not next_cursor:
                    break

        return summaries, start_text, end_text

    def fetch_recent_orders(self, config: dict, days: int = 3) -> tuple[list[dict], str, str]:
        summaries, start_text, end_text = self.fetch_recent_order_summaries(config, days=days)
        purchase_order_ids = [
            str(item.get("purchaseOrderId", "")).strip()
            for item in summaries
            if str(item.get("purchaseOrderId", "")).strip()
        ]
        details = self.fetch_order_details_by_purchase_order_ids(config, purchase_order_ids)
        return details, start_text, end_text

    def fetch_order_summaries_by_datetime_range(
        self,
        config: dict,
        start_dt: datetime,
        end_dt: datetime,
    ) -> tuple[list[dict], str, str]:
        base_url = str(config.get("base_url", "https://marketplace.walmartapis.com")).strip().rstrip("/")
        if not base_url:
            raise ValueError("API URL cannot be empty.")

        if end_dt < start_dt:
            raise ValueError("end_dt must be greater than or equal to start_dt.")

        headers = self._build_headers(config)
        headers["WM_SEC.ACCESS_TOKEN"] = self._get_access_token(config)

        start_utc = start_dt.astimezone(timezone.utc) if start_dt.tzinfo else start_dt.replace(tzinfo=timezone.utc)
        end_utc = end_dt.astimezone(timezone.utc) if end_dt.tzinfo else end_dt.replace(tzinfo=timezone.utc)
        start_text = start_utc.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")
        end_text = end_utc.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")

        used_headers = dict(headers)
        summaries: list[dict] = []
        seen_ids = set()
        for ship_node_type in ("SellerFulfilled", "WFSFulfilled", "3PLFulfilled"):
            next_cursor = None
            while True:
                data = self._fetch_order_list_page_by_datetime(
                    base_url=base_url,
                    headers=used_headers,
                    next_cursor=next_cursor,
                    start_dt=start_utc,
                    end_dt=end_utc,
                    ship_node_type=ship_node_type,
                )
                orders = self._to_list(
                    data.get("list", {}).get("elements", {}).get("order")
                    or data.get("elements", {}).get("order")
                    or data.get("orders")
                )
                for order in orders:
                    purchase_order_id = str(order.get("purchaseOrderId", "")).strip()
                    if not purchase_order_id or purchase_order_id in seen_ids:
                        continue
                    seen_ids.add(purchase_order_id)
                    order_time_text = self._epoch_to_text(order.get("orderDate"))
                    order_dt = self._parse_order_datetime(order_time_text)
                    if order_dt is not None:
                        order_dt = order_dt.replace(tzinfo=timezone.utc)
                        if order_dt < start_utc.replace(tzinfo=None).replace(tzinfo=timezone.utc) or order_dt > end_utc:
                            continue
                    summaries.append(
                        {
                            "purchaseOrderId": purchase_order_id,
                            "customerOrderId": str(order.get("customerOrderId", "")).strip(),
                            "orderDate": order.get("orderDate"),
                            "orderDateText": order_time_text,
                            "orderType": str(order.get("orderType", "")).strip(),
                            "shipNodeType": ship_node_type,
                        }
                    )

                next_cursor = (
                    data.get("list", {}).get("meta", {}).get("nextCursor")
                    or data.get("meta", {}).get("nextCursor")
                    or ""
                )
                if not next_cursor:
                    break

        return summaries, start_text, end_text

    def fetch_orders_by_datetime_range(
        self,
        config: dict,
        start_dt: datetime,
        end_dt: datetime,
    ) -> tuple[list[dict], str, str]:
        summaries, start_text, end_text = self.fetch_order_summaries_by_datetime_range(config, start_dt=start_dt, end_dt=end_dt)
        purchase_order_ids = [
            str(item.get("purchaseOrderId", "")).strip()
            for item in summaries
            if str(item.get("purchaseOrderId", "")).strip()
        ]
        details = self.fetch_order_details_by_purchase_order_ids(config, purchase_order_ids)
        return details, start_text, end_text

    @staticmethod
    def _parse_api_datetime(text: str) -> datetime | None:
        raw = str(text or "").strip()
        if not raw:
            return None
        normalized = raw.replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(normalized)
        except Exception:
            return None

    def fetch_recent_return_orders(self, config: dict, days: int = 90, progress_callback=None) -> tuple[list[dict], str, str]:
        base_url = str(config.get("base_url", "https://marketplace.walmartapis.com")).strip().rstrip("/")
        if not base_url:
            raise ValueError("API URL cannot be empty.")

        headers = self._build_headers(config)
        headers["WM_SEC.ACCESS_TOKEN"] = self._get_access_token(config)

        end_dt = datetime.now(timezone.utc)
        start_dt = end_dt - timedelta(days=days)
        start_text = start_dt.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")
        end_text = end_dt.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")

        rows: list[dict] = []
        seen_return_ids: set[str] = set()

        for wfs_enabled in ("N", "Y"):
            offset = 0
            limit = 200
            next_cursor = ""
            while True:
                if next_cursor:
                    url = f"{base_url}/v3/returns{next_cursor}"
                else:
                    query = parse.urlencode(
                        {
                            "limit": limit,
                            "offset": offset,
                            "isWFSEnabled": wfs_enabled,
                        }
                    )
                    url = f"{base_url}/v3/returns?{query}"

                data = self._request_json(url, headers)
                meta = data.get("meta", {}) or {}
                return_orders = self._to_list(data.get("returnOrders") or data.get("returns"))

                added_count = 0
                for item in return_orders:
                    if not isinstance(item, dict):
                        continue
                    return_order_id = str(item.get("returnOrderId", "")).strip()
                    if not return_order_id or return_order_id in seen_return_ids:
                        continue
                    return_dt = self._parse_api_datetime(item.get("returnOrderDate"))
                    if return_dt is not None and return_dt < start_dt:
                        continue
                    seen_return_ids.add(return_order_id)
                    rows.append(item)
                    added_count += 1

                if progress_callback is not None:
                    progress_callback(
                        {
                            "stage": "fetch_returns",
                            "message": f"Fetching return orders ({'WFS' if wfs_enabled == 'Y' else 'seller'}): {len(rows)}",
                            "current": len(rows),
                            "total": int(meta.get("totalCount", 0) or 0) if meta.get("totalCount") is not None else None,
                        }
                    )

                next_cursor = str(meta.get("nextCursor", "") or "").strip()
                if next_cursor:
                    continue
                if not return_orders:
                    break
                if len(return_orders) < limit:
                    break
                if added_count == 0:
                    break
                offset += limit

        return rows, start_text, end_text

    def normalize_order(self, order_data: dict, store_code: str, store_name: str) -> dict:
        shipping_info = order_data.get("shippingInfo", {}) or {}
        postal_address = shipping_info.get("postalAddress", {}) or {}
        address_lines = self._to_list(postal_address.get("address1") or postal_address.get("addressLine1"))
        address_line_1 = self._first_non_empty(
            postal_address.get("address1"),
            postal_address.get("addressLine1"),
            address_lines[0] if len(address_lines) > 0 else "",
        )
        address_line_2 = self._first_non_empty(
            postal_address.get("address2"),
            postal_address.get("addressLine2"),
            address_lines[1] if len(address_lines) > 1 else "",
        )
        recipient_phone = self._first_non_empty(
            shipping_info.get("phone"),
            postal_address.get("phone"),
            postal_address.get("dayPhone"),
            postal_address.get("mobilePhone"),
        )
        order_lines = self._to_list((order_data.get("orderLines", {}) or {}).get("orderLine"))

        line_items = []
        tracking_numbers = []
        ship_times = []
        statuses = []
        order_total_amount = 0.0

        for line in order_lines:
            line_number = str(line.get("lineNumber", "")).strip()
            item = line.get("item", {}) or {}
            sku = normalize_sku_token(item.get("sku", ""))
            product_name = str(item.get("productName", "")).strip()
            quantity = str((line.get("orderLineQuantity", {}) or {}).get("amount", "")).strip()
            quantity_value = float(quantity) if quantity not in ("", None) else 0.0

            charges = self._to_list((line.get("charges", {}) or {}).get("charge"))
            product_amount = 0.0
            for charge in charges:
                charge_type = str(charge.get("chargeType", "")).strip().upper()
                charge_name = str(charge.get("chargeName", "")).strip().lower()
                amount = float((charge.get("chargeAmount", {}) or {}).get("amount", 0) or 0)
                if charge_type == "PRODUCT" or "itemprice" in charge_name:
                    product_amount += amount

            unit_price = round(product_amount / quantity_value, 2) if quantity_value else round(product_amount, 2)
            item_amount = round(product_amount, 2)
            order_total_amount += item_amount

            line_statuses = self._to_list((line.get("orderLineStatuses", {}) or {}).get("orderLineStatus"))
            latest_tracking = ""
            latest_carrier = ""
            latest_ship_time = ""
            latest_status = ""
            for status_item in line_statuses:
                latest_status = str(status_item.get("status", "")).strip() or latest_status
                if latest_status:
                    statuses.append(latest_status)
                tracking_info = status_item.get("trackingInfo", {}) or {}
                if tracking_info:
                    latest_tracking = str(tracking_info.get("trackingNumber", "")).strip() or latest_tracking
                    carrier_name = tracking_info.get("carrierName", {})
                    if isinstance(carrier_name, dict):
                        latest_carrier = str(carrier_name.get("carrier", "")).strip() or latest_carrier
                    else:
                        latest_carrier = str(carrier_name or "").strip() or latest_carrier
                    latest_ship_time = self._epoch_to_text(tracking_info.get("shipDateTime")) or latest_ship_time

            if latest_tracking:
                tracking_numbers.append(latest_tracking)
            if latest_ship_time:
                ship_times.append(latest_ship_time)

            line_items.append(
                {
                    "line_no": line_number,
                    "sku": sku,
                    "product_name": product_name,
                    "unit_price": unit_price,
                    "quantity": quantity_value,
                    "item_amount": item_amount,
                    "carrier": latest_carrier,
                    "tracking_number": latest_tracking,
                }
            )

        unique_statuses = []
        for status in statuses:
            if status and status not in unique_statuses:
                unique_statuses.append(status)

        return {
            "store_code": store_code,
            "store_name": store_name,
            "platform_order_id": str(order_data.get("customerOrderId", "") or order_data.get("purchaseOrderId", "")).strip(),
            "purchase_order_id": str(order_data.get("purchaseOrderId", "")).strip(),
            "order_type": str(order_data.get("orderType", "")).strip(),
            "payment_time": self._epoch_to_text(order_data.get("orderDate")),
            "ship_deadline": self._epoch_to_text(shipping_info.get("estimatedShipDate")),
            "ship_time": ship_times[0] if ship_times else "",
            "delivery_date": self._epoch_to_text(shipping_info.get("estimatedDeliveryDate")),
            "customer_name": str(postal_address.get("name", "")).strip(),
            "recipient_phone": recipient_phone,
            "address1": address_line_1,
            "address2": address_line_2,
            "city": self._first_non_empty(postal_address.get("city"), postal_address.get("cityName")),
            "state": self._first_non_empty(postal_address.get("state"), postal_address.get("stateCode"), postal_address.get("province")),
            "postal_code": self._first_non_empty(postal_address.get("postalCode"), postal_address.get("zipCode"), postal_address.get("zip")),
            "country": self._first_non_empty(postal_address.get("country"), postal_address.get("countryCode")),
            "shipping_method": str(shipping_info.get("methodCode", "")).strip(),
            "tracking_number": tracking_numbers[0] if tracking_numbers else "",
            "order_status": ",".join(unique_statuses),
            "order_total_amount": round(order_total_amount, 2),
            "items": line_items,
        }
