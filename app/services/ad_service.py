from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from pathlib import Path

from app.models.db import get_connection, serialized_write
from app.services.operation_audit_service import OperationAuditService
from app.utils.excel_helper import read_table
from app.utils.logger import get_logger
from app.utils.search_helper import matches_any_search_term
from app.utils.sku_helper import normalize_sku_token


class AdService:
    STATUS_NORMAL = "正常"
    STATUS_STOP = "停止投放"
    STATUS_NO_CONVERSION = "有曝光但是没有转化"
    STATUS_NO_AD_DATA = "无广告数据"
    STATUS_UNMATCHED = "未匹配订单SKU"

    def __init__(self) -> None:
        self.logger = get_logger("ad_service")
        self.audit_service = OperationAuditService()

    @staticmethod
    def _now_text() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def _batch_id() -> str:
        return f"AD{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_{uuid.uuid4().hex[:8]}"

    @staticmethod
    def _safe_float(value) -> float:
        try:
            if value in ("", None):
                return 0.0
            text = str(value).strip().replace(",", "")
            if text.lower() in {"nan", "none", "nat"}:
                return 0.0
            return float(text)
        except Exception:
            return 0.0

    @staticmethod
    def _safe_text(value) -> str:
        text = str(value or "").strip()
        if text.lower() in {"nan", "none", "nat"}:
            return ""
        return text

    @staticmethod
    def _normalize_item_id(value) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        if text.endswith(".0"):
            text = text[:-2]
        return text

    @staticmethod
    def _normalize_date_text(value) -> str:
        if value in ("", None):
            return ""
        return str(value).strip()[:10]

    @staticmethod
    def _normalize_header(value: str) -> str:
        return "".join(ch.lower() for ch in str(value or "") if ch.isalnum())

    def _build_column_mapping(self, columns: list[str]) -> dict[str, str]:
        alias_map = {
            "report_date": {"date", "reportdate"},
            "campaign_name": {"campaignname"},
            "campaign_id": {"campaignid"},
            "item_id": {"itemid"},
            "sku": {"skuid", "sku"},
            "ad_spend": {"adspend", "spend"},
            "ad_sales": {"totalattributedsales", "adsales"},
            "ad_orders": {"orders", "adorders"},
            "impressions": {"impressions"},
            "clicks": {"clicks"},
            "ad_type": {"currentbiddingstrategy", "adtype"},
        }
        normalized = {self._normalize_header(col): col for col in columns}
        mapping: dict[str, str] = {}
        for field, aliases in alias_map.items():
            for alias in aliases:
                if alias in normalized:
                    mapping[field] = normalized[alias]
                    break
        return mapping

    @staticmethod
    def _calc_file_hash(file_path: str) -> str:
        md5 = hashlib.md5()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                md5.update(chunk)
        return md5.hexdigest()

    @staticmethod
    def _contains_cancelled(text: str) -> bool:
        value = str(text or "").strip().lower()
        return "取消" in value or "cancelled" in value or "canceled" in value

    @staticmethod
    def _deduped_ad_data_cte(include_keyword_performance: bool = False) -> str:
        source_filter = ""
        if not include_keyword_performance:
            source_filter = "WHERE COALESCE(d.source_file, '') NOT LIKE '%KeywordPerformance%'"
        return """
            WITH ranked_ad_data AS (
                SELECT
                    d.*,
                    ROW_NUMBER() OVER (
                        PARTITION BY
                            d.store_code,
                            d.report_date,
                            COALESCE(d.item_id, ''),
                            COALESCE(d.campaign_id, '')
                        ORDER BY
                            CASE WHEN TRIM(COALESCE(d.sku, '')) <> '' THEN 1 ELSE 0 END DESC,
                            COALESCE(d.created_at, '') DESC,
                            d.id DESC
                    ) AS rn
                FROM ad_data d
                {source_filter}
            ),
            latest_ad_data AS (
                SELECT *
                FROM ranked_ad_data
                WHERE rn = 1
            )
        """.format(source_filter=source_filter)

    @serialized_write(lambda self, file_path, store_code, store_name: f"import_ad_report:{store_code}")
    def import_ad_report(self, file_path: str, store_code: str, store_name: str) -> dict:
        if not store_code or not store_name:
            raise ValueError("Select a store before importing an ad report.")

        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"Ad report not found: {file_path}")

        file_hash = self._calc_file_hash(file_path)
        conn = get_connection()
        try:
            cursor = conn.cursor()
            existing = cursor.execute(
                """
                SELECT batch_id, source_file
                FROM ad_import_batches
                WHERE store_code = ? AND file_hash = ?
                """,
                (store_code, file_hash),
            ).fetchone()
            if existing:
                raise ValueError(
                    f"This ad report has already been imported: {existing['batch_id']} | {existing['source_file']}"
                )
        finally:
            conn.close()

        df = read_table(file_path)
        if df.empty:
            raise ValueError("The ad report is empty and cannot be imported.")

        column_mapping = self._build_column_mapping(list(df.columns))
        if "report_date" not in column_mapping:
            raise ValueError("The ad report is missing the Date column.")
        if "ad_spend" not in column_mapping:
            raise ValueError("The ad report is missing the Ad Spend column.")
        if not any(key in column_mapping for key in ("sku", "item_id")):
            raise ValueError("The ad report is missing SKU Id or Item Id.")

        batch_id = self._batch_id()
        now_text = self._now_text()
        aggregated_rows: dict[tuple[str, str, str, str], dict] = {}
        start_date = ""
        end_date = ""

        for _, row in df.iterrows():
            report_date = self._normalize_date_text(row.get(column_mapping.get("report_date", ""), ""))
            sku = normalize_sku_token(row.get(column_mapping.get("sku", ""), ""))
            item_id = self._normalize_item_id(row.get(column_mapping.get("item_id", ""), ""))
            if not report_date or (not sku and not item_id):
                continue

            ad_spend = self._safe_float(row.get(column_mapping.get("ad_spend", ""), 0))
            ad_sales = self._safe_float(row.get(column_mapping.get("ad_sales", ""), 0))
            ad_orders = self._safe_float(row.get(column_mapping.get("ad_orders", ""), 0))
            impressions = self._safe_float(row.get(column_mapping.get("impressions", ""), 0))
            clicks = self._safe_float(row.get(column_mapping.get("clicks", ""), 0))
            campaign_name = self._safe_text(row.get(column_mapping.get("campaign_name", ""), ""))
            campaign_id = self._safe_text(row.get(column_mapping.get("campaign_id", ""), ""))
            ad_type = self._safe_text(row.get(column_mapping.get("ad_type", ""), ""))
            business_key = (report_date, item_id, sku, campaign_id)
            entry = aggregated_rows.get(business_key)
            if entry is None:
                entry = {
                    "batch_id": batch_id,
                    "store_code": store_code,
                    "store_name": store_name,
                    "report_date": report_date,
                    "sku": sku,
                    "item_id": item_id,
                    "ad_spend": 0.0,
                    "ad_sales": 0.0,
                    "ad_orders": 0.0,
                    "impressions": 0.0,
                    "clicks": 0.0,
                    "campaign_name": campaign_name,
                    "campaign_id": campaign_id,
                    "ad_type": ad_type,
                    "allocation_status": "",
                    "source_file": path.name,
                    "created_at": now_text,
                }
                aggregated_rows[business_key] = entry
            elif not entry["campaign_name"] and campaign_name:
                entry["campaign_name"] = campaign_name
            elif not entry["ad_type"] and ad_type:
                entry["ad_type"] = ad_type

            entry["ad_spend"] += ad_spend
            entry["ad_sales"] += ad_sales
            entry["ad_orders"] += ad_orders
            entry["impressions"] += impressions
            entry["clicks"] += clicks
            if not start_date or report_date < start_date:
                start_date = report_date
            if not end_date or report_date > end_date:
                end_date = report_date

        rows_to_insert = [
            (
                entry["batch_id"],
                entry["store_code"],
                entry["store_name"],
                entry["report_date"],
                entry["sku"],
                entry["item_id"],
                round(entry["ad_spend"], 4),
                round(entry["ad_sales"], 4),
                round(entry["ad_orders"], 4),
                round(entry["impressions"], 4),
                round(entry["clicks"], 4),
                entry["campaign_name"],
                entry["campaign_id"],
                entry["ad_type"],
                entry["allocation_status"],
                entry["source_file"],
                entry["created_at"],
            )
            for entry in aggregated_rows.values()
        ]

        if not rows_to_insert:
            raise ValueError("The ad report does not contain valid rows to import.")

        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO ad_import_batches (
                    batch_id, store_code, store_name, source_file, file_hash,
                    row_count, start_date, end_date, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    store_code,
                    store_name,
                    path.name,
                    file_hash,
                    len(rows_to_insert),
                    start_date,
                    end_date,
                    now_text,
                ),
            )
            cursor.executemany(
                """
                INSERT OR REPLACE INTO ad_data (
                    batch_id, store_code, store_name, report_date, sku, item_id,
                    ad_spend, ad_sales, ad_orders, impressions, clicks,
                    campaign_name, campaign_id, ad_type, allocation_status,
                    source_file, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows_to_insert,
            )
            conn.commit()
        except Exception:
            conn.rollback()
            self.logger.exception("Failed to import ad report")
            raise
        finally:
            conn.close()

        return {
            "success": True,
            "batch_id": batch_id,
            "inserted_count": len(rows_to_insert),
            "start_date": start_date,
            "end_date": end_date,
            "message": (
                f"Ad report import completed: inserted {len(rows_to_insert)} rows, "
                f"batch {batch_id}, range {start_date} to {end_date}"
            ),
        }

    def get_import_batches(self, store_code: str = "") -> list[dict]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            sql = """
                SELECT
                    b.batch_id,
                    b.store_code,
                    b.store_name,
                    b.source_file,
                    b.row_count,
                    b.start_date,
                    b.end_date,
                    b.created_at,
                    COALESCE((
                        SELECT COUNT(1)
                        FROM ad_data d
                        WHERE d.batch_id = b.batch_id
                          AND EXISTS (
                              SELECT 1
                              FROM ad_data newer
                              INNER JOIN ad_import_batches newer_batch
                                  ON newer.batch_id = newer_batch.batch_id
                              WHERE newer.store_code = d.store_code
                                AND newer.report_date = d.report_date
                                AND COALESCE(newer.item_id, '') = COALESCE(d.item_id, '')
                                AND COALESCE(newer.campaign_id, '') = COALESCE(d.campaign_id, '')
                                AND COALESCE(newer_batch.created_at, '') > COALESCE(b.created_at, '')
                          )
                    ), 0) AS replaced_row_count
                FROM ad_import_batches
                b
                WHERE 1 = 1
            """
            params: list = []
            if store_code:
                sql += " AND b.store_code = ?"
                params.append(store_code)
            sql += " ORDER BY b.created_at DESC, b.batch_id DESC"
            rows = [dict(row) for row in cursor.execute(sql, params).fetchall()]
            for row in rows:
                row_count = int(row.get("row_count", 0) or 0)
                replaced_row_count = int(row.get("replaced_row_count", 0) or 0)
                if row_count > 0 and replaced_row_count >= row_count:
                    row["batch_status"] = "Expired Batch"
                    row["batch_is_expired"] = 1
                elif replaced_row_count > 0:
                    row["batch_status"] = "Partially Overlapping Batch"
                    row["batch_is_expired"] = 0
                else:
                    row["batch_status"] = "Active Batch"
                    row["batch_is_expired"] = 0
            return rows
        finally:
            conn.close()

    @serialized_write(lambda self, batch_id: f"delete_import_batch:{batch_id}")
    def delete_import_batch(self, batch_id: str) -> dict:
        if not batch_id:
            raise ValueError("Select an import batch before deleting an ad batch.")

        conn = get_connection()
        try:
            cursor = conn.cursor()
            batch = cursor.execute(
                "SELECT * FROM ad_import_batches WHERE batch_id = ?",
                (batch_id,),
            ).fetchone()
            if not batch:
                raise ValueError(f"Ad import batch not found: {batch_id}")

            row_count = int(
                cursor.execute(
                    "SELECT COUNT(*) AS c FROM ad_data WHERE batch_id = ?",
                    (batch_id,),
                ).fetchone()["c"]
                or 0
            )
            snapshot_id = self.audit_service.create_snapshot(
                module_name="ad_management",
                operation_type="delete_import_batch",
                target_id=batch_id,
                batch_id=batch_id,
                store_code=batch["store_code"],
                payload={"batch": dict(batch), "ad_data_row_count": row_count},
            )

            cursor.execute("DELETE FROM ad_data WHERE batch_id = ?", (batch_id,))
            cursor.execute("DELETE FROM ad_import_batches WHERE batch_id = ?", (batch_id,))
            conn.commit()
        except Exception:
            conn.rollback()
            self.logger.exception("Failed to delete ad import batch")
            raise
        finally:
            conn.close()

        reallocation_result = self.apply_ad_cost_allocation(
            store_code=str(batch["store_code"] or ""),
            start_date=str(batch["start_date"] or ""),
            end_date=str(batch["end_date"] or ""),
        )

        message = (
            f"Ad batch deletion completed: {batch_id}, removed {row_count} raw ad rows. "
            f"Recalculated ad allocation for {batch['store_code']} from {batch['start_date']} to {batch['end_date']}."
        )
        self.audit_service.create_log(
            module_name="ad_management",
            operation_type="delete_import_batch",
            status="success",
            summary=message,
            target_id=batch_id,
            batch_id=batch_id,
            store_code=batch["store_code"],
            detail={"deleted_ad_rows": row_count, "reallocation_message": reallocation_result.get("message", "")},
            rollback_snapshot_id=snapshot_id,
        )
        return {"success": True, "message": message}

    def get_ad_detail_rows(
        self,
        store_code: str = "",
        start_date: str = "",
        end_date: str = "",
        sku_keyword: str = "",
        item_id_keyword: str = "",
        abnormal_only: bool = False,
    ) -> list[dict]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            sql = self._deduped_ad_data_cte() + """
                SELECT
                    d.report_date,
                    d.store_code,
                    MAX(d.store_name) AS store_name,
                    COALESCE(d.sku, '') AS sku,
                    COALESCE(d.item_id, '') AS item_id,
                    COALESCE(MAX(NULLIF(sm.product_name_cn, '')), MAX(NULLIF(inv.product_name_cn, '')), '') AS product_name_cn,
                    ROUND(SUM(COALESCE(d.ad_spend, 0)), 2) AS ad_spend,
                    ROUND(SUM(COALESCE(d.ad_sales, 0)), 2) AS ad_sales,
                    ROUND(SUM(COALESCE(d.ad_orders, 0)), 2) AS ad_orders,
                    ROUND(SUM(COALESCE(d.impressions, 0)), 0) AS impressions,
                    ROUND(SUM(COALESCE(d.clicks, 0)), 0) AS clicks,
                    ROUND(MAX(COALESCE(inv.total_available_qty, 0)), 2) AS inventory_available_qty,
                    ROUND(MAX(COALESCE(inv.wfs_inbound_units, inv.inbound_units, 0)), 2) AS inventory_inbound_units,
                    MAX(COALESCE(d.ad_type, '')) AS ad_type,
                    MAX(COALESCE(d.source_file, '')) AS source_file,
                    MAX(COALESCE(b.created_at, d.created_at, '')) AS batch_created_at,
                    MAX(COALESCE(d.allocation_status, '')) AS allocation_status
                FROM latest_ad_data d
                LEFT JOIN sku_master sm
                    ON d.sku = sm.sku
                LEFT JOIN inventory_wfs inv
                    ON d.store_code = inv.store_code
                   AND (
                        (COALESCE(d.sku, '') <> '' AND d.sku = inv.sku)
                     OR (COALESCE(d.sku, '') = '' AND COALESCE(d.item_id, '') <> '' AND d.item_id = inv.item_id)
                   )
                LEFT JOIN ad_import_batches b
                    ON d.batch_id = b.batch_id
                WHERE 1 = 1
            """
            params: list = []
            if store_code:
                sql += " AND d.store_code = ?"
                params.append(store_code)
            if start_date:
                sql += " AND d.report_date >= ?"
                params.append(start_date)
            if end_date:
                sql += " AND d.report_date <= ?"
                params.append(end_date)
            sql += """
                GROUP BY d.report_date, d.store_code, COALESCE(d.sku, ''), COALESCE(d.item_id, '')
                ORDER BY d.report_date DESC, store_name ASC, sku ASC, item_id ASC
            """
            rows = [dict(row) for row in cursor.execute(sql, params).fetchall()]
        finally:
            conn.close()

        filtered = []
        for row in rows:
            if sku_keyword and not matches_any_search_term(row.get("sku", ""), sku_keyword):
                continue
            if item_id_keyword and not matches_any_search_term(row.get("item_id", ""), item_id_keyword):
                continue
            if abnormal_only and row.get("allocation_status", "") in ("", self.STATUS_NORMAL):
                continue
            filtered.append(row)
        return filtered

    def _get_order_aggregate_rows(self, store_code: str, start_date: str, end_date: str) -> list[dict]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            rows = cursor.execute(
                """
                SELECT
                    o.store_code,
                    MAX(o.store_name) AS store_name,
                    COALESCE(i.sku, '') AS sku,
                    COALESCE(s.product_id, '') AS item_id,
                    COUNT(DISTINCT o.platform_order_id) AS total_order_count,
                    ROUND(SUM(COALESCE(i.quantity, 0)), 2) AS total_units,
                    ROUND(SUM(COALESCE(i.item_amount, 0)), 2) AS total_sales
                FROM orders o
                INNER JOIN order_items i
                    ON o.store_code = i.store_code
                   AND o.platform_order_id = i.platform_order_id
                LEFT JOIN sku_master s
                    ON i.sku = s.sku
                WHERE DATE(COALESCE(o.payment_time, '')) >= ?
                  AND DATE(COALESCE(o.payment_time, '')) <= ?
                  AND (? = '' OR o.store_code = ?)
                  AND NOT (
                      INSTR(COALESCE(o.order_status, ''), '取消') > 0
                      OR LOWER(COALESCE(o.order_status, '')) LIKE '%cancelled%'
                      OR LOWER(COALESCE(o.order_status, '')) LIKE '%canceled%'
                  )
                GROUP BY o.store_code, COALESCE(i.sku, ''), COALESCE(s.product_id, '')
                """,
                (start_date, end_date, store_code, store_code),
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def _get_inventory_lookup(self, store_code: str = "") -> tuple[dict[tuple[str, str], dict], dict[tuple[str, str], dict]]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            rows = cursor.execute(
                """
                SELECT
                    store_code,
                    COALESCE(sku, '') AS sku,
                    COALESCE(item_id, '') AS item_id,
                    ROUND(MAX(COALESCE(total_available_qty, 0)), 2) AS inventory_available_qty,
                    ROUND(MAX(COALESCE(wfs_inbound_units, inbound_units, 0)), 2) AS inventory_inbound_units
                FROM inventory_wfs
                WHERE (? = '' OR store_code = ?)
                GROUP BY store_code, COALESCE(sku, ''), COALESCE(item_id, '')
                """,
                (store_code, store_code),
            ).fetchall()
        finally:
            conn.close()

        by_sku: dict[tuple[str, str], dict] = {}
        by_item: dict[tuple[str, str], dict] = {}
        for row in rows:
            data = dict(row)
            if data.get("sku"):
                by_sku[(data["store_code"], data["sku"])] = data
            if data.get("item_id"):
                by_item[(data["store_code"], data["item_id"])] = data
        return by_sku, by_item

    def _pick_inventory_row(
        self,
        inventory_by_sku: dict[tuple[str, str], dict],
        inventory_by_item: dict[tuple[str, str], dict],
        store_code: str,
        sku: str,
        item_id: str,
    ) -> dict:
        if sku and (store_code, sku) in inventory_by_sku:
            return inventory_by_sku[(store_code, sku)]
        if item_id and (store_code, item_id) in inventory_by_item:
            return inventory_by_item[(store_code, item_id)]
        return {}

    def _build_decision_fields(self, row: dict) -> dict:
        ad_spend = self._safe_float(row.get("total_ad_spend"))
        total_sales = self._safe_float(row.get("total_sales"))
        total_orders = int(self._safe_float(row.get("total_order_count")))
        matched_by = self._safe_text(row.get("matched_by", "")).lower()
        tacos = self._safe_float(row.get("tacos"))
        ad_dependency = self._safe_float(row.get("ad_dependency"))

        status_flag = self.STATUS_NORMAL
        suggestion = "继续观察"
        action_detail = "数据整体正常，继续观察广告表现与订单转化。"

        if ad_spend > 0 and total_orders == 0:
            if ad_spend > 1:
                status_flag = self.STATUS_STOP
                suggestion = "建议停投"
                action_detail = "广告已有明显花费但没有订单转化，建议暂停投放，优先检查Listing、价格、评价和库存。"
            else:
                status_flag = self.STATUS_NO_CONVERSION
                suggestion = "继续观察"
                action_detail = "已有曝光或点击，但当前尚未形成转化，建议先低预算观察并优化主图、标题和关键词。"
            if not matched_by:
                action_detail += " 当前未匹配到订单SKU，请先核对 Item ID / SKU 映射。"
        elif ad_spend == 0 and total_orders > 0:
            status_flag = self.STATUS_NO_AD_DATA
            suggestion = "自然单维护"
            action_detail = "当前订单主要来自自然流量，无广告花费，建议保持自然单表现并评估是否需要补投广告。"
        elif ad_spend > 0 and not matched_by:
            status_flag = self.STATUS_UNMATCHED
            suggestion = "先补匹配"
            action_detail = "广告已有花费，但当前未能匹配到订单SKU，请优先核对 SKU / Item ID 映射关系。"
        elif tacos >= 0.25 and total_sales > 0:
            suggestion = "建议降预算"
            action_detail = "当前 TACOS 偏高，建议降低预算或收缩低效广告组，优先保留转化稳定的SKU。"
        elif row.get("total_ad_orders", 0) and ad_dependency >= 0.5:
            suggestion = "继续投放"
            action_detail = "广告带单占比较高，说明广告对该SKU成交贡献明显，可继续投放并优化效率。"
        else:
            suggestion = "稳定投放"
            action_detail = "广告与订单表现相对平稳，建议保持当前投放强度并持续观察。"

        return {
            "status_flag": status_flag,
            "suggestion": suggestion,
            "action_detail": action_detail,
        }

    def get_ad_summary_rows(
        self,
        store_code: str = "",
        start_date: str = "",
        end_date: str = "",
        sku_keyword: str = "",
        item_id_keyword: str = "",
        abnormal_only: bool = False,
    ) -> list[dict]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            sql = self._deduped_ad_data_cte() + """
                SELECT
                    latest_ad_data.store_code AS store_code,
                    MAX(latest_ad_data.store_name) AS store_name,
                    COALESCE(latest_ad_data.sku, '') AS sku,
                    COALESCE(latest_ad_data.item_id, '') AS item_id,
                    COALESCE(MAX(NULLIF(sm.product_name_cn, '')), MAX(NULLIF(inv.product_name_cn, '')), '') AS product_name_cn,
                    ROUND(SUM(COALESCE(latest_ad_data.ad_spend, 0)), 2) AS total_ad_spend,
                    ROUND(SUM(COALESCE(latest_ad_data.ad_sales, 0)), 2) AS total_ad_sales,
                    ROUND(SUM(COALESCE(latest_ad_data.ad_orders, 0)), 2) AS total_ad_orders,
                    ROUND(MAX(COALESCE(inv.total_available_qty, 0)), 2) AS inventory_available_qty,
                    ROUND(MAX(COALESCE(inv.wfs_inbound_units, inv.inbound_units, 0)), 2) AS inventory_inbound_units
                FROM latest_ad_data
                LEFT JOIN sku_master sm
                    ON latest_ad_data.sku = sm.sku
                LEFT JOIN inventory_wfs inv
                    ON latest_ad_data.store_code = inv.store_code
                   AND (
                        (COALESCE(latest_ad_data.sku, '') <> '' AND latest_ad_data.sku = inv.sku)
                     OR (COALESCE(latest_ad_data.sku, '') = '' AND COALESCE(latest_ad_data.item_id, '') <> '' AND latest_ad_data.item_id = inv.item_id)
                   )
                WHERE 1 = 1
            """
            params: list = []
            if store_code:
                sql += " AND latest_ad_data.store_code = ?"
                params.append(store_code)
            if start_date:
                sql += " AND latest_ad_data.report_date >= ?"
                params.append(start_date)
            if end_date:
                sql += " AND latest_ad_data.report_date <= ?"
                params.append(end_date)
            sql += """
                 GROUP BY latest_ad_data.store_code, COALESCE(latest_ad_data.sku, ''), COALESCE(latest_ad_data.item_id, '')
                 ORDER BY total_ad_spend DESC, total_ad_sales DESC, sku ASC, item_id ASC
             """
            ad_rows = [dict(row) for row in cursor.execute(sql, params).fetchall()]
        finally:
            conn.close()

        order_rows = self._get_order_aggregate_rows(store_code, start_date, end_date)
        inventory_by_sku, inventory_by_item = self._get_inventory_lookup(store_code)
        order_by_item: dict[tuple[str, str], dict] = {}
        order_by_sku: dict[tuple[str, str], dict] = {}
        for row in order_rows:
            if row.get("item_id"):
                order_by_item[(row["store_code"], row["item_id"])] = row
            if row.get("sku"):
                order_by_sku[(row["store_code"], row["sku"])] = row

        summary_rows: list[dict] = []
        matched_order_keys: set[tuple[str, str, str]] = set()
        for ad_row in ad_rows:
            summary_row = {
                "store_code": ad_row["store_code"],
                "store_name": ad_row["store_name"],
                "sku": ad_row.get("sku", "") or "",
                "item_id": ad_row.get("item_id", "") or "",
                "product_name_cn": ad_row.get("product_name_cn", "") or "",
                "total_ad_spend": self._safe_float(ad_row.get("total_ad_spend")),
                "total_ad_sales": self._safe_float(ad_row.get("total_ad_sales")),
                "total_ad_orders": self._safe_float(ad_row.get("total_ad_orders")),
                "inventory_available_qty": self._safe_float(ad_row.get("inventory_available_qty")),
                "inventory_inbound_units": self._safe_float(ad_row.get("inventory_inbound_units")),
                "total_order_count": 0,
                "total_units": 0.0,
                "total_sales": 0.0,
                "ad_cost_per_order": 0.0,
                "tacos": 0.0,
                "ad_dependency": 0.0,
                "matched_by": "",
            }
            inventory_row = self._pick_inventory_row(
                inventory_by_sku,
                inventory_by_item,
                summary_row["store_code"],
                summary_row["sku"],
                summary_row["item_id"],
            )
            if inventory_row:
                summary_row["inventory_available_qty"] = self._safe_float(
                    inventory_row.get("inventory_available_qty")
                )
                summary_row["inventory_inbound_units"] = self._safe_float(
                    inventory_row.get("inventory_inbound_units")
                )
            matched_order = None
            if summary_row["item_id"] and (summary_row["store_code"], summary_row["item_id"]) in order_by_item:
                matched_order = order_by_item[(summary_row["store_code"], summary_row["item_id"])]
                summary_row["matched_by"] = "item_id"
            elif summary_row["sku"] and (summary_row["store_code"], summary_row["sku"]) in order_by_sku:
                matched_order = order_by_sku[(summary_row["store_code"], summary_row["sku"])]
                summary_row["matched_by"] = "sku"

            if matched_order:
                summary_row["total_order_count"] = int(matched_order.get("total_order_count", 0) or 0)
                summary_row["total_units"] = self._safe_float(matched_order.get("total_units"))
                summary_row["total_sales"] = self._safe_float(matched_order.get("total_sales"))
                matched_order_keys.add(
                    (
                        matched_order["store_code"],
                        matched_order.get("sku", "") or "",
                        matched_order.get("item_id", "") or "",
                    )
                )

            if summary_row["total_order_count"] > 0:
                summary_row["ad_cost_per_order"] = round(
                    summary_row["total_ad_spend"] / summary_row["total_order_count"], 4
                )
            if summary_row["total_sales"] > 0:
                summary_row["tacos"] = round(summary_row["total_ad_spend"] / summary_row["total_sales"], 4)
                summary_row["ad_dependency"] = round(
                    summary_row["total_ad_sales"] / summary_row["total_sales"], 4
                )

            summary_row.update(self._build_decision_fields(summary_row))
            summary_rows.append(summary_row)

        for order_row in order_rows:
            order_key = (
                order_row["store_code"],
                order_row.get("sku", "") or "",
                order_row.get("item_id", "") or "",
            )
            if order_key in matched_order_keys:
                continue
            inventory_row = self._pick_inventory_row(
                inventory_by_sku,
                inventory_by_item,
                order_row["store_code"],
                order_row.get("sku", "") or "",
                order_row.get("item_id", "") or "",
            )
            summary_row = {
                "store_code": order_row["store_code"],
                "store_name": order_row["store_name"],
                "sku": order_row.get("sku", "") or "",
                "item_id": order_row.get("item_id", "") or "",
                "total_ad_spend": 0.0,
                "total_ad_sales": 0.0,
                "total_ad_orders": 0.0,
                "inventory_available_qty": self._safe_float(inventory_row.get("inventory_available_qty")),
                "inventory_inbound_units": self._safe_float(inventory_row.get("inventory_inbound_units")),
                "total_order_count": int(order_row.get("total_order_count", 0) or 0),
                "total_units": self._safe_float(order_row.get("total_units")),
                "total_sales": self._safe_float(order_row.get("total_sales")),
                "ad_cost_per_order": 0.0,
                "tacos": 0.0,
                "ad_dependency": 0.0,
                "matched_by": "natural_order",
            }
            summary_row.update(self._build_decision_fields(summary_row))
            summary_rows.append(summary_row)

        filtered: list[dict] = []
        for row in summary_rows:
            if sku_keyword and not matches_any_search_term(row.get("sku", ""), sku_keyword):
                continue
            if item_id_keyword and not matches_any_search_term(row.get("item_id", ""), item_id_keyword):
                continue
            if abnormal_only and row.get("status_flag") in ("", self.STATUS_NORMAL):
                continue
            filtered.append(row)

        filtered.sort(
            key=lambda item: (
                -self._safe_float(item.get("total_ad_spend")),
                -self._safe_float(item.get("total_sales")),
                item.get("store_code", ""),
                item.get("sku", ""),
                item.get("item_id", ""),
            )
        )
        return filtered

    @serialized_write(lambda self, store_code="", start_date="", end_date="", sku_keyword="", item_id_keyword="", abnormal_only=False: f"apply_ad_cost_allocation:{store_code or 'all'}")
    def apply_ad_cost_allocation(
        self,
        store_code: str,
        start_date: str,
        end_date: str,
        sku_keyword: str = "",
        item_id_keyword: str = "",
    ) -> dict:
        if not store_code:
            raise ValueError("Select a store before running ad cost allocation.")
        if not start_date or not end_date:
            raise ValueError("Select both start date and end date before running ad cost allocation.")

        summary_rows = self.get_ad_summary_rows(
            store_code=store_code,
            start_date=start_date,
            end_date=end_date,
            sku_keyword=sku_keyword,
            item_id_keyword=item_id_keyword,
            abnormal_only=False,
        )
        risk_rows = [
            row for row in summary_rows
            if row.get("status_flag") in {self.STATUS_STOP, self.STATUS_NO_CONVERSION, self.STATUS_UNMATCHED}
        ]
        natural_rows = [row for row in summary_rows if row.get("status_flag") == self.STATUS_NO_AD_DATA]
        allocation_rows = [
            row for row in summary_rows
            if int(row.get("total_order_count", 0) or 0) > 0 and row.get("matched_by") in {"item_id", "sku"}
        ]

        allocation_batch_id = f"ALLOC_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        conn = get_connection()
        try:
            cursor = conn.cursor()
            item_rows = cursor.execute(
                """
                SELECT
                    i.id,
                    i.store_code,
                    i.platform_order_id,
                    COALESCE(i.sku, '') AS sku,
                    COALESCE(s.product_id, '') AS item_id,
                    COALESCE(i.ad_cost, 0) AS ad_cost,
                    COALESCE(i.ad_batch_id, '') AS ad_batch_id,
                    COALESCE(i.real_profit, 0) AS real_profit,
                    COALESCE(i.real_margin, 0) AS real_margin
                FROM order_items i
                INNER JOIN orders o
                    ON i.store_code = o.store_code
                   AND i.platform_order_id = o.platform_order_id
                LEFT JOIN sku_master s
                    ON i.sku = s.sku
                WHERE i.store_code = ?
                  AND DATE(COALESCE(o.payment_time, '')) >= ?
                  AND DATE(COALESCE(o.payment_time, '')) <= ?
                  AND NOT (
                      INSTR(COALESCE(o.order_status, ''), '取消') > 0
                      OR LOWER(COALESCE(o.order_status, '')) LIKE '%cancelled%'
                      OR LOWER(COALESCE(o.order_status, '')) LIKE '%canceled%'
                  )
                """,
                (store_code, start_date, end_date),
            ).fetchall()
            item_rows = [dict(row) for row in item_rows]

            filtered_item_rows = []
            for row in item_rows:
                if sku_keyword and not matches_any_search_term(row.get("sku", ""), sku_keyword):
                    continue
                if item_id_keyword and not matches_any_search_term(row.get("item_id", ""), item_id_keyword):
                    continue
                filtered_item_rows.append(row)

            snapshot_id = self.audit_service.create_snapshot(
                module_name="ad_management",
                operation_type="apply_ad_cost_allocation",
                batch_id=allocation_batch_id,
                store_code=store_code,
                payload={
                    "start_date": start_date,
                    "end_date": end_date,
                    "order_item_ad_fields_before": [
                        {"id": row["id"], "ad_cost": self._safe_float(row.get("ad_cost")), "ad_batch_id": row.get("ad_batch_id", "")}
                        for row in filtered_item_rows
                    ],
                },
            )

            for row in filtered_item_rows:
                cursor.execute(
                    "UPDATE order_items SET ad_cost = 0, ad_batch_id = ? WHERE id = ?",
                    (allocation_batch_id, row["id"]),
                )

            allocation_by_item: dict[tuple[str, str], float] = {}
            allocation_by_sku: dict[tuple[str, str], float] = {}
            for row in allocation_rows:
                per_order = self._safe_float(row.get("ad_cost_per_order"))
                if row.get("matched_by") == "item_id" and row.get("item_id"):
                    allocation_by_item[(store_code, row["item_id"])] = per_order
                elif row.get("matched_by") == "sku" and row.get("sku"):
                    allocation_by_sku[(store_code, row["sku"])] = per_order

            affected_line_count = 0
            for row in filtered_item_rows:
                ad_cost = None
                if row.get("item_id") and (store_code, row["item_id"]) in allocation_by_item:
                    ad_cost = allocation_by_item[(store_code, row["item_id"])]
                elif row.get("sku") and (store_code, row["sku"]) in allocation_by_sku:
                    ad_cost = allocation_by_sku[(store_code, row["sku"])]
                if ad_cost is None:
                    continue
                cursor.execute(
                    "UPDATE order_items SET ad_cost = ?, ad_batch_id = ? WHERE id = ?",
                    (round(ad_cost, 4), allocation_batch_id, row["id"]),
                )
                affected_line_count += 1

            for row in filtered_item_rows:
                cursor.execute(
                    """
                    UPDATE order_items
                    SET real_profit = CASE
                            WHEN (
                                COALESCE(quantity, 0) * (
                                    CASE
                                        WHEN LOWER(REPLACE(COALESCE((SELECT order_type FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), ''), ' ', '')) = 'sellerfulfilled'
                                        THEN MAX(
                                            COALESCE((SELECT total_cost_usd FROM sku_master WHERE sku = order_items.sku), 0)
                                            - COALESCE((SELECT wfs_fee_usd FROM sku_master WHERE sku = order_items.sku), 0),
                                            0
                                        )
                                        ELSE COALESCE((SELECT total_cost_usd FROM sku_master WHERE sku = order_items.sku), 0)
                                    END
                                )
                                + CASE
                                    WHEN LOWER(REPLACE(COALESCE((SELECT order_type FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), ''), ' ', '')) = 'sellerfulfilled'
                                     AND COALESCE((SELECT seller_tail_shipping_usd FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0) > 0
                                     AND COALESCE((SELECT order_total_amount FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0) <> 0
                                    THEN
                                        COALESCE((SELECT seller_tail_shipping_usd FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0)
                                        * COALESCE(item_amount, 0)
                                        / COALESCE((SELECT order_total_amount FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0)
                                    WHEN LOWER(REPLACE(COALESCE((SELECT order_type FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), ''), ' ', '')) = 'sellerfulfilled'
                                    THEN
                                        COALESCE(quantity, 0) * COALESCE((SELECT seller_tail_shipping_usd FROM sku_master WHERE sku = order_items.sku), 0)
                                    ELSE 0
                                END
                            ) > 0
                            THEN ROUND(
                                COALESCE(item_amount, 0)
                                - (
                                    COALESCE(quantity, 0) * (
                                        CASE
                                            WHEN LOWER(REPLACE(COALESCE((SELECT order_type FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), ''), ' ', '')) = 'sellerfulfilled'
                                            THEN MAX(
                                                COALESCE((SELECT total_cost_usd FROM sku_master WHERE sku = order_items.sku), 0)
                                                - COALESCE((SELECT wfs_fee_usd FROM sku_master WHERE sku = order_items.sku), 0),
                                                0
                                            )
                                            ELSE COALESCE((SELECT total_cost_usd FROM sku_master WHERE sku = order_items.sku), 0)
                                        END
                                    )
                                    + CASE
                                        WHEN LOWER(REPLACE(COALESCE((SELECT order_type FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), ''), ' ', '')) = 'sellerfulfilled'
                                         AND COALESCE((SELECT seller_tail_shipping_usd FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0) > 0
                                         AND COALESCE((SELECT order_total_amount FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0) <> 0
                                        THEN
                                            COALESCE((SELECT seller_tail_shipping_usd FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0)
                                            * COALESCE(item_amount, 0)
                                            / COALESCE((SELECT order_total_amount FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0)
                                        WHEN LOWER(REPLACE(COALESCE((SELECT order_type FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), ''), ' ', '')) = 'sellerfulfilled'
                                        THEN
                                            COALESCE(quantity, 0) * COALESCE((SELECT seller_tail_shipping_usd FROM sku_master WHERE sku = order_items.sku), 0)
                                        ELSE 0
                                    END
                                )
                                - COALESCE(ad_cost, 0),
                                4
                            )
                            ELSE 0
                        END,
                        real_margin = CASE
                            WHEN COALESCE(item_amount, 0) <> 0
                             AND (
                                COALESCE(quantity, 0) * (
                                    CASE
                                        WHEN LOWER(REPLACE(COALESCE((SELECT order_type FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), ''), ' ', '')) = 'sellerfulfilled'
                                        THEN MAX(
                                            COALESCE((SELECT total_cost_usd FROM sku_master WHERE sku = order_items.sku), 0)
                                            - COALESCE((SELECT wfs_fee_usd FROM sku_master WHERE sku = order_items.sku), 0),
                                            0
                                        )
                                        ELSE COALESCE((SELECT total_cost_usd FROM sku_master WHERE sku = order_items.sku), 0)
                                    END
                                )
                                + CASE
                                    WHEN LOWER(REPLACE(COALESCE((SELECT order_type FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), ''), ' ', '')) = 'sellerfulfilled'
                                     AND COALESCE((SELECT seller_tail_shipping_usd FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0) > 0
                                     AND COALESCE((SELECT order_total_amount FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0) <> 0
                                    THEN
                                        COALESCE((SELECT seller_tail_shipping_usd FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0)
                                        * COALESCE(item_amount, 0)
                                        / COALESCE((SELECT order_total_amount FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0)
                                    WHEN LOWER(REPLACE(COALESCE((SELECT order_type FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), ''), ' ', '')) = 'sellerfulfilled'
                                    THEN
                                        COALESCE(quantity, 0) * COALESCE((SELECT seller_tail_shipping_usd FROM sku_master WHERE sku = order_items.sku), 0)
                                    ELSE 0
                                END
                             ) > 0
                            THEN ROUND(
                                (
                                    COALESCE(item_amount, 0)
                                    - (
                                        COALESCE(quantity, 0) * (
                                            CASE
                                                WHEN LOWER(REPLACE(COALESCE((SELECT order_type FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), ''), ' ', '')) = 'sellerfulfilled'
                                                THEN MAX(
                                                    COALESCE((SELECT total_cost_usd FROM sku_master WHERE sku = order_items.sku), 0)
                                                    - COALESCE((SELECT wfs_fee_usd FROM sku_master WHERE sku = order_items.sku), 0),
                                                    0
                                                )
                                                ELSE COALESCE((SELECT total_cost_usd FROM sku_master WHERE sku = order_items.sku), 0)
                                            END
                                        )
                                        + CASE
                                            WHEN LOWER(REPLACE(COALESCE((SELECT order_type FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), ''), ' ', '')) = 'sellerfulfilled'
                                             AND COALESCE((SELECT seller_tail_shipping_usd FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0) > 0
                                             AND COALESCE((SELECT order_total_amount FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0) <> 0
                                            THEN
                                                COALESCE((SELECT seller_tail_shipping_usd FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0)
                                                * COALESCE(item_amount, 0)
                                                / COALESCE((SELECT order_total_amount FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), 0)
                                            WHEN LOWER(REPLACE(COALESCE((SELECT order_type FROM orders WHERE store_code = order_items.store_code AND platform_order_id = order_items.platform_order_id LIMIT 1), ''), ' ', '')) = 'sellerfulfilled'
                                            THEN
                                                COALESCE(quantity, 0) * COALESCE((SELECT seller_tail_shipping_usd FROM sku_master WHERE sku = order_items.sku), 0)
                                            ELSE 0
                                        END
                                    )
                                    - COALESCE(ad_cost, 0)
                                ) / COALESCE(item_amount, 0),
                                4
                            )
                            ELSE 0
                        END
                    WHERE id = ?
                    """,
                    (row["id"],),
                )

            for row in summary_rows:
                status_flag = row.get("status_flag", self.STATUS_NORMAL)
                if row.get("item_id"):
                    cursor.execute(
                        """
                        UPDATE ad_data
                        SET allocation_status = ?
                        WHERE store_code = ?
                          AND report_date >= ?
                          AND report_date <= ?
                          AND COALESCE(item_id, '') = ?
                        """,
                        (status_flag, store_code, start_date, end_date, row["item_id"]),
                    )
                elif row.get("sku"):
                    cursor.execute(
                        """
                        UPDATE ad_data
                        SET allocation_status = ?
                        WHERE store_code = ?
                          AND report_date >= ?
                          AND report_date <= ?
                          AND COALESCE(sku, '') = ?
                        """,
                        (status_flag, store_code, start_date, end_date, row["sku"]),
                    )

            conn.commit()
        except Exception:
            conn.rollback()
            self.logger.exception("Ad cost allocation failed")
            raise
        finally:
            conn.close()

        focus_skus = sorted(risk_rows, key=lambda item: self._safe_float(item.get("total_ad_spend")), reverse=True)[:5]
        message = (
            f"Ad cost allocation completed: matched {len(allocation_rows)} SKUs, "
            f"risk flagged {len(risk_rows)} SKUs, "
            f"organic-only {len(natural_rows)} SKUs, "
            f"updated {affected_line_count} order item rows"
        )
        self.audit_service.create_log(
            module_name="ad_management",
            operation_type="apply_ad_cost_allocation",
            status="success",
            summary=message,
            batch_id=allocation_batch_id,
            store_code=store_code,
            detail={
                "start_date": start_date,
                "end_date": end_date,
                "matched_sku_count": len(allocation_rows),
                "risk_abnormal_sku_count": len(risk_rows),
                "natural_order_sku_count": len(natural_rows),
                "affected_line_count": affected_line_count,
            },
            rollback_snapshot_id=snapshot_id,
        )
        return {
            "success": True,
            "batch_id": allocation_batch_id,
            "matched_sku_count": len(allocation_rows),
            "risk_abnormal_sku_count": len(risk_rows),
            "natural_order_sku_count": len(natural_rows),
            "affected_line_count": affected_line_count,
            "focus_skus": focus_skus,
            "message": message,
        }
