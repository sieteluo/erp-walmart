import re
import shutil
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook

from app.models.db import get_connection, serialized_write
from app.services.ad_service import AdService
from app.services.import_log_service import ImportLogService
from app.services.walmart_order_api_service import WalmartOrderApiService
from app.utils.db_backup import create_db_backup
from app.utils.excel_helper import read_table
from app.utils.logger import get_logger
from app.utils.search_helper import build_multi_like_clause
from app.utils.sku_helper import normalize_sku_token
from app.utils.time_utils import now_EST, stored_EST_date
from config.settings import IMPORT_DIR


class InventoryService:
    RISK_SAFE = "Safe"
    RISK_LOW = "Low Warning"
    RISK_MEDIUM = "Medium Warning"
    RISK_HIGH = "High Risk"
    RISK_NO_MOVEMENT = "No Movement"
    RISK_UNKNOWN = "Unknown"
    MOVEMENT_NEW = "New"
    MOVEMENT_HIGH = "High Velocity"
    MOVEMENT_MEDIUM = "Medium Velocity"
    MOVEMENT_LOW = "Low Velocity"
    MOVEMENT_NONE = "No Movement"
    UNASSIGNED_REPORT_GROUP = "Unassigned"
    ARRIVAL_YES = "Yes"
    ARRIVAL_NO = "No"
    ARRIVAL_NO_MOVEMENT = "No Movement"
    ARRIVAL_UNKNOWN = "Unknown"
    HIGH_TACOS_THRESHOLD = 0.25
    LOW_PROFIT_THRESHOLD = 0
    LOW_LISTING_QUALITY_THRESHOLD = 60
    HIGH_STOCK_DAYS_THRESHOLD = 60
    YM_CODE_PATTERN = re.compile(r"YM[0-9A-Z]+", re.IGNORECASE)
    YEAR_PATTERN = re.compile(r"\b(20\d{2})\b")
    TITLE_STOP_WORDS = {
        "新款", "老款", "现货", "库存", "海外仓", "用户", "颜色", "配件", "配件包",
        "2024", "2025", "2026", "的", "款", "新", "老",
    }

    def __init__(self) -> None:
        self.logger = get_logger("inventory_service")
        self.import_log_service = ImportLogService()
        self.api_service = WalmartOrderApiService()

    @staticmethod
    def _safe_str(value) -> str:
        if value is None:
            return ""
        text = str(value).strip()
        return "" if text.lower() in ("nan", "nat", "none") else text

    @staticmethod
    def _safe_float(value) -> float:
        try:
            if value in ("", None):
                return 0.0
            text = str(value).strip().replace("$", "").replace(",", "").replace("%", "")
            return float(text) if text else 0.0
        except Exception:
            return 0.0

    @classmethod
    def _normalize_identifier(cls, value) -> str:
        text = cls._safe_str(value)
        if not text:
            return ""
        try:
            number = float(text.replace(",", ""))
            if number.is_integer():
                return str(abs(int(number)))
        except Exception:
            pass
        text = text.replace(",", "")
        return text[:-2] if text.endswith(".0") else text

    @staticmethod
    def _find_column(df_columns, alias_list):
        normalized = {str(col).strip().lower(): col for col in df_columns}
        for alias in alias_list:
            key = str(alias).strip().lower()
            if key in normalized:
                return normalized[key]
        return None

    def _resolve_columns(self, df):
        aliases = {
            "sku": ["SKU", "Sku", "sku"],
            "item_id": ["Item ID", "ItemID", "item id", "Product ID"],
            "item_name": ["Item name", "Item Name", "Product Name", "Name"],
            "daily_sales": ["Daily sales", "Daily Sales"],
            "daily_units_sold": ["Daily units sold", "Daily Units Sold"],
            "available_units": ["Available units", "Available Units", "WFS Available", "Available"],
            "reserved_units": ["Reserved units", "Reserved Units", "Reserved"],
            "inbound_units": ["Inbound units", "Inbound Units", "Walmart Inbound", "Inbound"],
            "unavailable_units": ["Unavailable units", "Unavailable Units", "Unavailable"],
            "days_of_supply": ["Days of supply", "Days Of Supply"],
            "out_of_stock_date": ["Out-of-stock date", "Out of stock date", "Out-of-Stock Date"],
            "sell_through_rate": ["Sell through rate", "Sell Through Rate"],
        }
        resolved = {key: self._find_column(df.columns, value) for key, value in aliases.items()}
        missing = [key for key in ("sku", "item_id", "item_name", "available_units") if not resolved[key]]
        if missing:
            raise ValueError(f"Inventory file is missing required fields: {', '.join(missing)}")
        return resolved

    def _extract_ym_code(self, value) -> str:
        match = self.YM_CODE_PATTERN.search(self._safe_str(value))
        return match.group(0).upper() if match else ""

    @classmethod
    def _extract_title_year(cls, value) -> str:
        text = cls._safe_str(value)
        match = cls.YEAR_PATTERN.search(text)
        return match.group(1) if match else ""

    @classmethod
    def _normalize_title_text(cls, value) -> str:
        text = cls._safe_str(value).upper()
        if not text:
            return ""
        text = cls.YM_CODE_PATTERN.sub(" ", text)
        text = re.sub(r"20\d{2}", " ", text)
        text = text.replace("（", "(").replace("）", ")").replace("　", " ")
        for word in cls.TITLE_STOP_WORDS:
            text = text.replace(word.upper(), " ")
        text = re.sub(r"[^0-9A-Z\u4e00-\u9fff]+", " ", text)
        return re.sub(r"\s+", " ", text).strip()

    @classmethod
    def _extract_title_keywords(cls, value) -> list[str]:
        normalized = cls._normalize_title_text(value)
        if not normalized:
            return []

        keywords: list[str] = []
        seen: set[str] = set()
        stop_words = {word.upper() for word in cls.TITLE_STOP_WORDS}
        for token in normalized.split():
            token = token.strip()
            if not token or token in seen or token in stop_words:
                continue
            if len(token) == 1 and not token.isdigit():
                continue
            seen.add(token)
            keywords.append(token)
        return keywords

    def _build_inventory_name_candidates(self, cursor) -> list[dict]:
        cursor.execute(
            """
            SELECT DISTINCT sku, product_name_cn
            FROM inventory_wfs
            WHERE product_name_cn IS NOT NULL AND TRIM(product_name_cn) <> ''
            """
        )
        candidates = []
        for row in cursor.fetchall():
            product_name = self._safe_str(row["product_name_cn"])
            normalized = self._normalize_title_text(product_name)
            keywords = self._extract_title_keywords(product_name)
            if not normalized or not keywords:
                continue
            candidates.append(
                {
                    "sku": row["sku"],
                    "product_name_cn": product_name,
                    "title_year": self._extract_title_year(product_name),
                    "normalized": normalized,
                    "keywords": keywords,
                }
            )
        return candidates

    def _match_inventory_by_title_keywords(self, title: str, candidates: list[dict]) -> str:
        title_year = self._extract_title_year(title)
        normalized_title = self._normalize_title_text(title)
        title_keywords = self._extract_title_keywords(title)
        if not normalized_title or not title_keywords:
            return ""

        title_keyword_set = set(title_keywords)
        scored: list[tuple[float, str]] = []
        for candidate in candidates:
            candidate_year = candidate.get("title_year", "")
            if title_year or candidate_year:
                if not title_year or not candidate_year or title_year != candidate_year:
                    continue

            candidate_keywords = set(candidate["keywords"])
            shared_keywords = title_keyword_set & candidate_keywords
            if not shared_keywords:
                continue

            overlap_score = len(shared_keywords) / max(len(title_keyword_set), len(candidate_keywords))
            ratio_score = SequenceMatcher(None, normalized_title, candidate["normalized"]).ratio()
            containment_bonus = 0.2 if (
                normalized_title in candidate["normalized"] or candidate["normalized"] in normalized_title
            ) else 0.0
            score = overlap_score * 0.65 + ratio_score * 0.35 + containment_bonus
            if score >= 0.74:
                scored.append((score, candidate["sku"]))

        if not scored:
            return ""

        scored.sort(key=lambda item: item[0], reverse=True)
        best_score, best_sku = scored[0]
        if len(scored) == 1:
            return best_sku

        return best_sku if best_score - scored[1][0] >= 0.08 else ""

    @serialized_write(lambda self, file_path: "import_overseas_warehouse_inventory")
    def import_overseas_warehouse_inventory(self, file_path: str) -> dict:
        batch_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        file_name = Path(file_path).name
        df = pd.read_excel(file_path).fillna("")
        if df.empty:
            raise ValueError("Overseas warehouse inventory file is empty.")

        sku_col = self._find_column(df.columns, ["SKU编码", "SKU", "sku", "sku code"])
        qty_col = self._find_column(df.columns, ["当前有效库存", "有效库存", "海外仓库存", "available qty", "quantity"])
        title_col = self._find_column(df.columns, ["中文标题", "产品名称", "标题", "name"])
        if not sku_col and len(df.columns) > 1:
            sku_col = df.columns[1]
        if not qty_col and len(df.columns) > 8:
            qty_col = df.columns[8]
        if not title_col and len(df.columns) > 3:
            title_col = df.columns[3]
        if not sku_col or not qty_col:
            raise ValueError("Overseas warehouse inventory file is missing required columns: SKU编码 / 当前有效库存")

        shutil.copy(file_path, IMPORT_DIR / f"{batch_id}_OVERSEAS_{file_name}")
        create_db_backup("import_overseas_warehouse_inventory")

        conn = get_connection()
        updated_rows = 0
        matched_skus: set[str] = set()
        unmatched_skus: list[str] = []
        unique_skus: set[str] = set()
        try:
            cursor = conn.cursor()
            name_candidates = self._build_inventory_name_candidates(cursor)
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            for _, raw in df.iterrows():
                sku = normalize_sku_token(raw.get(sku_col))
                if not sku:
                    continue
                unique_skus.add(sku)
                overseas_qty = self._safe_float(raw.get(qty_col))
                title = self._safe_str(raw.get(title_col)) if title_col else ""

                cursor.execute(
                    """
                    SELECT store_code, available_units, local_available_qty, sku
                    FROM inventory_wfs
                    WHERE sku = ?
                    """,
                    (sku,),
                )
                rows = cursor.fetchall()
                matched_key = sku
                if not rows:
                    ym_code = self._extract_ym_code(title)
                    if ym_code:
                        cursor.execute(
                            """
                            SELECT store_code, available_units, local_available_qty, sku
                            FROM inventory_wfs
                            WHERE UPPER(COALESCE(product_name_cn, '')) LIKE ?
                            """,
                            (f"%{ym_code}%",),
                        )
                        rows = cursor.fetchall()
                        if rows:
                            matched_key = ym_code

                if not rows and title:
                    matched_sku = self._match_inventory_by_title_keywords(title, name_candidates)
                    if matched_sku:
                        cursor.execute(
                            """
                            SELECT store_code, available_units, local_available_qty, sku
                            FROM inventory_wfs
                            WHERE sku = ?
                            """,
                            (matched_sku,),
                        )
                        rows = cursor.fetchall()
                        if rows:
                            matched_key = matched_sku

                if not rows:
                    unmatched_skus.append(sku)
                    continue

                matched_skus.add(matched_key)
                for row in rows:
                    available = self._safe_float(row["available_units"])
                    local_qty = self._safe_float(row["local_available_qty"])
                    cursor.execute(
                        """
                        UPDATE inventory_wfs
                        SET overseas_warehouse_qty = ?,
                            total_available_qty = ?,
                            updated_at = ?
                        WHERE store_code = ? AND sku = ?
                        """,
                        (
                            overseas_qty,
                            available + local_qty + overseas_qty,
                            now_str,
                            row["store_code"],
                            row["sku"],
                        ),
                    )
                    updated_rows += 1

            conn.commit()
            self.import_log_service.create_log(
                batch_id,
                "MULTI",
                "Overseas Warehouse",
                file_name,
                str(Path(file_path).resolve()),
                "overseas_warehouse_inventory",
                inserted_orders=0,
                updated_orders=updated_rows,
                inserted_items=0,
                skipped_items=len(unmatched_skus),
                status="success",
                error_message="",
            )
            return {
                "success": True,
                "batch_id": batch_id,
                "file_name": file_name,
                "source_rows": len(df),
                "unique_skus": len(unique_skus),
                "matched_skus": len(matched_skus),
                "updated_rows": updated_rows,
                "unmatched_skus": len(unmatched_skus),
                "unmatched_examples": unmatched_skus[:20],
                "message": f"Overseas warehouse inventory import completed: matched {len(matched_skus)} SKU(s), updated {updated_rows} row(s), unmatched {len(unmatched_skus)} SKU(s).",
            }
        except Exception as exc:
            conn.rollback()
            try:
                self.import_log_service.create_log(
                    batch_id,
                    "MULTI",
                    "Overseas Warehouse",
                    file_name,
                    str(Path(file_path).resolve()),
                    "overseas_warehouse_inventory",
                    inserted_orders=0,
                    updated_orders=updated_rows,
                    inserted_items=0,
                    skipped_items=len(unmatched_skus),
                    status="failed",
                    error_message=str(exc),
                )
            except Exception:
                pass
            self.logger.exception("Overseas warehouse inventory import failed")
            raise
        finally:
            conn.close()

    def _days_until(self, date_value: str) -> float | None:
        text = self._safe_str(date_value)
        if not text:
            return None
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y"):
            try:
                target = datetime.strptime(text[:10], fmt).date()
                return float((target - now_EST().date()).days)
            except Exception:
                continue
        return None

    def _build_movement_group(self, daily_units_7d: float, launch_date: str = "") -> str:
        launch_date = self._safe_str(launch_date)
        if launch_date:
            try:
                days_since_launch = (now_EST().date() - datetime.strptime(launch_date[:10], "%Y-%m-%d").date()).days
                if 0 <= days_since_launch < 30:
                    return self.MOVEMENT_NEW
            except Exception:
                pass
        if daily_units_7d >= 3:
            return self.MOVEMENT_HIGH
        if daily_units_7d >= 1:
            return self.MOVEMENT_MEDIUM
        if daily_units_7d > 0:
            return self.MOVEMENT_LOW
        return self.MOVEMENT_NONE

    def is_high_stock(self, row: dict) -> bool:
        daily_7d = self._safe_float(row.get("daily_units_7d"))
        if daily_7d <= 0:
            return False
        turnover_days = row.get("inventory_turnover_days")
        if turnover_days is None:
            return False
        return self._safe_float(turnover_days) > self.HIGH_STOCK_DAYS_THRESHOLD and daily_7d < 1

    def get_arrival_warning(self, row: dict) -> str:
        daily_7d = self._safe_float(row.get("daily_units_7d"))
        available_days = row.get("available_days")
        if daily_7d <= 0:
            return self.ARRIVAL_NO_MOVEMENT
        if available_days is None:
            return self.ARRIVAL_UNKNOWN

        available_days = self._safe_float(available_days)
        production_cycle = self._safe_float(row.get("production_cycle_days"))
        shipping_lead = self._safe_float(row.get("shipping_lead_days"))
        total_lead_time = production_cycle + shipping_lead
        total_inbound = self._safe_float(row.get("total_inbound_qty"))
        nearest_arrival_days = self._days_until(row.get("nearest_arrival_date", ""))

        if total_inbound <= 0:
            return self.ARRIVAL_YES if total_lead_time > 0 and available_days < total_lead_time else self.ARRIVAL_NO
        if nearest_arrival_days is not None:
            return self.ARRIVAL_YES if nearest_arrival_days > available_days else self.ARRIVAL_NO
        if total_lead_time > 0:
            return self.ARRIVAL_YES if available_days < total_lead_time else self.ARRIVAL_NO
        return self.ARRIVAL_UNKNOWN

    def get_risk_level(self, row: dict) -> str:
        daily_7d = self._safe_float(row.get("daily_units_7d"))
        available_days = row.get("available_days")
        total_cover_days = row.get("total_cover_days")
        total_inbound = self._safe_float(row.get("total_inbound_qty"))
        lead_days = self._safe_float(row.get("production_cycle_days")) + self._safe_float(row.get("shipping_lead_days"))
        arrival_warning = row.get("arrival_warning") or self.get_arrival_warning(row)

        if daily_7d <= 0:
            return self.RISK_NO_MOVEMENT
        if available_days is None:
            return self.RISK_UNKNOWN

        available_days = self._safe_float(available_days)
        if available_days > 30 and arrival_warning != self.ARRIVAL_YES:
            return self.RISK_SAFE
        if available_days > 15:
            return self.RISK_LOW if arrival_warning == self.ARRIVAL_YES else self.RISK_SAFE
        if available_days > 7:
            return self.RISK_MEDIUM
        if total_inbound <= 0:
            return self.RISK_HIGH
        if lead_days > 0 and total_cover_days is not None and self._safe_float(total_cover_days) < lead_days:
            return self.RISK_HIGH
        if arrival_warning == self.ARRIVAL_YES:
            return self.RISK_HIGH
        return self.RISK_MEDIUM

    def _calculate_risk_fields(self, row: dict) -> dict:
        available = self._safe_float(row.get("available_units"))
        inbound = self._safe_float(row.get("inbound_units"))
        manual_inbound = self._safe_float(row.get("manual_inbound_units"))
        local_qty = self._safe_float(row.get("local_available_qty"))
        overseas = self._safe_float(row.get("overseas_warehouse_qty"))
        first_leg = self._safe_float(row.get("first_leg_inbound_qty"))
        daily_7d = self._safe_float(row.get("daily_units_7d"))
        daily_30d = self._safe_float(row.get("daily_units_30d"))
        lead_days = self._safe_float(row.get("production_cycle_days")) + self._safe_float(row.get("shipping_lead_days"))
        total_inbound = inbound + manual_inbound + first_leg
        total_stock = available + inbound + manual_inbound + local_qty + overseas + first_leg
        total_available = available + local_qty + overseas

        available_days = available / daily_7d if daily_7d > 0 else None
        total_cover_days = total_stock / daily_7d if daily_7d > 0 else None
        turnover_days = total_stock / daily_7d if daily_7d > 0 else None
        calc_row = {
            **row,
            "available_days": available_days,
            "total_cover_days": total_cover_days,
            "inventory_turnover_days": turnover_days,
            "total_inbound_qty": total_inbound,
        }
        arrival_warning = self.get_arrival_warning(calc_row)
        calc_row["arrival_warning"] = arrival_warning
        risk_level = self.get_risk_level(calc_row)
        is_oos_risk = risk_level in {self.RISK_LOW, self.RISK_MEDIUM, self.RISK_HIGH}
        is_high_stock = self.is_high_stock(calc_row)
        row.update({
            "total_inbound_qty": round(total_inbound, 2),
            "total_stock_qty": round(total_stock, 2),
            "total_available_qty": round(total_available, 2),
            "manual_inbound_flag": 1 if manual_inbound > 0 else 0,
            "available_days": round(available_days, 2) if available_days is not None else None,
            "total_cover_days": round(total_cover_days, 2) if total_cover_days is not None else None,
            "inventory_turnover_days": round(turnover_days, 2) if turnover_days is not None else None,
            "arrival_warning": arrival_warning,
            "is_oos_risk": 1 if is_oos_risk else 0,
            "is_high_stock": 1 if is_high_stock else 0,
            "risk_level": risk_level,
            "movement_group": self._build_movement_group(daily_7d, row.get("launch_date", "")),
        })
        return row

    def _is_effective_row(self, row: dict) -> bool:
        return any(self._safe_float(row.get(key)) > 0 for key in (
            "sales_units_7d", "available_units", "inbound_units",
            "manual_inbound_units", "local_available_qty", "overseas_warehouse_qty", "first_leg_inbound_qty",
        ))

    def is_valid_row(self, row: dict) -> bool:
        return self._is_effective_row(row)

    def _should_restock(self, row: dict) -> bool:
        return bool(row.get("is_oos_risk")) or row.get("risk_level") == self.RISK_HIGH

    def _inventory_payload_from_existing(self, row: dict) -> dict:
        return {
            "wfs_inbound_units": self._existing_wfs_inbound_units(row),
            "manual_inbound_units": self._safe_float(row.get("manual_inbound_units", 0)),
            "local_available_qty": self._safe_float(row.get("local_available_qty", 0)),
            "overseas_warehouse_qty": self._safe_float(row.get("overseas_warehouse_qty", 0)),
            "first_leg_inbound_qty": self._safe_float(row.get("first_leg_inbound_qty", 0)),
            "nearest_arrival_date": self._safe_str(row.get("nearest_arrival_date", "")),
            "final_arrival_date": self._safe_str(row.get("final_arrival_date", "")),
            "production_cycle_days": self._safe_float(row.get("production_cycle_days", 0)),
            "shipping_lead_days": self._safe_float(row.get("shipping_lead_days", 0)),
            "launch_date": self._safe_str(row.get("launch_date", "")),
            "remark": self._safe_str(row.get("remark", "")),
        }

    def _existing_wfs_inbound_units(self, row: dict) -> float:
        wfs_inbound = self._safe_float(row.get("wfs_inbound_units", 0))
        if wfs_inbound > 0:
            return wfs_inbound
        return self._safe_float(row.get("inbound_units", 0))

    @staticmethod
    def _normalize_inventory_log_datetime(value: str, is_end: bool = False) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        if "T" in text:
            return text
        suffix = "23:59:59.000Z" if is_end else "00:00:00.000Z"
        return f"{text}T{suffix}"

    def _find_shipping_plan_skus_by_shipment_id(self, shipment_id: str) -> list[str]:
        shipment_id = self._safe_str(shipment_id)
        if not shipment_id:
            return []

        shipping_dir = Path("shipping")
        if not shipping_dir.exists():
            return []

        found_skus: list[str] = []
        seen = set()
        for workbook_path in sorted(shipping_dir.glob("*发货计划*.xlsx")):
            try:
                workbook = load_workbook(workbook_path, read_only=True, data_only=True)
            except Exception:
                continue
            for worksheet in workbook.worksheets:
                for row in worksheet.iter_rows(values_only=True):
                    values = [self._safe_str(value) for value in row]
                    if not values:
                        continue
                    joined = " | ".join(values)
                    if shipment_id not in joined:
                        continue
                    sku = normalize_sku_token(values[1] if len(values) > 1 else "")
                    if sku and sku not in seen:
                        seen.add(sku)
                        found_skus.append(sku)
        return found_skus

    def query_wfs_inventory_log(
        self,
        store_code: str,
        store_name: str,
        sku: str = "",
        shipment_id: str = "",
        start_date: str = "",
        end_date: str = "",
        progress_callback=None,
    ) -> dict:
        store_code = self._safe_str(store_code)
        store_name = self._safe_str(store_name)
        sku = normalize_sku_token(sku)
        shipment_id = self._safe_str(shipment_id)
        if not store_code or not store_name:
            raise ValueError("Select a specific store before querying inventory log.")
        if not sku and not shipment_id:
            raise ValueError("Fill in SKU or WFA/Shipment ID first.")

        resolved_skus = [sku] if sku else self._find_shipping_plan_skus_by_shipment_id(shipment_id)
        if not resolved_skus:
            raise ValueError("No SKU was resolved from the current input. Please provide a SKU or verify the WFA/Shipment ID.")

        config = self.api_service.get_store_config(store_code)
        start_date = self._normalize_inventory_log_datetime(start_date, is_end=False)
        end_date = self._normalize_inventory_log_datetime(end_date, is_end=True)

        result_rows: list[dict] = []
        query_targets = []
        total_targets = len(resolved_skus)
        for index, resolved_sku in enumerate(resolved_skus, start=1):
            if progress_callback is not None:
                progress_callback(
                    {
                        "stage": "prepare_inventory_log",
                        "message": f"Querying inventory log {index}/{total_targets}: {resolved_sku}",
                        "current": index - 1,
                        "total": total_targets,
                    }
                )
            payload = self.api_service.fetch_wfs_inventory_log(
                config=config,
                seller_sku=resolved_sku,
                shipment_id=shipment_id,
                start_date=start_date,
                end_date=end_date,
                progress_callback=progress_callback,
            )
            query_targets.append(
                {
                    "sku": payload.get("vendor_sku") or resolved_sku,
                    "gtin": payload.get("gtin", ""),
                    "product_name": payload.get("product_name", ""),
                }
            )
            for row in payload.get("logs", []):
                result_rows.append(
                    {
                        "store_code": store_code,
                        "store_name": store_name,
                        "sku": payload.get("vendor_sku") or resolved_sku,
                        "gtin": payload.get("gtin", ""),
                        "product_name": payload.get("product_name", ""),
                        "shipment_id": self._safe_str(row.get("shipmentId")),
                        "transaction_time": self._safe_str(row.get("transactionTime")),
                        "changed_units": self._safe_float(row.get("changedUnits")),
                        "transaction_type": self._safe_str(row.get("transactionType")),
                        "transaction_reason_code": self._safe_str(row.get("transactionReasonCode")),
                        "transaction_reason_desc": self._safe_str(row.get("transactionReasonDesc")),
                        "transaction_location": self._safe_str(row.get("transactionLocation")),
                        "fc_name": self._safe_str(row.get("fcName")),
                        "on_hand_qty": self._safe_float(row.get("onHandQty")),
                        "available_qty": self._safe_float(row.get("availableQty")),
                    }
                )

        result_rows.sort(key=lambda item: (item.get("transaction_time", ""), item.get("sku", "")), reverse=True)
        positive_rows = [row for row in result_rows if self._safe_float(row.get("changed_units")) > 0]
        positive_rows.sort(key=lambda item: item.get("transaction_time", ""))

        return {
            "store_code": store_code,
            "store_name": store_name,
            "query_sku": sku,
            "query_shipment_id": shipment_id,
            "resolved_skus": resolved_skus,
            "targets": query_targets,
            "rows": result_rows,
            "first_positive_time": positive_rows[0]["transaction_time"] if positive_rows else "",
        }

    def _deduct_arrived_inbound_units(self, existing_row: dict, new_available_units: float) -> float:
        existing_inbound = self._existing_wfs_inbound_units(existing_row)
        if existing_inbound <= 0:
            return 0.0

        previous_available = self._safe_float(existing_row.get("available_units", 0))
        arrived_units = self._safe_float(new_available_units) - previous_available
        if arrived_units <= 0:
            return existing_inbound

        return max(0.0, existing_inbound - arrived_units)

    def _resolve_backend_inbound_units(self, source_row: dict, existing_row: dict, fallback_from_existing: bool = True) -> float:
        for key in (
            "inboundUnits",
            "inbound_units",
            "inboundQty",
            "inboundQuantity",
            "receivingQty",
            "receivingQuantity",
            "inbound",
        ):
            if key in source_row and self._safe_str(source_row.get(key)) != "":
                return self._safe_float(source_row.get(key))
        if fallback_from_existing:
            return self._existing_wfs_inbound_units(existing_row)
        return 0.0

    @serialized_write(lambda self, file_path, store_code, store_name: f"import_inventory:{store_code}")
    def import_inventory(self, file_path: str, store_code: str, store_name: str) -> dict:
        if not store_code or not store_name:
            raise ValueError("Select a specific store before importing inventory.")
        batch_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        file_name = Path(file_path).name
        df = read_table(file_path).fillna("")
        columns = self._resolve_columns(df)
        normalized_rows = []
        sku_set: set[str] = set()
        for _, raw in df.iterrows():
            sku = normalize_sku_token(raw.get(columns["sku"]))
            if not sku:
                continue
            normalized_rows.append({"sku": sku, "raw": raw})
            sku_set.add(sku)
        shutil.copy(file_path, IMPORT_DIR / f"{batch_id}_{store_code}_{file_name}")
        create_db_backup(f"import_inventory_{store_code}")
        conn = get_connection()
        inserted_count = updated_count = 0
        try:
            cursor = conn.cursor()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            existing_rows_by_sku: dict[str, dict] = {}
            sku_master_by_sku: dict[str, dict] = {}
            if sku_set:
                placeholders = ",".join("?" for _ in sku_set)
                cursor.execute(
                    f"SELECT * FROM inventory_wfs WHERE store_code = ? AND sku IN ({placeholders})",
                    (store_code, *sorted(sku_set)),
                )
                existing_rows_by_sku = {
                    normalize_sku_token(row["sku"]): dict(row)
                    for row in cursor.fetchall()
                    if normalize_sku_token(row["sku"])
                }
                cursor.execute(
                    f"SELECT sku, product_name_cn, product_name_en, product_name FROM sku_master WHERE sku IN ({placeholders})",
                    tuple(sorted(sku_set)),
                )
                sku_master_by_sku = {
                    normalize_sku_token(row["sku"]): dict(row)
                    for row in cursor.fetchall()
                    if normalize_sku_token(row["sku"])
                }

            for normalized in normalized_rows:
                raw = normalized["raw"]
                sku = normalized["sku"]
                existing_row = dict(existing_rows_by_sku.get(sku, {}))
                keep = self._inventory_payload_from_existing(existing_row)
                sku_master_row = sku_master_by_sku.get(sku)
                item_name = self._safe_str(raw.get(columns["item_name"]))
                product_name = item_name
                if sku_master_row:
                    product_name = self._safe_str(sku_master_row.get("product_name_cn")) or self._safe_str(sku_master_row.get("product_name")) or item_name

                available_units = self._merge_numeric(raw.get(columns["available_units"]) if columns["available_units"] else "", self._safe_float(raw.get(columns["available_units"])) if columns["available_units"] else 0, existing_row.get("available_units", 0))
                values = {
                    "store_name": store_name,
                    "item_id": self._merge_text(self._normalize_identifier(raw.get(columns["item_id"])), existing_row.get("item_id", "")),
                    "product_name_cn": self._merge_text(product_name, existing_row.get("product_name_cn", "")),
                    "daily_sales": self._merge_numeric(raw.get(columns["daily_sales"]) if columns["daily_sales"] else "", self._safe_float(raw.get(columns["daily_sales"])) if columns["daily_sales"] else 0, existing_row.get("daily_sales", 0)),
                    "daily_units_sold": self._merge_numeric(raw.get(columns["daily_units_sold"]) if columns["daily_units_sold"] else "", self._safe_float(raw.get(columns["daily_units_sold"])) if columns["daily_units_sold"] else 0, existing_row.get("daily_units_sold", 0)),
                    "available_units": available_units,
                    "reserved_units": self._merge_numeric(raw.get(columns["reserved_units"]) if columns["reserved_units"] else "", self._safe_float(raw.get(columns["reserved_units"])) if columns["reserved_units"] else 0, existing_row.get("reserved_units", 0)),
                    "wfs_inbound_units": self._merge_numeric(
                        raw.get(columns["inbound_units"]) if columns["inbound_units"] else "",
                        self._safe_float(raw.get(columns["inbound_units"])) if columns["inbound_units"] else 0,
                        existing_row.get("wfs_inbound_units", existing_row.get("inbound_units", 0)),
                    ),
                    "unavailable_units": self._merge_numeric(raw.get(columns["unavailable_units"]) if columns["unavailable_units"] else "", self._safe_float(raw.get(columns["unavailable_units"])) if columns["unavailable_units"] else 0, existing_row.get("unavailable_units", 0)),
                    "days_of_supply": self._merge_numeric(raw.get(columns["days_of_supply"]) if columns["days_of_supply"] else "", self._safe_float(raw.get(columns["days_of_supply"])) if columns["days_of_supply"] else 0, existing_row.get("days_of_supply", 0)),
                    "out_of_stock_date": self._merge_text(self._safe_str(raw.get(columns["out_of_stock_date"])) if columns["out_of_stock_date"] else "", existing_row.get("out_of_stock_date", "")),
                    "sell_through_rate": self._merge_numeric(raw.get(columns["sell_through_rate"]) if columns["sell_through_rate"] else "", self._safe_float(raw.get(columns["sell_through_rate"])) if columns["sell_through_rate"] else 0, existing_row.get("sell_through_rate", 0)),
                    **keep,
                }
                values["inbound_units"] = values["wfs_inbound_units"]
                values["total_available_qty"] = values["available_units"] + values["local_available_qty"] + values["overseas_warehouse_qty"]
                values["sales_group"] = self._build_movement_group(values["daily_units_sold"], values["launch_date"])

                if existing_row:
                    cursor.execute(
                        """
                        UPDATE inventory_wfs
                        SET store_name = ?, item_id = ?, product_name_cn = ?, daily_sales = ?,
                            daily_units_sold = ?, available_units = ?, reserved_units = ?,
                            inbound_units = ?, wfs_inbound_units = ?, manual_inbound_units = ?, unavailable_units = ?, days_of_supply = ?,
                            out_of_stock_date = ?, sell_through_rate = ?, local_available_qty = ?,
                            overseas_warehouse_qty = ?, first_leg_inbound_qty = ?,
                            total_available_qty = ?, sales_group = ?, launch_date = ?, remark = ?,
                            updated_at = ?
                        WHERE store_code = ? AND sku = ?
                        """,
                        (
                            values["store_name"], values["item_id"], values["product_name_cn"], values["daily_sales"],
                            values["daily_units_sold"], values["available_units"], values["reserved_units"],
                            values["inbound_units"], values["wfs_inbound_units"], values["manual_inbound_units"], values["unavailable_units"], values["days_of_supply"],
                            values["out_of_stock_date"], values["sell_through_rate"], values["local_available_qty"],
                            values["overseas_warehouse_qty"], values["first_leg_inbound_qty"],
                            values["total_available_qty"], values["sales_group"], values["launch_date"],
                            values["remark"], now_str, store_code, sku,
                        ),
                    )
                    updated_count += 1
                    existing_rows_by_sku[sku] = {
                        **existing_row,
                        "item_id": values["item_id"],
                        "product_name_cn": values["product_name_cn"],
                        "available_units": values["available_units"],
                        "reserved_units": values["reserved_units"],
                        "inbound_units": values["inbound_units"],
                        "wfs_inbound_units": values["wfs_inbound_units"],
                        "manual_inbound_units": values["manual_inbound_units"],
                        "unavailable_units": values["unavailable_units"],
                        "days_of_supply": values["days_of_supply"],
                        "out_of_stock_date": values["out_of_stock_date"],
                        "sell_through_rate": values["sell_through_rate"],
                        "local_available_qty": values["local_available_qty"],
                        "overseas_warehouse_qty": values["overseas_warehouse_qty"],
                        "first_leg_inbound_qty": values["first_leg_inbound_qty"],
                        "total_available_qty": values["total_available_qty"],
                        "sales_group": values["sales_group"],
                        "launch_date": values["launch_date"],
                        "remark": values["remark"],
                    }
                else:
                    cursor.execute(
                        """
                        INSERT INTO inventory_wfs (
                            store_code, store_name, sku, item_id, product_name_cn, daily_sales,
                            daily_units_sold, available_units, reserved_units, inbound_units, wfs_inbound_units, manual_inbound_units,
                            unavailable_units, days_of_supply, out_of_stock_date, sell_through_rate,
                            local_available_qty, overseas_warehouse_qty, first_leg_inbound_qty,
                            total_available_qty, sales_group, launch_date, remark, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            store_code, values["store_name"], sku, values["item_id"], values["product_name_cn"],
                            values["daily_sales"], values["daily_units_sold"], values["available_units"],
                            values["reserved_units"], values["inbound_units"], values["wfs_inbound_units"], values["manual_inbound_units"], values["unavailable_units"],
                            values["days_of_supply"], values["out_of_stock_date"], values["sell_through_rate"],
                            values["local_available_qty"], values["overseas_warehouse_qty"],
                            values["first_leg_inbound_qty"], values["total_available_qty"], values["sales_group"],
                            values["launch_date"], values["remark"], now_str,
                        ),
                    )
                    inserted_count += 1
                    existing_rows_by_sku[sku] = {
                        "store_code": store_code,
                        "store_name": values["store_name"],
                        "sku": sku,
                        "item_id": values["item_id"],
                        "product_name_cn": values["product_name_cn"],
                        "daily_sales": values["daily_sales"],
                        "daily_units_sold": values["daily_units_sold"],
                        "available_units": values["available_units"],
                        "reserved_units": values["reserved_units"],
                        "inbound_units": values["inbound_units"],
                        "wfs_inbound_units": values["wfs_inbound_units"],
                        "manual_inbound_units": values["manual_inbound_units"],
                        "unavailable_units": values["unavailable_units"],
                        "days_of_supply": values["days_of_supply"],
                        "out_of_stock_date": values["out_of_stock_date"],
                        "sell_through_rate": values["sell_through_rate"],
                        "local_available_qty": values["local_available_qty"],
                        "overseas_warehouse_qty": values["overseas_warehouse_qty"],
                        "first_leg_inbound_qty": values["first_leg_inbound_qty"],
                        "total_available_qty": values["total_available_qty"],
                        "sales_group": values["sales_group"],
                        "launch_date": values["launch_date"],
                        "remark": values["remark"],
                    }
            conn.commit()
            self.import_log_service.create_log(batch_id, store_code, store_name, file_name, str(Path(file_path).resolve()), "inventory", inserted_count, updated_count, 0, 0, "success", "")
            message = f"Inventory import completed: inserted {inserted_count}, updated {updated_count}, batch ID: {batch_id}"
            return {"success": True, "batch_id": batch_id, "inserted_count": inserted_count, "updated_count": updated_count, "message": message}
        except Exception as exc:
            conn.rollback()
            try:
                self.import_log_service.create_log(batch_id, store_code, store_name, file_name, str(Path(file_path).resolve()), "inventory", inserted_count, updated_count, 0, 0, "failed", str(exc))
            except Exception:
                pass
            self.logger.exception("Inventory import failed")
            raise
        finally:
            conn.close()

    @serialized_write(lambda self, store_code, store_name, progress_callback=None: f"sync_wfs_inventory_from_api:{store_code}")
    def sync_wfs_inventory_from_api(self, store_code: str, store_name: str, progress_callback=None) -> dict:
        if not store_code or not store_name:
            raise ValueError("Select a specific store before fetching WFS inventory.")
        config = self.api_service.get_store_config(store_code)
        if progress_callback:
            progress_callback({"stage": "prepare", "message": "Connecting to the Walmart WFS inventory API..."})
        batch_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        create_db_backup(f"sync_wfs_inventory_{store_code}")
        api_rows = self.api_service.fetch_wfs_inventory(config, progress_callback=progress_callback)
        normalized_api_rows = []
        sku_set: set[str] = set()
        for api_row in api_rows:
            sku = normalize_sku_token(api_row.get("sku"))
            if not sku:
                continue
            normalized_api_rows.append((sku, api_row))
            sku_set.add(sku)
        conn = get_connection()
        inserted_count = updated_count = 0
        try:
            cursor = conn.cursor()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            existing_rows_by_sku: dict[str, dict] = {}
            sku_master_by_sku: dict[str, dict] = {}
            if sku_set:
                placeholders = ",".join("?" for _ in sku_set)
                cursor.execute(
                    f"SELECT * FROM inventory_wfs WHERE store_code = ? AND sku IN ({placeholders})",
                    (store_code, *sorted(sku_set)),
                )
                existing_rows_by_sku = {
                    normalize_sku_token(row["sku"]): dict(row)
                    for row in cursor.fetchall()
                    if normalize_sku_token(row["sku"])
                }
                cursor.execute(
                    f"SELECT sku, product_name_cn, product_name_en, product_name FROM sku_master WHERE sku IN ({placeholders})",
                    tuple(sorted(sku_set)),
                )
                sku_master_by_sku = {
                    normalize_sku_token(row["sku"]): dict(row)
                    for row in cursor.fetchall()
                    if normalize_sku_token(row["sku"])
                }

            for idx, (sku, api_row) in enumerate(normalized_api_rows, start=1):
                ship_nodes = api_row.get("shipNodes", []) or []
                wfs_node = next((n for n in ship_nodes if self._safe_str((n or {}).get("shipNodeType")) == "WFSFulfilled"), ship_nodes[0] if ship_nodes else {}) or {}
                available_units = self._safe_float(wfs_node.get("availToSellQty"))
                on_hand_qty = self._safe_float(wfs_node.get("onHandQty"))
                unavailable_units = max(0.0, on_hand_qty - available_units)
                first_in_stock_date = self._safe_str(wfs_node.get("firstInStockDate"))
                if progress_callback:
                    progress_callback({"stage": "write_wfs_inventory", "message": f"Writing WFS inventory: {sku}", "current": idx, "total": len(api_rows)})

                existing_row = dict(existing_rows_by_sku.get(sku, {}))
                keep = self._inventory_payload_from_existing(existing_row)
                if not keep["launch_date"] and first_in_stock_date:
                    keep["launch_date"] = first_in_stock_date[:10]
                sku_row = sku_master_by_sku.get(sku)
                product_name = self._safe_str(existing_row.get("product_name_cn", ""))
                if not product_name and sku_row:
                    product_name = self._safe_str(sku_row.get("product_name_cn")) or self._safe_str(sku_row.get("product_name_en")) or self._safe_str(sku_row.get("product_name"))
                item_id = self._safe_str(existing_row.get("item_id", ""))
                wfs_inbound_units = self._resolve_backend_inbound_units(api_row, existing_row, fallback_from_existing=False)
                if wfs_inbound_units <= 0:
                    wfs_inbound_units = self._resolve_backend_inbound_units(wfs_node, existing_row, fallback_from_existing=False)
                if wfs_inbound_units <= 0 and existing_row:
                    wfs_inbound_units = self._deduct_arrived_inbound_units(existing_row, available_units)
                local_qty = keep["local_available_qty"]
                overseas_qty = keep["overseas_warehouse_qty"]
                total_available = available_units + local_qty + overseas_qty
                daily_units = self._safe_float(existing_row.get("daily_units_sold", 0))
                sales_group = self._build_movement_group(daily_units, keep["launch_date"])
                common = (
                    store_name, item_id, product_name, available_units, 0, wfs_inbound_units, wfs_inbound_units,
                    keep["manual_inbound_units"], unavailable_units, local_qty, overseas_qty, keep["first_leg_inbound_qty"],
                    total_available, self._safe_float(existing_row.get("daily_sales", 0)), daily_units,
                    self._safe_float(existing_row.get("days_of_supply", 0)), self._safe_str(existing_row.get("out_of_stock_date", "")),
                    self._safe_float(existing_row.get("sell_through_rate", 0)), sales_group,
                    keep["launch_date"], keep["nearest_arrival_date"], keep["final_arrival_date"],
                    keep["production_cycle_days"], keep["shipping_lead_days"], keep["remark"], now_str,
                )
                if existing_row:
                    cursor.execute(
                        """
                        UPDATE inventory_wfs
                        SET store_name = ?, item_id = ?, product_name_cn = ?, available_units = ?,
                            reserved_units = ?, inbound_units = ?, wfs_inbound_units = ?, manual_inbound_units = ?, unavailable_units = ?,
                            local_available_qty = ?, overseas_warehouse_qty = ?, first_leg_inbound_qty = ?,
                            total_available_qty = ?, daily_sales = ?, daily_units_sold = ?,
                            days_of_supply = ?, out_of_stock_date = ?, sell_through_rate = ?,
                            sales_group = ?, launch_date = ?, nearest_arrival_date = ?, final_arrival_date = ?,
                            production_cycle_days = ?, shipping_lead_days = ?, remark = ?, updated_at = ?
                        WHERE store_code = ? AND sku = ?
                        """,
                        (*common, store_code, sku),
                    )
                    updated_count += 1
                    existing_rows_by_sku[sku] = {
                        **existing_row,
                        "product_name_cn": product_name,
                        "available_units": available_units,
                        "reserved_units": 0,
                        "inbound_units": wfs_inbound_units,
                        "wfs_inbound_units": wfs_inbound_units,
                        "manual_inbound_units": keep["manual_inbound_units"],
                        "unavailable_units": unavailable_units,
                        "local_available_qty": local_qty,
                        "overseas_warehouse_qty": overseas_qty,
                        "first_leg_inbound_qty": keep["first_leg_inbound_qty"],
                        "total_available_qty": total_available,
                        "daily_sales": self._safe_float(existing_row.get("daily_sales", 0)),
                        "daily_units_sold": daily_units,
                        "days_of_supply": self._safe_float(existing_row.get("days_of_supply", 0)),
                        "out_of_stock_date": self._safe_str(existing_row.get("out_of_stock_date", "")),
                        "sell_through_rate": self._safe_float(existing_row.get("sell_through_rate", 0)),
                        "sales_group": sales_group,
                        "launch_date": keep["launch_date"],
                        "nearest_arrival_date": keep["nearest_arrival_date"],
                        "final_arrival_date": keep["final_arrival_date"],
                        "production_cycle_days": keep["production_cycle_days"],
                        "shipping_lead_days": keep["shipping_lead_days"],
                        "remark": keep["remark"],
                    }
                else:
                    cursor.execute(
                        """
                        INSERT INTO inventory_wfs (
                            store_code, store_name, sku, item_id, product_name_cn, available_units,
                            reserved_units, inbound_units, wfs_inbound_units, manual_inbound_units, unavailable_units, local_available_qty,
                            overseas_warehouse_qty, first_leg_inbound_qty, total_available_qty,
                            daily_sales, daily_units_sold, days_of_supply, out_of_stock_date,
                            sell_through_rate, sales_group, launch_date, nearest_arrival_date,
                            final_arrival_date, production_cycle_days, shipping_lead_days, remark, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (store_code, store_name, sku, item_id, product_name, available_units, 0, wfs_inbound_units, wfs_inbound_units, keep["manual_inbound_units"], unavailable_units, local_qty, overseas_qty, keep["first_leg_inbound_qty"], total_available, self._safe_float(existing_row.get("daily_sales", 0)), daily_units, self._safe_float(existing_row.get("days_of_supply", 0)), self._safe_str(existing_row.get("out_of_stock_date", "")), self._safe_float(existing_row.get("sell_through_rate", 0)), sales_group, keep["launch_date"], keep["nearest_arrival_date"], keep["final_arrival_date"], keep["production_cycle_days"], keep["shipping_lead_days"], keep["remark"], now_str),
                    )
                    inserted_count += 1
                    existing_rows_by_sku[sku] = {
                        "store_code": store_code,
                        "store_name": store_name,
                        "sku": sku,
                        "item_id": item_id,
                        "product_name_cn": product_name,
                        "available_units": available_units,
                        "reserved_units": 0,
                        "inbound_units": wfs_inbound_units,
                        "wfs_inbound_units": wfs_inbound_units,
                        "manual_inbound_units": keep["manual_inbound_units"],
                        "unavailable_units": unavailable_units,
                        "local_available_qty": local_qty,
                        "overseas_warehouse_qty": overseas_qty,
                        "first_leg_inbound_qty": keep["first_leg_inbound_qty"],
                        "total_available_qty": total_available,
                        "daily_sales": self._safe_float(existing_row.get("daily_sales", 0)),
                        "daily_units_sold": daily_units,
                        "days_of_supply": self._safe_float(existing_row.get("days_of_supply", 0)),
                        "out_of_stock_date": self._safe_str(existing_row.get("out_of_stock_date", "")),
                        "sell_through_rate": self._safe_float(existing_row.get("sell_through_rate", 0)),
                        "sales_group": sales_group,
                        "launch_date": keep["launch_date"],
                        "nearest_arrival_date": keep["nearest_arrival_date"],
                        "final_arrival_date": keep["final_arrival_date"],
                        "production_cycle_days": keep["production_cycle_days"],
                        "shipping_lead_days": keep["shipping_lead_days"],
                        "remark": keep["remark"],
                    }
            if progress_callback:
                progress_callback({"stage": "commit", "message": "Committing WFS inventory sync results..."})
            conn.commit()
            self.import_log_service.create_log(batch_id, store_code, store_name, "WFS Inventory API", "Walmart Marketplace Inventory API", "inventory_api", inserted_count, updated_count, 0, 0, "success", "")
            message = f"WFS inventory sync completed: API returned {len(api_rows)} rows, inserted {inserted_count}, updated {updated_count}"
            return {"success": True, "batch_id": batch_id, "api_row_count": len(api_rows), "inserted_count": inserted_count, "updated_count": updated_count, "message": message}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _load_sales_metrics(self, cursor, store_code: str = "") -> dict[tuple[str, str], dict]:
        start_30 = (now_EST() - timedelta(days=30)).strftime("%Y-%m-%d")
        start_7 = (now_EST() - timedelta(days=6)).strftime("%Y-%m-%d")
        sql = """
            SELECT oi.store_code, oi.sku, oi.platform_order_id, o.payment_time,
                   COALESCE(oi.quantity, 0) AS quantity,
                   COALESCE(oi.item_amount, 0) AS item_amount
            FROM order_items oi
            INNER JOIN orders o ON oi.store_code = o.store_code AND oi.platform_order_id = o.platform_order_id
            WHERE LOWER(COALESCE(o.order_status, '')) NOT IN ('cancelled', 'canceled')
        """
        params = []
        if store_code:
            sql += " AND oi.store_code = ?"
            params.append(store_code)
        cursor.execute(sql, tuple(params))
        result = {}
        for row in cursor.fetchall():
            est_day = stored_EST_date(row["payment_time"])
            if not est_day or est_day < start_30:
                continue
            key = (self._safe_str(row["store_code"]), normalize_sku_token(row["sku"]))
            metrics = result.setdefault(key, {
                "sales_units_7d": 0.0,
                "sales_amount_7d": 0.0,
                "sales_units_30d": 0.0,
                "sales_amount_30d": 0.0,
                "order_ids_30d": set(),
            })
            quantity = self._safe_float(row["quantity"])
            amount = self._safe_float(row["item_amount"])
            metrics["sales_units_30d"] += quantity
            metrics["sales_amount_30d"] += amount
            order_id = self._safe_str(row["platform_order_id"])
            if order_id:
                metrics["order_ids_30d"].add(order_id)
            if est_day >= start_7:
                metrics["sales_units_7d"] += quantity
                metrics["sales_amount_7d"] += amount
        for key, metrics in list(result.items()):
            units7 = self._safe_float(metrics["sales_units_7d"])
            units30 = self._safe_float(metrics["sales_units_30d"])
            metrics["sales_units_7d"] = round(units7, 2)
            metrics["sales_amount_7d"] = round(self._safe_float(metrics["sales_amount_7d"]), 2)
            metrics["sales_units_30d"] = round(units30, 2)
            metrics["sales_amount_30d"] = round(self._safe_float(metrics["sales_amount_30d"]), 2)
            metrics["daily_units_7d"] = round(units7 / 7, 4)
            metrics["daily_units_30d"] = round(units30 / 30, 4)
            metrics["order_count_30d"] = len(metrics.pop("order_ids_30d", set()))
        return result

    def _load_ad_metrics(self, cursor, store_code: str = "") -> dict[tuple[str, str], dict]:
        start_30 = (now_EST() - timedelta(days=30)).strftime("%Y-%m-%d")
        sql = AdService._deduped_ad_data_cte() + """
            SELECT store_code, sku, report_date, COALESCE(ad_spend, 0) AS ad_spend
            FROM latest_ad_data
            WHERE COALESCE(sku, '') <> ''
        """
        params = []
        if store_code:
            sql += " AND store_code = ?"
            params.append(store_code)
        cursor.execute(sql, tuple(params))
        result = {}
        for row in cursor.fetchall():
            est_day = stored_EST_date(row["report_date"])
            if not est_day or est_day < start_30:
                continue
            key = (self._safe_str(row["store_code"]), normalize_sku_token(row["sku"]))
            metrics = result.setdefault(key, {"ad_spend_30d": 0.0})
            metrics["ad_spend_30d"] += self._safe_float(row["ad_spend"])
        for metrics in result.values():
            metrics["ad_spend_30d"] = round(self._safe_float(metrics["ad_spend_30d"]), 2)
        return result

    def get_inventory_list(
        self,
        store_code: str = "",
        keyword: str = "",
        report_group: str = "",
        replenish_only: bool = False,
        show_all: bool = False,
        risk_filter: str = "",
        movement_filter: str = "",
        high_stock_only: bool = False,
        new_only: bool = False,
        no_movement_only: bool = False,
        high_tacos_only: bool = False,
        low_profit_only: bool = False,
        low_listing_only: bool = False,
        limit: int | None = None,
    ) -> list[dict]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            sql = """
                SELECT iw.store_code, iw.store_name, iw.sku, iw.item_id,
                       COALESCE(NULLIF(iw.product_name_cn, ''), NULLIF(sm.product_name_cn, ''), NULLIF(sm.product_name_en, ''), NULLIF(sm.product_name, ''), '') AS product_name_cn,
                       ROUND(COALESCE(iw.daily_sales, 0), 2) AS daily_sales,
                       ROUND(COALESCE(iw.daily_units_sold, 0), 2) AS daily_units_sold,
                       ROUND(COALESCE(iw.available_units, 0), 2) AS available_units,
                       ROUND(COALESCE(iw.reserved_units, 0), 2) AS reserved_units,
                       ROUND(COALESCE(iw.wfs_inbound_units, iw.inbound_units, 0), 2) AS inbound_units,
                       ROUND(COALESCE(iw.wfs_inbound_units, iw.inbound_units, 0), 2) AS wfs_inbound_units,
                       ROUND(COALESCE(iw.manual_inbound_units, 0), 2) AS manual_inbound_units,
                       ROUND(COALESCE(iw.unavailable_units, 0), 2) AS unavailable_units,
                       ROUND(COALESCE(iw.local_available_qty, 0), 2) AS local_available_qty,
                       ROUND(COALESCE(iw.overseas_warehouse_qty, 0), 2) AS overseas_warehouse_qty,
                       ROUND(COALESCE(iw.first_leg_inbound_qty, 0), 2) AS first_leg_inbound_qty,
                       ROUND(COALESCE(iw.total_available_qty, 0), 2) AS total_available_qty,
                       ROUND(COALESCE(iw.days_of_supply, 0), 2) AS days_of_supply,
                       COALESCE(iw.out_of_stock_date, '') AS out_of_stock_date,
                       ROUND(COALESCE(iw.sell_through_rate, 0), 4) AS sell_through_rate,
                       COALESCE(sm.product_group, '') AS product_group,
                       COALESCE(iw.sales_group, '') AS sales_group,
                       COALESCE(iw.nearest_arrival_date, '') AS nearest_arrival_date,
                       COALESCE(iw.final_arrival_date, '') AS final_arrival_date,
                       ROUND(COALESCE(iw.production_cycle_days, 0), 2) AS production_cycle_days,
                       ROUND(COALESCE(iw.shipping_lead_days, 0), 2) AS shipping_lead_days,
                       COALESCE(iw.launch_date, '') AS launch_date,
                       COALESCE(iw.remark, '') AS remark,
                       COALESCE(iw.updated_at, '') AS updated_at,
                       ROUND(COALESCE(sm.gross_profit_usd, 0), 2) AS unit_profit_usd,
                       ROUND(COALESCE(sm.listing_quality_score, 0), 2) AS listing_quality
                FROM inventory_wfs iw
                LEFT JOIN sku_master sm ON iw.sku = sm.sku
                WHERE 1 = 1
            """
            params = []
            if store_code:
                sql += " AND iw.store_code = ?"
                params.append(store_code)
            if report_group:
                if report_group == self.UNASSIGNED_REPORT_GROUP:
                    sql += " AND TRIM(COALESCE(sm.product_group, '')) = ''"
                else:
                    sql += " AND COALESCE(sm.product_group, '') = ?"
                    params.append(report_group)
            if keyword.strip():
                clause = build_multi_like_clause(
                    ["iw.sku", "iw.item_id", "iw.product_name_cn", "iw.store_name", "sm.product_name_cn", "sm.product_name_en", "sm.product_group"],
                    keyword,
                    params,
                )
                if clause:
                    sql += f" AND {clause}"
            sql += " ORDER BY iw.store_code ASC, iw.sku ASC"
            if limit is not None:
                sql += "\n LIMIT ?"
                params.append(limit)
            cursor.execute(sql, tuple(params))
            rows = [dict(row) for row in cursor.fetchall()]

            sales_metrics = self._load_sales_metrics(cursor, store_code=store_code)
            ad_metrics = self._load_ad_metrics(cursor, store_code=store_code)
            default_sales = {
                "sales_units_7d": 0.0,
                "sales_amount_7d": 0.0,
                "sales_units_30d": 0.0,
                "sales_amount_30d": 0.0,
                "daily_units_7d": 0.0,
                "daily_units_30d": 0.0,
                "order_count_30d": 0,
            }
            for row in rows:
                row["sku"] = normalize_sku_token(row.get("sku"))
                row["item_id"] = self._normalize_identifier(row.get("item_id"))
                row["product_group"] = self._safe_str(row.get("product_group")) or self.UNASSIGNED_REPORT_GROUP
                key = (self._safe_str(row.get("store_code")), row["sku"])
                row.update(sales_metrics.get(key, default_sales))
                ad_spend = self._safe_float(ad_metrics.get(key, {}).get("ad_spend_30d", 0))
                sales_amount_30d = self._safe_float(row.get("sales_amount_30d"))
                row["ad_spend_30d"] = round(ad_spend, 2)
                row["tacos"] = round(ad_spend / sales_amount_30d, 4) if sales_amount_30d > 0 else None
                self._calculate_risk_fields(row)
                row["is_effective_row"] = 1 if self.is_valid_row(row) else 0

            if not show_all:
                rows = [row for row in rows if row.get("is_effective_row")]
            if replenish_only:
                rows = [row for row in rows if self._should_restock(row)]
            if risk_filter:
                rows = [row for row in rows if row.get("risk_level") == risk_filter]
            if movement_filter:
                rows = [row for row in rows if row.get("movement_group") == movement_filter]
            if high_stock_only:
                rows = [row for row in rows if self.is_high_stock(row)]
            if new_only:
                rows = [row for row in rows if row.get("movement_group") == self.MOVEMENT_NEW]
            if no_movement_only:
                rows = [row for row in rows if row.get("movement_group") == self.MOVEMENT_NONE]
            if high_tacos_only:
                rows = [row for row in rows if self._safe_float(row.get("tacos")) >= self.HIGH_TACOS_THRESHOLD]
            if low_profit_only:
                rows = [row for row in rows if self._safe_float(row.get("unit_profit_usd")) <= self.LOW_PROFIT_THRESHOLD]
            if low_listing_only:
                rows = [row for row in rows if 0 < self._safe_float(row.get("listing_quality")) < self.LOW_LISTING_QUALITY_THRESHOLD]

            risk_rank = {self.RISK_HIGH: 0, self.RISK_MEDIUM: 1, self.RISK_LOW: 2, self.RISK_SAFE: 3, self.RISK_NO_MOVEMENT: 4, self.RISK_UNKNOWN: 5}
            rows.sort(key=lambda r: (risk_rank.get(r.get("risk_level"), 9), -self._safe_float(r.get("sales_units_7d")), self._safe_float(r.get("available_days")) if r.get("available_days") is not None else 999999, r.get("sku", "")))
            return rows
        finally:
            conn.close()

    def get_inventory_report_group_options(self, store_code: str = "") -> list[str]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            sql = """
                SELECT DISTINCT COALESCE(sm.product_group, '') AS product_group
                FROM inventory_wfs iw
                LEFT JOIN sku_master sm ON iw.sku = sm.sku
                WHERE TRIM(COALESCE(sm.product_group, '')) <> ''
            """
            params = []
            if store_code:
                sql += " AND iw.store_code = ?"
                params.append(store_code)
            sql += " ORDER BY COALESCE(sm.product_group, '') ASC"
            cursor.execute(sql, tuple(params))
            groups = [self._safe_str(row[0]) for row in cursor.fetchall() if self._safe_str(row[0])]

            unassigned_sql = """
                SELECT 1
                FROM inventory_wfs iw
                LEFT JOIN sku_master sm ON iw.sku = sm.sku
                WHERE TRIM(COALESCE(sm.product_group, '')) = ''
            """
            if store_code:
                unassigned_sql += " AND iw.store_code = ?"
                cursor.execute(unassigned_sql, (store_code,))
            else:
                cursor.execute(unassigned_sql)
            if cursor.fetchone():
                groups.append(self.UNASSIGNED_REPORT_GROUP)
            return groups
        finally:
            conn.close()

    @serialized_write(lambda self, store_code, sku, *args, **kwargs: f"update_inventory_note:{store_code}:{sku}")
    def update_inventory_note(
        self,
        store_code: str,
        sku: str,
        local_available_qty: float,
        manual_inbound_units: float,
        launch_date: str,
        remark: str,
        overseas_warehouse_qty: float = 0,
        first_leg_inbound_qty: float = 0,
        nearest_arrival_date: str = "",
        final_arrival_date: str = "",
        production_cycle_days: float = 0,
        shipping_lead_days: float = 0,
    ) -> dict:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT available_units, wfs_inbound_units, inbound_units FROM inventory_wfs WHERE store_code = ? AND sku = ?", (store_code, sku))
            row = cursor.fetchone()
            if not row:
                raise ValueError("Matching inventory record was not found.")
            available = self._safe_float(row["available_units"])
            wfs_inbound = self._safe_float(row["wfs_inbound_units"] if "wfs_inbound_units" in row.keys() else row["inbound_units"])
            local_qty = self._safe_float(local_available_qty)
            overseas_qty = self._safe_float(overseas_warehouse_qty)
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute(
                """
                UPDATE inventory_wfs
                SET local_available_qty = ?, manual_inbound_units = ?, inbound_units = ?, wfs_inbound_units = ?, overseas_warehouse_qty = ?,
                    first_leg_inbound_qty = ?, total_available_qty = ?,
                    nearest_arrival_date = ?, final_arrival_date = ?,
                    production_cycle_days = ?, shipping_lead_days = ?,
                    launch_date = ?, remark = ?, updated_at = ?
                WHERE store_code = ? AND sku = ?
                """,
                (
                    local_qty,
                    self._safe_float(manual_inbound_units),
                    wfs_inbound,
                    wfs_inbound,
                    overseas_qty,
                    self._safe_float(first_leg_inbound_qty),
                    available + local_qty + overseas_qty,
                    self._safe_str(nearest_arrival_date),
                    self._safe_str(final_arrival_date),
                    self._safe_float(production_cycle_days),
                    self._safe_float(shipping_lead_days),
                    self._safe_str(launch_date),
                    self._safe_str(remark),
                    now_str,
                    store_code,
                    sku,
                ),
            )
            conn.commit()
            return {"success": True, "message": f"Inventory note saved for SKU {sku}"}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @serialized_write(lambda self, sku, product_name_cn: f"update_product_name_cn:{sku}")
    def update_product_name_cn(self, sku: str, product_name_cn: str) -> dict:
        sku = normalize_sku_token(sku)
        product_name_cn = self._safe_str(product_name_cn)
        if not sku:
            raise ValueError("SKU cannot be empty.")
        if not product_name_cn:
            raise ValueError("Localized name cannot be empty.")
        conn = get_connection()
        try:
            cursor = conn.cursor()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute("SELECT id FROM sku_master WHERE sku = ?", (sku,))
            if cursor.fetchone():
                cursor.execute("UPDATE sku_master SET product_name = ?, product_name_cn = ?, updated_at = ? WHERE sku = ?", (product_name_cn, product_name_cn, now_str, sku))
            else:
                cursor.execute(
                    "INSERT INTO sku_master (sku, product_name, product_name_cn, is_active, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (sku, product_name_cn, product_name_cn, 1, now_str, now_str),
                )
            cursor.execute("UPDATE inventory_wfs SET product_name_cn = ?, updated_at = ? WHERE sku = ?", (product_name_cn, now_str, sku))
            conn.commit()
            return {"success": True, "message": f"Localized name saved for SKU {sku}"}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
