from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from app.database.migrate_replenishment_config import DEFAULT_CONFIG_ROWS
from app.models.db import get_connection, get_readonly_connection
from app.utils.logger import get_logger


@dataclass
class ReplenishmentConfig:
    values: dict[str, dict[str, str]]

    def get(self, config_type: str, config_key: str, default: str = "") -> str:
        return self.values.get(config_type, {}).get(config_key, default)

    def get_float(self, config_type: str, config_key: str, default: float = 0.0) -> float:
        try:
            return float(self.get(config_type, config_key, str(default)))
        except Exception:
            return default

    def get_bool(self, config_type: str, config_key: str, default: bool = False) -> bool:
        return str(self.get(config_type, config_key, "1" if default else "0")).strip().lower() in {"1", "true", "yes", "y"}


class ReplenishmentService:
    logger = get_logger("replenishment_service")
    PLAN_COLUMNS = [
        "store",
        "brand",
        "report_group",
        "sku",
        "product_name",
        "variant_group_id",
        "strict_mode",
        "strict_replenishment_mode",
        "replenishment_mode",
        "relaxed_mode",
        "mode_changed_flag",
        "mode_change_reason",
        "manual_clearance_flag",
        "manual_discontinued_flag",
        "do_not_replenish_flag",
        "system_discontinued_suspected_flag",
        "clearance_candidate_flag",
        "manual_review_required",
        "protect_sales_eligible_flag",
        "protect_sales_block_reasons",
        "data_quality_flags",
        "gross_margin_available_flag",
        "refund_data_available_flag",
        "ad_data_available_flag",
        "sales_quality_score",
        "profit_quality_score",
        "refund_quality_score",
        "ad_quality_score",
        "final_protect_score",
        "policy_target_coverage_days",
        "service_level_note",
        "stockout_allowed_flag",
        "lifecycle_tag",
        "risk_tags",
        "last_7d_units",
        "last_14d_units",
        "last_40d_units",
        "last_7d_gmv",
        "last_14d_gmv",
        "last_40d_gmv",
        "stockout_days",
        "healthy_daily_sales",
        "lost_sales_qty",
        "lost_gmv",
        "adjusted_40d_units",
        "base_daily_sales",
        "seasonality_factor",
        "ad_factor",
        "refund_factor",
        "final_daily_sales",
        "lead_time_days",
        "shipment_interval_days",
        "safety_stock_days",
        "wfs_available_qty",
        "wfs_inbound_qty",
        "created_shipment_qty",
        "overseas_warehouse_qty",
        "domestic_available_qty",
        "wfs_available_coverage_days",
        "total_coverage_days",
        "target_coverage_days",
        "projected_stockout_date",
        "projected_stockout_before_next_arrival",
        "target_inventory_qty",
        "theoretical_ship_qty",
        "executable_ship_qty",
        "supply_gap_qty",
        "carton_qty",
        "rounded_ship_qty",
        "refund_rate",
        "ad_sales_ratio",
        "acos",
        "tacos",
        "gross_margin_rate",
        "suggested_action",
        "risk_reason",
        "approval_status",
        "manual_note",
    ]
    MONEY_FIELDS = {"last_7d_gmv", "last_14d_gmv", "last_40d_gmv", "lost_gmv"}
    PERCENT_FIELDS = {"refund_rate", "ad_sales_ratio", "acos", "tacos", "gross_margin_rate"}
    SHIPMENT_KEYWORDS = ("发货计划", "shipment", "shipping", "wfs")

    def ensure_schema(self) -> None:
        self.logger.info("migration skipped during build_plan")

    def _default_config(self) -> ReplenishmentConfig:
        values: dict[str, dict[str, str]] = defaultdict(dict)
        for config_type, config_key, config_value, _remark in DEFAULT_CONFIG_ROWS:
            values[str(config_type)][str(config_key)] = str(config_value)
        return ReplenishmentConfig(dict(values))

    @staticmethod
    def _safe_str(value: Any) -> str:
        if value is None:
            return ""
        text = str(value).strip()
        return "" if text.lower() in {"nan", "nat", "none"} else text

    @staticmethod
    def _safe_float(value: Any) -> float:
        try:
            if value in ("", None):
                return 0.0
            text = str(value).strip().replace(",", "").replace("$", "").replace("%", "")
            return float(text) if text else 0.0
        except Exception:
            return 0.0

    @classmethod
    def _safe_int(cls, value: Any) -> int:
        return int(round(cls._safe_float(value)))

    @staticmethod
    def _parse_date(value: str | date | datetime | None, default: date | None = None) -> date:
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        text = str(value or "").strip()
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
            try:
                return datetime.strptime(text[:10], fmt).date()
            except Exception:
                continue
        return default or date.today()

    @staticmethod
    def _date_text(value: date) -> str:
        return value.strftime("%Y-%m-%d")

    @staticmethod
    def _key(store_code: str, sku: str) -> tuple[str, str]:
        return (str(store_code or "").strip(), str(sku or "").strip())

    def load_config(self) -> ReplenishmentConfig:
        conn = get_readonly_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT COUNT(*) AS table_count
                FROM sqlite_master
                WHERE type = 'table' AND name = 'replenishment_config'
                """
            )
            table_exists = self._safe_int(cursor.fetchone()["table_count"]) > 0
            self.logger.info("config table exists: %s", table_exists)
            if not table_exists:
                self.logger.warning("replenishment_config missing, using in-memory defaults")
                return self._default_config()
            cursor.execute(
                """
                SELECT config_type, config_key, config_value
                FROM replenishment_config
                ORDER BY config_type, config_key
                """
            )
            values: dict[str, dict[str, str]] = defaultdict(dict)
            rows = cursor.fetchall()
            self.logger.info("config rows count: %s", len(rows))
            for row in rows:
                values[str(row["config_type"])][str(row["config_key"])] = str(row["config_value"])
            return ReplenishmentConfig(dict(values))
        finally:
            conn.close()

    def get_filter_options(self) -> dict[str, list[str]]:
        conn = get_readonly_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT DISTINCT COALESCE(product_group, '') AS report_group
                FROM sku_master
                WHERE COALESCE(TRIM(product_group), '') <> ''
                ORDER BY product_group
                """
            )
            report_groups = [str(row["report_group"]) for row in cursor.fetchall()]
            cursor.execute(
                """
                SELECT DISTINCT config_value AS brand
                FROM replenishment_config
                WHERE config_type = 'brand_map'
                  AND COALESCE(TRIM(config_value), '') <> ''
                ORDER BY config_value
                """
            )
            brands = [str(row["brand"]) for row in cursor.fetchall()]
            return {"report_groups": report_groups, "brands": brands}
        finally:
            conn.close()

    def build_plan(
        self,
        start_date: str | date | None = None,
        end_date: str | date | None = None,
        store_code: str = "",
        brand: str = "",
        report_group: str = "",
        replenishment_cycle_days: int | None = None,
    ) -> dict[str, Any]:
        self.logger.info("build_plan readonly mode enabled")
        self.logger.info("migration skipped during build_plan")
        config = self.load_config()
        end_day = self._parse_date(end_date, date.today())
        start_day = self._parse_date(start_date, end_day - timedelta(days=39))
        if start_day > end_day:
            start_day, end_day = end_day, start_day
        cycle_days = int(replenishment_cycle_days or config.get_float("global", "replenishment_cycle_days", 60))

        daily_sales = self._load_daily_sales(start_day, end_day, store_code, report_group)
        inventory_rows = self._load_inventory_rows(store_code, report_group)
        snapshot_rows = self._load_inventory_snapshots(start_day, end_day, store_code, report_group)
        ad_rows = self._load_ad_metrics(start_day, end_day, store_code, report_group)
        refund_rows = self._load_refund_metrics(start_day, end_day, store_code, report_group)
        shipment_rows = self._load_created_shipment_rows()

        all_keys = set(daily_sales) | set(inventory_rows) | set(snapshot_rows) | set(ad_rows) | set(refund_rows) | set(shipment_rows)
        records: list[dict[str, Any]] = []
        logs: list[dict[str, str]] = []
        for key in sorted(all_keys):
            store, sku = key
            inventory = dict(inventory_rows.get(key, {}))
            record = {
                "store_code": store,
                "store": inventory.get("store_name") or inventory.get("store") or store,
                "brand": self._infer_brand(sku, config),
                "report_group": inventory.get("report_group", ""),
                "sku": sku,
                "product_name": inventory.get("product_name", ""),
                "variant_group_id": inventory.get("variant_group_id", ""),
                "parent_sku": inventory.get("parent_sku", ""),
                "product_id": inventory.get("product_id", ""),
                "primary_category_path": inventory.get("primary_category_path", ""),
                "offer_start_date": inventory.get("offer_start_date", ""),
                "gross_margin_rate": self._safe_float(inventory.get("gross_margin_rate", 0)),
                "sale_price_usd": self._safe_float(inventory.get("sale_price_usd", 0)),
                "refund_rate": self._safe_float(inventory.get("refund_rate", 0)),
                "nearest_arrival_date": inventory.get("nearest_arrival_date", ""),
                "final_arrival_date": inventory.get("final_arrival_date", ""),
                "wfs_available_qty": self._safe_float(inventory.get("wfs_available_qty", 0)),
                "wfs_inbound_qty": self._safe_float(inventory.get("wfs_inbound_qty", 0)),
                "created_shipment_qty": self._safe_float(shipment_rows.get(key, 0)),
                "overseas_warehouse_qty": self._safe_float(inventory.get("overseas_warehouse_qty", 0)),
                "domestic_available_qty": self._safe_float(inventory.get("domestic_available_qty", 0)),
                "carton_qty": self._safe_float(inventory.get("carton_qty", 0)),
                "clearance_flag": self._is_clearance_sku(sku, inventory, config),
                "manual_allow_replenish": config.get_bool("manual_allow_replenish", sku, False),
                "manual_clearance_flag": config.get_bool("manual_clearance_sku", sku, False),
                "manual_discontinued_flag": config.get_bool("manual_discontinued_sku", sku, False),
                "do_not_replenish_flag": config.get_bool("do_not_replenish_sku", sku, False),
                "replenishment_status": self._safe_str(config.get("replenishment_status", sku, "")),
            }
            if brand and record["brand"] != brand:
                continue
            record.update(daily_sales.get(key, self._empty_sales_bucket()))
            record.update(ad_rows.get(key, self._empty_ad_bucket()))
            record.update(refund_rows.get(key, self._empty_refund_bucket()))
            record["ad_data_available_flag"] = "Y" if key in ad_rows else "N"
            record["refund_data_available_flag"] = "Y" if key in refund_rows else "N"
            record["gross_margin_available_flag"] = "Y" if self._safe_float(inventory.get("gross_margin_rate", 0)) > 0 else "N"
            analyzed = self.analyze_sku_record(record, list(snapshot_rows.get(key, [])), cycle_days, config)
            records.append(analyzed)
            logs.append(
                {
                    "store": analyzed["store"],
                    "sku": analyzed["sku"],
                    "suggested_action": analyzed["suggested_action"],
                    "risk_level": analyzed["risk_level"],
                    "log": analyzed["log_message"],
                }
            )

        variant_summary = self._build_variant_summary(records)
        self._apply_variant_substitution_flags(records, variant_summary)
        risk_summary = self._build_risk_summary(records)
        mode_diagnosis = self._build_mode_diagnosis(records)
        diagnosis_crosstab = self._build_diagnosis_crosstab(records)
        mode_transition_summary = self._build_mode_transition_summary(records)
        clearance_review = [row for row in records if self._safe_str(row.get("relaxed_mode")) in {"clearance", "clearance_candidate"}]
        return {
            "start_date": self._date_text(start_day),
            "end_date": self._date_text(end_day),
            "replenishment_cycle_days": cycle_days,
            "rows": records,
            "logs": logs,
            "variant_summary": variant_summary,
            "risk_summary": risk_summary,
            "mode_diagnosis": mode_diagnosis,
            "diagnosis_crosstab": diagnosis_crosstab,
            "mode_transition_summary": mode_transition_summary,
            "clearance_review": clearance_review,
        }

    def analyze_sku_record(
        self,
        record: dict[str, Any],
        snapshot_rows: list[dict[str, Any]],
        replenishment_cycle_days: int,
        config: ReplenishmentConfig | None = None,
    ) -> dict[str, Any]:
        del replenishment_cycle_days
        config = config or self.load_config()
        result = dict(record)
        last_7d_units = self._safe_float(result.get("last_7d_units"))
        last_14d_units = self._safe_float(result.get("last_14d_units"))
        last_40d_units = self._safe_float(result.get("last_40d_units"))
        result["last_7d_daily_sales"] = last_7d_units / 7 if last_7d_units else 0.0
        result["last_14d_daily_sales"] = last_14d_units / 14 if last_14d_units else 0.0
        raw_40d_daily = last_40d_units / 40 if last_40d_units else 0.0
        avg_price = self._avg_price(result.get("last_40d_gmv"), last_40d_units, result.get("sale_price_usd"))

        seasonality_factor = self.determine_seasonality_factor(result, config)
        preliminary_trend = self.determine_trend_factor(result["last_7d_daily_sales"], result["last_14d_daily_sales"], raw_40d_daily)
        stockout_metrics = self.calculate_stockout_metrics(result, snapshot_rows, preliminary_trend["factor"], seasonality_factor, avg_price)
        result.update(stockout_metrics)

        adjusted_40d_daily = self._safe_float(result["adjusted_40d_units"]) / 40 if self._safe_float(result["adjusted_40d_units"]) else 0.0
        trend = self.determine_trend_factor(result["last_7d_daily_sales"], result["last_14d_daily_sales"], adjusted_40d_daily)
        result["trend_factor"] = trend["factor"]
        result["trend_tag"] = trend["tag"]

        base_daily_sales = result["last_7d_daily_sales"] * 0.5 + result["last_14d_daily_sales"] * 0.3 + adjusted_40d_daily * 0.2
        ad_metrics = self.determine_ad_factor(result)
        refund_metrics = self.determine_refund_factor(result, config)
        final_daily_sales = max(0.0, base_daily_sales * seasonality_factor * ad_metrics["factor"] * refund_metrics["factor"])
        target_policy = self.determine_target_coverage_policy(
            result,
            trend["tag"],
            final_daily_sales,
            refund_metrics["refund_rate"],
            ad_metrics["ad_driven"],
            config,
        )
        strict_mode = target_policy["replenishment_mode"]
        target_coverage_days = target_policy["target_coverage_days"]
        target_inventory_qty = final_daily_sales * target_coverage_days
        theoretical_ship_qty = max(
            0.0,
            target_inventory_qty
            - self._safe_float(result.get("wfs_available_qty"))
            - self._safe_float(result.get("wfs_inbound_qty"))
            - self._safe_float(result.get("created_shipment_qty")),
        )
        executable_cap = max(0.0, self._safe_float(result.get("overseas_warehouse_qty")) + self._safe_float(result.get("domestic_available_qty")))
        executable_ship_qty = max(0.0, min(theoretical_ship_qty, executable_cap))
        supply_gap_qty = max(0.0, theoretical_ship_qty - executable_ship_qty)
        projection = self.project_inventory_risk(result, final_daily_sales, target_policy["lead_time_days"])
        diagnosis = self.diagnose_protect_sales(
            result=result,
            adjusted_40d_daily_sales=adjusted_40d_daily,
            final_daily_sales=final_daily_sales,
            trend_tag=trend["tag"],
            ad_metrics=ad_metrics,
            refund_metrics=refund_metrics,
            strict_mode=strict_mode,
        )

        action_context = {
            "clearance_flag": bool(result.get("clearance_flag")),
            "manual_allow_replenish": bool(result.get("manual_allow_replenish")),
            "refund_factor": refund_metrics["factor"],
            "refund_rate": refund_metrics["refund_rate"],
            "high_refund_quality_flag": refund_metrics["high_refund_quality_flag"],
            "gross_margin_rate": self._safe_float(result.get("gross_margin_rate")),
            "wfs_available_qty": self._safe_float(result.get("wfs_available_qty")),
            "wfs_inbound_qty": self._safe_float(result.get("wfs_inbound_qty")),
            "created_shipment_qty": self._safe_float(result.get("created_shipment_qty")),
            "final_daily_sales": final_daily_sales,
            "target_coverage_days": target_coverage_days,
            "replenishment_mode": target_policy["replenishment_mode"],
            "policy_target_coverage_days": target_policy["policy_target_coverage_days"],
            "stockout_allowed_flag": target_policy["stockout_allowed_flag"],
            "theoretical_ship_qty": theoretical_ship_qty,
            "supply_gap_qty": supply_gap_qty,
            "trend_tag": trend["tag"],
            "projected_stockout_before_next_arrival": projection["projected_stockout_before_next_arrival"],
        }
        risk_metrics = self.determine_risk_and_action(action_context)
        rounded_ship_qty = self.round_ship_qty(executable_ship_qty, self._safe_float(result.get("carton_qty")), risk_metrics["rounding_mode"])

        risk_tags = list(result.get("risk_tags", []))
        if trend["tag"] == "Growth":
            risk_tags.append("Growth")
        elif trend["tag"] == "Declining":
            risk_tags.append("Declining")
        if ad_metrics["ad_driven"]:
            risk_tags.append("Ad Driven")
        if refund_metrics["high_refund_quality_flag"]:
            risk_tags.append("High Refund Risk")
        if supply_gap_qty > 0:
            risk_tags.append("供应链库存不足")
        if risk_metrics["inventory_high"]:
            risk_tags.append("库存偏高")

        lifecycle = self.determine_lifecycle_tag(result, trend["tag"], ad_metrics["ad_driven"], refund_metrics["high_refund_quality_flag"])
        risk_reason = "；".join(self._dedupe_tags(result.get("risk_reasons", []) + risk_metrics["risk_reasons"] + refund_metrics["reasons"]))
        result.update(
            {
                "base_daily_sales": round(base_daily_sales, 4),
                "seasonality_factor": round(seasonality_factor, 4),
                "ad_factor": round(ad_metrics["factor"], 4),
                "refund_factor": round(refund_metrics["factor"], 4),
                "strict_mode": strict_mode,
                "strict_replenishment_mode": strict_mode,
                "final_daily_sales": round(final_daily_sales, 4),
                "replenishment_mode": strict_mode,
                "relaxed_mode": diagnosis["relaxed_mode"],
                "mode_changed_flag": "Y" if diagnosis["relaxed_mode"] != strict_mode else "N",
                "mode_change_reason": diagnosis["mode_change_reason"],
                "manual_clearance_flag": "Y" if diagnosis["manual_clearance_flag"] else "N",
                "manual_discontinued_flag": "Y" if diagnosis["manual_discontinued_flag"] else "N",
                "do_not_replenish_flag": "Y" if diagnosis["do_not_replenish_flag"] else "N",
                "system_discontinued_suspected_flag": "Y" if diagnosis["system_discontinued_suspected_flag"] else "N",
                "clearance_candidate_flag": "Y" if diagnosis["clearance_candidate_flag"] else "N",
                "manual_review_required": "Y" if diagnosis["manual_review_required"] else "N",
                "protect_sales_eligible_flag": diagnosis["protect_sales_eligible_flag"],
                "protect_sales_block_reasons": diagnosis["protect_sales_block_reasons"],
                "data_quality_flags": diagnosis["data_quality_flags"],
                "gross_margin_available_flag": diagnosis["gross_margin_available_flag"],
                "refund_data_available_flag": diagnosis["refund_data_available_flag"],
                "ad_data_available_flag": diagnosis["ad_data_available_flag"],
                "sales_quality_score": diagnosis["sales_quality_score"],
                "profit_quality_score": diagnosis["profit_quality_score"],
                "refund_quality_score": diagnosis["refund_quality_score"],
                "ad_quality_score": diagnosis["ad_quality_score"],
                "final_protect_score": diagnosis["final_protect_score"],
                "policy_target_coverage_days": round(target_policy["policy_target_coverage_days"], 2),
                "service_level_note": target_policy["service_level_note"],
                "stockout_allowed_flag": target_policy["stockout_allowed_flag"],
                "lead_time_days": target_policy["lead_time_days"],
                "shipment_interval_days": target_policy["shipment_interval_days"],
                "safety_stock_days": target_policy["safety_stock_days"],
                "target_coverage_days": round(target_coverage_days, 2),
                "projected_stockout_date": projection["projected_stockout_date"],
                "projected_stockout_before_next_arrival": projection["projected_stockout_before_next_arrival"],
                "target_inventory_qty": round(target_inventory_qty, 2),
                "theoretical_ship_qty": round(theoretical_ship_qty, 2),
                "executable_ship_qty": round(executable_ship_qty, 2),
                "supply_gap_qty": round(supply_gap_qty, 2),
                "rounded_ship_qty": round(rounded_ship_qty, 2),
                "refund_rate": round(refund_metrics["refund_rate"], 4),
                "ad_sales_ratio": round(ad_metrics["ad_sales_ratio"], 4),
                "acos": round(ad_metrics["acos"], 4),
                "tacos": round(ad_metrics["tacos"], 4),
                "wfs_available_coverage_days": risk_metrics["wfs_available_coverage_days"],
                "total_coverage_days": risk_metrics["total_coverage_days"],
                "lifecycle_tag": lifecycle,
                "risk_tags": " | ".join(self._dedupe_tags(risk_tags)),
                "risk_reason": risk_reason,
                "suggested_action": risk_metrics["suggested_action"],
                "risk_level": risk_metrics["risk_level"],
                "approval_status": "Pending",
                "manual_note": "",
                "log_message": self._build_log_message(result, ad_metrics, refund_metrics, risk_metrics),
            }
        )
        if diagnosis["relaxed_mode"] == "protect_sales_candidate":
            result["suggested_action"] = "候选补货，保守补货"
            if "gross_margin_missing" in self._safe_str(result.get("protect_sales_block_reasons")):
                result["suggested_action"] = "候选补货，需补充毛利数据确认"
            result["risk_reason"] = " | ".join(self._dedupe_tags([result.get("risk_reason", ""), diagnosis["action_note"]]))
        elif diagnosis["relaxed_mode"] == "clearance_candidate":
            result["suggested_action"] = "暂缓补货，需人工确认是否清库存"
            result["rounded_ship_qty"] = 0.0
            result["risk_reason"] = " | ".join(self._dedupe_tags([result.get("risk_reason", ""), diagnosis["action_note"]]))
        elif diagnosis["relaxed_mode"] == "clearance":
            result["suggested_action"] = "清库存不补"
            result["rounded_ship_qty"] = 0.0
            result["risk_reason"] = " | ".join(self._dedupe_tags([result.get("risk_reason", ""), diagnosis["action_note"]]))
        return result

    def calculate_stockout_metrics(self, record: dict[str, Any], snapshot_rows: list[dict[str, Any]], trend_factor: float, seasonality_factor: float, avg_price_before_stockout: float) -> dict[str, Any]:
        snapshot_rows = sorted(snapshot_rows, key=lambda row: self._safe_str(row.get("snapshot_date")))
        day_sales = record.get("daily_sales_map", {}) or {}
        healthy_units = 0.0
        healthy_days = 0
        stockout_days = 0
        for row in snapshot_rows:
            available = self._safe_float(row.get("available_units"))
            sold_units = self._safe_float(day_sales.get(self._safe_str(row.get("snapshot_date")), 0))
            if available <= 0:
                stockout_days += 1
                continue
            if available > 2:
                healthy_units += sold_units
                healthy_days += 1
        healthy_daily_sales = healthy_units / healthy_days if healthy_days else max(self._safe_float(record.get("last_14d_units")) / 14, self._safe_float(record.get("last_7d_units")) / 7)
        low_inventory_days = sum(1 for row in snapshot_rows if 0 < self._safe_float(row.get("available_units")) <= 2 and healthy_daily_sales >= 3)
        lost_sales_qty = stockout_days * healthy_daily_sales * trend_factor * seasonality_factor
        adjusted_40d_units = self._safe_float(record.get("last_40d_units")) + lost_sales_qty
        risk_tags: list[str] = []
        risk_reasons: list[str] = []
        if stockout_days >= 7 and healthy_daily_sales >= 2:
            risk_tags.append("High Stockout Impact")
        elif 3 <= stockout_days <= 6:
            risk_tags.append("Medium Stockout Impact")
        elif 1 <= stockout_days <= 2:
            risk_tags.append("Low Stockout Impact")
        if stockout_days > 0:
            risk_reasons.append(f"近40天断货 {stockout_days} 天")
        if low_inventory_days > 0:
            risk_reasons.append(f"近40天低库存压制 {low_inventory_days} 天")
        return {
            "stockout_days": stockout_days,
            "low_inventory_days": low_inventory_days,
            "healthy_daily_sales": round(healthy_daily_sales, 4),
            "lost_sales_qty": round(lost_sales_qty, 2),
            "lost_gmv": round(lost_sales_qty * avg_price_before_stockout, 2),
            "adjusted_40d_units": round(adjusted_40d_units, 2),
            "risk_tags": risk_tags,
            "risk_reasons": risk_reasons,
        }

    def determine_trend_factor(self, last_7d_daily_sales: float, last_14d_daily_sales: float, adjusted_40d_daily_sales: float) -> dict[str, Any]:
        if adjusted_40d_daily_sales > 0 and last_7d_daily_sales > adjusted_40d_daily_sales * 1.3:
            return {"factor": 1.2, "tag": "Growth"}
        if adjusted_40d_daily_sales > 0 and last_14d_daily_sales < adjusted_40d_daily_sales * 0.6:
            return {"factor": 0.8, "tag": "Declining"}
        return {"factor": 1.0, "tag": "Stable"}

    def determine_seasonality_factor(self, record: dict[str, Any], config: ReplenishmentConfig | None = None) -> float:
        config = config or self.load_config()
        if record.get("clearance_flag"):
            return 0.5
        sku = self._safe_str(record.get("sku"))
        exact = config.get("seasonality_sku", sku, "")
        if exact:
            return self._safe_float(exact) or 1.0
        haystack = " ".join([self._safe_str(record.get("report_group")), self._safe_str(record.get("product_name")), self._safe_str(record.get("primary_category_path"))]).lower()
        for keyword, value in config.values.get("seasonality_keyword", {}).items():
            if keyword.lower() in haystack:
                return self._safe_float(value) or 1.0
        return 1.0

    def determine_ad_factor(self, record: dict[str, Any]) -> dict[str, Any]:
        ad_spend = self._safe_float(record.get("ad_spend"))
        ad_sales = self._safe_float(record.get("ad_sales"))
        last_40d_gmv = self._safe_float(record.get("last_40d_gmv"))
        acos = ad_spend / ad_sales if ad_sales > 0 else 0.0
        tacos = ad_spend / last_40d_gmv if last_40d_gmv > 0 else 0.0
        ad_sales_ratio = ad_sales / last_40d_gmv if last_40d_gmv > 0 else 0.0
        factor = 1.0
        ad_driven = False
        if record.get("clearance_flag"):
            factor = 1.0
        elif ad_sales_ratio >= 0.60 and acos > 0.35:
            factor = 0.6
            ad_driven = True
        elif ad_sales_ratio >= 0.50 and acos > 0.25:
            factor = 0.75
            ad_driven = True
        elif ad_sales_ratio >= 0.45 and acos <= 0.25:
            factor = 0.9
        return {"factor": factor, "acos": acos, "tacos": tacos, "ad_sales_ratio": ad_sales_ratio, "ad_driven": ad_driven}

    def determine_refund_factor(self, record: dict[str, Any], config: ReplenishmentConfig | None = None) -> dict[str, Any]:
        config = config or self.load_config()
        sold_units = self._safe_float(record.get("last_40d_units"))
        refund_units = self._safe_float(record.get("refund_units"))
        refund_rate = refund_units / sold_units if sold_units > 0 else self._safe_float(record.get("refund_rate"))
        reasons_text = self._safe_str(record.get("refund_reasons")).lower()
        high_quality_issue = any(keyword.lower() in reasons_text for keyword in config.values.get("refund_reason_keyword", {}))
        reasons = []
        if refund_rate >= 0.15 and high_quality_issue:
            factor = 0.5
            reasons.append("退款率高且存在质量/描述类问题")
        elif refund_rate >= 0.12:
            factor = 0.7
            reasons.append("退款率 >= 12%")
        elif refund_rate >= 0.08:
            factor = 0.85
        elif refund_rate >= 0.05:
            factor = 0.95
        else:
            factor = 1.0
        return {"factor": factor, "refund_rate": refund_rate, "high_refund_quality_flag": high_quality_issue and refund_rate >= 0.15, "reasons": reasons}

    def determine_target_coverage_policy(
        self,
        record: dict[str, Any],
        trend_tag: str,
        final_daily_sales: float,
        refund_rate: float,
        ad_driven: bool,
        config: ReplenishmentConfig | None = None,
    ) -> dict[str, Any]:
        config = config or self.load_config()
        lead_time_days = int(config.get_float("global", "lead_time_days", 60))
        shipment_interval_days = int(config.get_float("global", "shipment_interval_days", 14))
        gross_margin_rate = self._safe_float(record.get("gross_margin_rate"))
        is_new = False
        if record.get("clearance_flag"):
            target_days = config.get_float("global", "target_coverage_clearance", 15) if (config.get_bool("global", "allow_clearance_replenishment", False) or record.get("manual_allow_replenish")) else 0.0
            return {
                "replenishment_mode": "clearance",
                "policy_target_coverage_days": target_days,
                "target_coverage_days": target_days,
                "service_level_note": "清库存模式：默认不补货，除非人工允许。",
                "stockout_allowed_flag": "Y",
                "lead_time_days": lead_time_days,
                "shipment_interval_days": shipment_interval_days,
                "safety_stock_days": 0,
            }
        offer_start_date = self._safe_str(record.get("offer_start_date"))
        if offer_start_date:
            launch_date = self._parse_date(offer_start_date, date.today())
            is_new = (date.today() - launch_date).days < 45
        if final_daily_sales <= 0:
            target_days = config.get_float("global", "target_coverage_discontinued", 0)
            return {
                "replenishment_mode": "clearance",
                "policy_target_coverage_days": target_days,
                "target_coverage_days": target_days,
                "service_level_note": "停止补货模式：目标覆盖天数为 0。",
                "stockout_allowed_flag": "Y",
                "lead_time_days": lead_time_days,
                "shipment_interval_days": shipment_interval_days,
                "safety_stock_days": 0,
            }
        if is_new:
            policy_days = config.get_float("global", "target_coverage_new", 45)
            return {
                "replenishment_mode": "controlled_replenishment",
                "policy_target_coverage_days": policy_days,
                "target_coverage_days": policy_days,
                "service_level_note": "新品测试模式：采用低服务等级的试投放补货。",
                "stockout_allowed_flag": "Y",
                "lead_time_days": lead_time_days,
                "shipment_interval_days": shipment_interval_days,
                "safety_stock_days": 0,
            }
        if trend_tag == "Declining":
            policy_days = config.get_float("global", "target_coverage_declining", 40)
            return {
                "replenishment_mode": "controlled_replenishment",
                "policy_target_coverage_days": policy_days,
                "target_coverage_days": policy_days,
                "service_level_note": "下滑观察模式：降低目标覆盖，控制库存压力。",
                "stockout_allowed_flag": "Y",
                "lead_time_days": lead_time_days,
                "shipment_interval_days": shipment_interval_days,
                "safety_stock_days": 0,
            }
        if final_daily_sales < 1:
            policy_days = config.get_float("global", "target_coverage_low", 55)
            return {
                "replenishment_mode": "controlled_replenishment",
                "policy_target_coverage_days": policy_days,
                "target_coverage_days": policy_days,
                "service_level_note": "低动销模式：降低服务等级，避免机械补货。",
                "stockout_allowed_flag": "Y",
                "lead_time_days": lead_time_days,
                "shipment_interval_days": shipment_interval_days,
                "safety_stock_days": 0,
            }
        if trend_tag == "Growth":
            safety_stock_days = 25
            service_level_note = "保护销量模式：旺季增长 SKU 按完整保护水位补货。"
        elif gross_margin_rate >= 0.25 and refund_rate < 0.05 and not ad_driven:
            safety_stock_days = 10
            service_level_note = "保护销量模式：核心稳定 SKU 使用较轻安全库存。"
        else:
            safety_stock_days = 15
            service_level_note = "保护销量模式：正常动销 SKU 使用标准安全库存。"
        target_days = lead_time_days + shipment_interval_days + safety_stock_days
        return {
            "replenishment_mode": "protect_sales",
            "policy_target_coverage_days": target_days,
            "target_coverage_days": target_days,
            "service_level_note": service_level_note,
            "stockout_allowed_flag": "N",
            "lead_time_days": lead_time_days,
            "shipment_interval_days": shipment_interval_days,
            "safety_stock_days": safety_stock_days,
        }

    def determine_risk_and_action(self, context: dict[str, Any]) -> dict[str, Any]:
        final_daily_sales = self._safe_float(context.get("final_daily_sales"))
        available = self._safe_float(context.get("wfs_available_qty"))
        inbound = self._safe_float(context.get("wfs_inbound_qty"))
        created = self._safe_float(context.get("created_shipment_qty"))
        target_days = self._safe_float(context.get("target_coverage_days"))
        mode = self._safe_str(context.get("replenishment_mode"))
        policy_target = self._safe_float(context.get("policy_target_coverage_days"))
        refund_rate = self._safe_float(context.get("refund_rate"))
        gross_margin_rate = self._safe_float(context.get("gross_margin_rate"))
        total_coverage_days = (available + inbound + created) / final_daily_sales if final_daily_sales > 0 else 999.0
        available_coverage_days = available / final_daily_sales if final_daily_sales > 0 else 999.0
        risk_level = "Low Stockout Risk"
        risk_reasons: list[str] = []
        inventory_high = total_coverage_days > 90
        suggested_action = "本批补货"
        rounding_mode = "ceil"
        coverage_under_30 = available_coverage_days < 30
        coverage_under_60 = available_coverage_days < 60
        if mode == "clearance":
            suggested_action = "清库存不补"
            rounding_mode = "floor"
            risk_reasons.append("清库存模式默认不补货。")
        elif context.get("high_refund_quality_flag") or self._safe_float(context.get("refund_factor")) <= 0.5:
            suggested_action = "先优化再补"
            rounding_mode = "floor"
            risk_reasons.append("退款或质量风险过高。")
        elif mode == "protect_sales":
            if coverage_under_30:
                risk_level = "High Stockout Risk"
                suggested_action = "立即补货"
                risk_reasons.append("WFS 可售覆盖天数低于 30 天。")
            elif coverage_under_60:
                risk_level = "Medium Stockout Risk"
                suggested_action = "本批补货"
                risk_reasons.append("WFS 可售覆盖天数低于 60 天。")
            elif total_coverage_days < target_days:
                suggested_action = "本批补货"
                risk_reasons.append("保护销量 SKU 未达到目标覆盖天数。")
            else:
                suggested_action = "暂缓补货"
                rounding_mode = "floor"
                risk_reasons.append("保护销量 SKU 已达到目标覆盖天数。")
        elif mode == "controlled_replenishment":
            qualifies = gross_margin_rate >= 0.12 and refund_rate < 0.08 and context.get("trend_tag") != "Declining"
            if coverage_under_30:
                risk_level = "High Stockout Risk"
                risk_reasons.append("WFS 可售覆盖天数低于 30 天。")
            elif coverage_under_60:
                risk_level = "Medium Stockout Risk"
                risk_reasons.append("WFS 可售覆盖天数低于 60 天。")
            if total_coverage_days < policy_target and qualifies:
                suggested_action = "少量补货"
                risk_reasons.append("控制补货 SKU 通过毛利、退款和趋势门槛，可少量补货。")
            else:
                suggested_action = "暂缓补货"
                rounding_mode = "floor"
                if total_coverage_days >= policy_target:
                    risk_reasons.append("控制补货 SKU 已达到策略覆盖天数。")
                else:
                    risk_reasons.append("控制补货 SKU 未通过毛利、退款或趋势门槛。")
        if inventory_high:
            risk_reasons.append("库存偏高。")
        if self._safe_float(context.get("supply_gap_qty")) > 0:
            risk_reasons.append("供应链库存不足。")
        if self._safe_str(context.get("projected_stockout_before_next_arrival")) == "Y":
            risk_reasons.append("预计会在下一批已知到货前断货。")
        return {
            "wfs_available_coverage_days": round(available_coverage_days, 2),
            "total_coverage_days": round(total_coverage_days, 2),
            "risk_level": risk_level,
            "suggested_action": suggested_action,
            "risk_reasons": risk_reasons,
            "rounding_mode": rounding_mode,
            "inventory_high": inventory_high,
        }

    def project_inventory_risk(self, record: dict[str, Any], final_daily_sales: float, lead_time_days: int) -> dict[str, Any]:
        available = self._safe_float(record.get("wfs_available_qty"))
        nearest_arrival_date = self._safe_str(record.get("nearest_arrival_date"))
        projected_stockout_date = ""
        before_next_arrival = False
        if final_daily_sales > 0 and available > 0:
            stockout_date = date.today() + timedelta(days=max(0, math.floor(available / final_daily_sales)))
            projected_stockout_date = self._date_text(stockout_date)
            if nearest_arrival_date:
                arrival_date = self._parse_date(nearest_arrival_date, date.today())
                before_next_arrival = stockout_date < arrival_date
            else:
                before_next_arrival = (available / final_daily_sales) < lead_time_days
        elif final_daily_sales > 0 and available <= 0:
            projected_stockout_date = self._date_text(date.today())
            before_next_arrival = True
        return {
            "projected_stockout_date": projected_stockout_date,
            "projected_stockout_before_next_arrival": "Y" if before_next_arrival else "N",
        }

    def diagnose_protect_sales(
        self,
        result: dict[str, Any],
        adjusted_40d_daily_sales: float,
        final_daily_sales: float,
        trend_tag: str,
        ad_metrics: dict[str, Any],
        refund_metrics: dict[str, Any],
        strict_mode: str,
    ) -> dict[str, Any]:
        adjusted_40d_units = self._safe_float(result.get("adjusted_40d_units"))
        gross_margin_rate = self._safe_float(result.get("gross_margin_rate"))
        gross_margin_available = (
            self._safe_str(result.get("gross_margin_available_flag")) == "Y"
            if result.get("gross_margin_available_flag") is not None
            else gross_margin_rate > 0
        )
        refund_data_available = (
            self._safe_str(result.get("refund_data_available_flag")) == "Y"
            if result.get("refund_data_available_flag") is not None
            else self._safe_float(result.get("refund_units")) > 0
            or self._safe_float(result.get("refund_amount")) > 0
            or self._safe_int(result.get("refund_order_count")) > 0
        )
        ad_data_available = (
            self._safe_str(result.get("ad_data_available_flag")) == "Y"
            if result.get("ad_data_available_flag") is not None
            else self._safe_float(result.get("ad_spend")) > 0
            or self._safe_float(result.get("ad_sales")) > 0
            or self._safe_float(result.get("ad_orders")) > 0
        )
        refund_rate = self._safe_float(refund_metrics.get("refund_rate"))
        refund_order_count = self._safe_int(result.get("refund_order_count"))
        stockout_days = self._safe_int(result.get("stockout_days"))
        total_coverage_days = self._safe_float(result.get("total_coverage_days"))
        manual_clearance_flag = bool(result.get("manual_clearance_flag"))
        manual_discontinued_flag = bool(result.get("manual_discontinued_flag"))
        do_not_replenish_flag = bool(result.get("do_not_replenish_flag"))
        replenishment_status = self._safe_str(result.get("replenishment_status")).lower()
        clearance_flag = bool(result.get("clearance_flag"))
        high_quality_refund = bool(refund_metrics.get("high_refund_quality_flag"))
        healthy_daily_sales = self._safe_float(result.get("healthy_daily_sales"))
        last_14d_units = self._safe_float(result.get("last_14d_units"))
        offer_start_date = self._safe_str(result.get("offer_start_date"))
        wfs_available_qty = self._safe_float(result.get("wfs_available_qty"))
        stockout_distorted = stockout_days > 0
        low_stock_suppressed = wfs_available_qty <= 2 and healthy_daily_sales >= 0.5
        possible_false_decline = trend_tag == "Declining" and (stockout_distorted or low_stock_suppressed or wfs_available_qty <= 2)
        strong_manual_clearance = (
            manual_clearance_flag
            or manual_discontinued_flag
            or do_not_replenish_flag
            or replenishment_status in {"clearance", "discontinued", "do_not_replenish"}
        )
        system_discontinued_suspected_flag = strict_mode == "clearance" and not strong_manual_clearance
        is_new = False
        if offer_start_date:
            launch_date = self._parse_date(offer_start_date, date.today())
            is_new = (date.today() - launch_date).days < 45

        block_reasons: list[str] = []
        data_quality_flags: list[str] = []

        if manual_clearance_flag or clearance_flag:
            block_reasons.append("clearance_flag")
        if manual_discontinued_flag:
            block_reasons.append("discontinued_flag")
        if do_not_replenish_flag:
            block_reasons.append("do_not_replenish_flag")
        if system_discontinued_suspected_flag:
            data_quality_flags.append("system_discontinued_suspected_flag")
        if adjusted_40d_units < 10 and adjusted_40d_daily_sales < 0.25 and healthy_daily_sales < 0.5:
            block_reasons.append("sales_not_enough")
        if trend_tag == "Declining" and not possible_false_decline:
            block_reasons.append("trend_declining")
        if possible_false_decline:
            data_quality_flags.append("possible_false_decline")
        if not gross_margin_available:
            block_reasons.append("gross_margin_missing")
            data_quality_flags.append("gross_margin_missing")
        elif gross_margin_rate < 0.15:
            block_reasons.append("gross_margin_too_low")
        if not refund_data_available:
            data_quality_flags.append("refund_data_missing")
        elif refund_rate >= 0.12 and refund_order_count >= 3:
            block_reasons.append("refund_rate_too_high")
        elif refund_rate >= 0.12 and refund_order_count < 3:
            data_quality_flags.append("refund_rate_small_sample")
        if not ad_data_available:
            data_quality_flags.append("ad_data_missing")
        elif ad_metrics.get("ad_driven") and self._safe_float(ad_metrics.get("factor")) <= 0.75:
            block_reasons.append("ad_efficiency_bad")
        if stockout_distorted:
            block_reasons.append("stockout_distorted")
        if total_coverage_days > 90:
            block_reasons.append("inventory_too_high")

        sales_quality_score = self._score_sales_quality(adjusted_40d_units, adjusted_40d_daily_sales, stockout_days, last_14d_units)
        profit_quality_score = self._score_profit_quality(gross_margin_available, gross_margin_rate)
        refund_quality_score = self._score_refund_quality(refund_data_available, refund_rate, refund_order_count)
        ad_quality_score = self._score_ad_quality(ad_data_available, ad_metrics)
        final_protect_score = round(
            sales_quality_score * 0.35
            + profit_quality_score * 0.25
            + refund_quality_score * 0.20
            + ad_quality_score * 0.20,
            2,
        )

        refund_core_ok = (not refund_data_available) or refund_order_count < 3 or refund_rate < 0.12
        refund_candidate_ok = (not refund_data_available) or refund_order_count < 3 or refund_rate < 0.15
        ad_core_ok = (not ad_data_available) or "ad_efficiency_bad" not in block_reasons
        real_declining = trend_tag == "Declining" and not possible_false_decline

        core_ok = (
            not strong_manual_clearance
            and not high_quality_refund
            and gross_margin_available
            and gross_margin_rate >= 0.15
            and (
                adjusted_40d_units >= 20
                or adjusted_40d_daily_sales >= 0.5
                or healthy_daily_sales >= 1.0
            )
            and not real_declining
            and refund_core_ok
            and ad_core_ok
        )
        candidate_ok = (
            not strong_manual_clearance
            and not high_quality_refund
            and (
                adjusted_40d_units >= 10
                or adjusted_40d_daily_sales >= 0.25
                or healthy_daily_sales >= 0.5
                or (stockout_distorted and (healthy_daily_sales >= 0.5 or adjusted_40d_units >= 20))
            )
            and (last_14d_units > 0 or stockout_distorted)
            and refund_candidate_ok
        )
        clearance_candidate = (
            not strong_manual_clearance
            and (
                system_discontinued_suspected_flag
                or (
                    strict_mode == "clearance"
                    and not stockout_distorted
                )
                or (
                    adjusted_40d_units < 10
                    and total_coverage_days > 90
                    and not is_new
                )
                or (
                    gross_margin_available
                    and gross_margin_rate < 0.1
                    and adjusted_40d_units < 10
                )
            )
        )

        if strong_manual_clearance or high_quality_refund:
            relaxed_mode = "clearance"
            eligible_flag = "N"
            action_note = "人工清库存或停补，默认不补货"
            manual_review_required = False
        elif core_ok:
            relaxed_mode = "protect_sales_core"
            eligible_flag = "Y"
            action_note = "核心保护型SKU，建议本批优先补货"
            manual_review_required = False
        elif candidate_ok:
            relaxed_mode = "protect_sales_candidate"
            eligible_flag = "Y"
            action_note = "候选补货，建议补齐毛利/退款/广告数据后保守补货"
            manual_review_required = "gross_margin_missing" in block_reasons or "refund_data_missing" in data_quality_flags or "ad_data_missing" in data_quality_flags
        elif clearance_candidate:
            relaxed_mode = "clearance_candidate"
            eligible_flag = "N"
            action_note = "系统疑似清库存或停补，暂缓补货并人工确认"
            manual_review_required = True
        else:
            relaxed_mode = "controlled_replenishment"
            eligible_flag = "N"
            action_note = "控制补货SKU，按保留策略观察和补货"
            manual_review_required = False

        if not block_reasons and relaxed_mode != "protect_sales_core":
            block_reasons.append("other_reason")

        mode_change_reasons: list[str] = []
        if relaxed_mode != strict_mode:
            if strict_mode == "controlled_replenishment" and relaxed_mode in {"protect_sales_candidate", "protect_sales_core"}:
                mode_change_reasons.append("stockout_demand_recovered")
            elif strict_mode == "clearance" and relaxed_mode == "clearance_candidate":
                mode_change_reasons.append("system_clearance_needs_manual_review")
            elif strict_mode == "clearance" and relaxed_mode in {"protect_sales_candidate", "protect_sales_core"}:
                mode_change_reasons.append("strict_clearance_recovered_by_relaxed_diagnosis")
            else:
                mode_change_reasons.append("relaxed_diagnosis_adjustment")

        return {
            "relaxed_mode": relaxed_mode,
            "protect_sales_eligible_flag": eligible_flag,
            "protect_sales_block_reasons": " | ".join(self._dedupe_tags(block_reasons)),
            "data_quality_flags": " | ".join(self._dedupe_tags(data_quality_flags)),
            "gross_margin_available_flag": "Y" if gross_margin_available else "N",
            "refund_data_available_flag": "Y" if refund_data_available else "N",
            "ad_data_available_flag": "Y" if ad_data_available else "N",
            "sales_quality_score": sales_quality_score,
            "profit_quality_score": profit_quality_score,
            "refund_quality_score": refund_quality_score,
            "ad_quality_score": ad_quality_score,
            "final_protect_score": final_protect_score,
            "mode_change_reason": " | ".join(self._dedupe_tags(mode_change_reasons)),
            "manual_clearance_flag": manual_clearance_flag,
            "manual_discontinued_flag": manual_discontinued_flag,
            "do_not_replenish_flag": do_not_replenish_flag,
            "system_discontinued_suspected_flag": system_discontinued_suspected_flag,
            "clearance_candidate_flag": relaxed_mode == "clearance_candidate",
            "manual_review_required": manual_review_required,
            "action_note": action_note,
        }

    def round_ship_qty(self, qty: float, carton_qty: float, mode: str = "ceil") -> float:
        qty = max(0.0, self._safe_float(qty))
        carton_qty = self._safe_float(carton_qty)
        if carton_qty <= 0:
            return round(qty, 2)
        if mode == "floor":
            return max(0.0, math.floor(qty / carton_qty) * carton_qty)
        return max(0.0, math.ceil(qty / carton_qty) * carton_qty)

    def determine_lifecycle_tag(self, record: dict[str, Any], trend_tag: str, ad_driven: bool, high_refund_risk: bool) -> str:
        if record.get("clearance_flag"):
            return "Clearance"
        if high_refund_risk:
            return "High Refund Risk"
        if self._safe_int(record.get("stockout_days")) > 0:
            return "Stockout Distorted"
        if ad_driven:
            return "Ad Driven"
        offer_start_date = self._safe_str(record.get("offer_start_date"))
        if offer_start_date:
            launch_date = self._parse_date(offer_start_date, date.today())
            if (date.today() - launch_date).days < 45:
                return "New"
        if trend_tag == "Growth":
            return "Growth"
        if trend_tag == "Declining":
            return "Declining"
        return "Stable"

    def export_plan_workbook(self, payload: dict[str, Any], output_dir: str, report_date: str | None = None, version: int = 1) -> str:
        output_dir = self._safe_str(output_dir)
        if not output_dir:
            raise ValueError("Output directory is required before exporting a new spreadsheet.")
        rows = payload.get("rows", []) or []
        business_date = self._parse_date(report_date, self._parse_date(payload.get("end_date")))
        file_name = f"replenishment_plan_{business_date.strftime('%Y%m%d')}_{len(rows)}sku_v{version}.xlsx"
        output_path = Path(output_dir) / file_name
        output_path.parent.mkdir(parents=True, exist_ok=True)
        wb = Workbook()
        wb.remove(wb.active)
        self._write_sheet(wb, "Replenishment Plan", rows, self.PLAN_COLUMNS)
        self._write_sheet(wb, "Priority Ship", [row for row in rows if row.get("suggested_action") in {"立即补货", "本批补货"}], self.PLAN_COLUMNS)
        self._write_sheet(wb, "Hold", [row for row in rows if row.get("suggested_action") == "暂缓补货"], self.PLAN_COLUMNS)
        self._write_sheet(wb, "Clearance", [row for row in rows if row.get("suggested_action") == "清库存不补"], self.PLAN_COLUMNS)
        self._write_sheet(wb, "Stockout Loss", [row for row in rows if self._safe_float(row.get("lost_sales_qty")) > 0], ["store", "sku", "product_name", "stockout_days", "healthy_daily_sales", "lost_sales_qty", "lost_gmv", "risk_reason"])
        self._write_sheet(wb, "Risk Summary", payload.get("risk_summary", []), ["group_name", "item_name", "sku_count", "notes"])
        self._write_sheet(
            wb,
            "Mode Diagnosis",
            payload.get("mode_diagnosis", []),
            [
                "store",
                "report_group",
                "sku",
                "product_name",
                "strict_mode",
                "strict_replenishment_mode",
                "relaxed_mode",
                "mode_changed_flag",
                "mode_change_reason",
                "manual_clearance_flag",
                "manual_discontinued_flag",
                "do_not_replenish_flag",
                "system_discontinued_suspected_flag",
                "clearance_candidate_flag",
                "manual_review_required",
                "protect_sales_eligible_flag",
                "protect_sales_block_reasons",
                "data_quality_flags",
                "gross_margin_available_flag",
                "refund_data_available_flag",
                "ad_data_available_flag",
                "sales_quality_score",
                "profit_quality_score",
                "refund_quality_score",
                "ad_quality_score",
                "final_protect_score",
            ],
        )
        self._write_sheet(wb, "Diagnosis Crosstab", payload.get("diagnosis_crosstab", []), ["combination", "sku_count", "notes"])
        self._write_sheet(wb, "Mode Transition Summary", payload.get("mode_transition_summary", []), ["transition", "sku_count", "notes"])
        self._write_sheet(wb, "Clearance Review", payload.get("clearance_review", []), self.PLAN_COLUMNS)
        self._write_sheet(wb, "Variant Summary", payload.get("variant_summary", []), ["variant_group_id", "sku_count", "group_daily_sales", "group_inventory_qty", "group_executable_ship_qty", "substitution_risk", "member_skus"])
        wb.save(output_path)
        return str(output_path)

    def _write_sheet(self, wb: Workbook, title: str, rows: list[dict[str, Any]], columns: list[str]) -> None:
        ws = wb.create_sheet(title[:31])
        ws.freeze_panes = "A2"
        ws.append(columns)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in rows:
            ws.append([row.get(column, "") if row.get(column) is not None else "" for column in columns])
        ws.auto_filter.ref = ws.dimensions
        for col_idx, key in enumerate(columns, start=1):
            width = len(key) + 2
            for row_idx in range(2, ws.max_row + 1):
                cell = ws.cell(row_idx, col_idx)
                width = min(max(width, len(str(cell.value or "")) + 2), 36)
                if key in self.MONEY_FIELDS:
                    cell.number_format = "#,##0.00"
                elif key in self.PERCENT_FIELDS:
                    cell.number_format = "0.00%"
            ws.column_dimensions[get_column_letter(col_idx)].width = width

    def _load_daily_sales(self, start_day: date, end_day: date, store_code: str, report_group: str) -> dict[tuple[str, str], dict[str, Any]]:
        conn = get_readonly_connection()
        try:
            cursor = conn.cursor()
            sql = """
                SELECT
                    o.store_code,
                    MAX(o.store_name) AS store_name,
                    i.sku,
                    DATE(COALESCE(o.payment_time, '')) AS sales_date,
                    ROUND(SUM(COALESCE(i.quantity, 0)), 2) AS units,
                    ROUND(SUM(COALESCE(i.item_amount, 0)), 2) AS gmv
                FROM orders o
                JOIN order_items i
                  ON o.store_code = i.store_code
                 AND o.platform_order_id = i.platform_order_id
                LEFT JOIN sku_master sm
                  ON sm.sku = i.sku
                WHERE DATE(COALESCE(o.payment_time, '')) BETWEEN ? AND ?
                  AND COALESCE(TRIM(i.sku), '') <> ''
            """
            params: list[Any] = [self._date_text(start_day), self._date_text(end_day)]
            if store_code:
                sql += " AND o.store_code = ?"
                params.append(store_code)
            if report_group:
                sql += " AND COALESCE(sm.product_group, '') = ?"
                params.append(report_group)
            sql += " GROUP BY o.store_code, i.sku, DATE(COALESCE(o.payment_time, ''))"
            cursor.execute(sql, params)
            rows: dict[tuple[str, str], dict[str, Any]] = {}
            for raw in cursor.fetchall():
                key = self._key(raw["store_code"], raw["sku"])
                bucket = rows.setdefault(key, self._empty_sales_bucket())
                sales_date = self._safe_str(raw["sales_date"])
                units = self._safe_float(raw["units"])
                gmv = self._safe_float(raw["gmv"])
                if sales_date:
                    bucket["daily_sales_map"][sales_date] = units
                day = self._parse_date(sales_date)
                age = (end_day - day).days
                if 0 <= age < 7:
                    bucket["last_7d_units"] += units
                    bucket["last_7d_gmv"] += gmv
                if 0 <= age < 14:
                    bucket["last_14d_units"] += units
                    bucket["last_14d_gmv"] += gmv
                if 0 <= age < 40:
                    bucket["last_40d_units"] += units
                    bucket["last_40d_gmv"] += gmv
            return rows
        finally:
            conn.close()

    def _load_inventory_rows(self, store_code: str, report_group: str) -> dict[tuple[str, str], dict[str, Any]]:
        conn = get_readonly_connection()
        try:
            cursor = conn.cursor()
            sql = """
                SELECT
                    iw.store_code,
                    iw.store_name,
                    iw.sku,
                    COALESCE(sm.product_name_cn, sm.product_name_en, sm.product_name, iw.product_name_cn, '') AS product_name,
                    COALESCE(sm.product_group, '') AS report_group,
                    COALESCE(sm.variant_group_id, '') AS variant_group_id,
                    COALESCE(sm.parent_sku, '') AS parent_sku,
                    COALESCE(sm.product_id, iw.item_id, '') AS product_id,
                    COALESCE(sm.primary_category_path, '') AS primary_category_path,
                    COALESCE(sm.offer_start_date, iw.launch_date, '') AS offer_start_date,
                    COALESCE(iw.nearest_arrival_date, '') AS nearest_arrival_date,
                    COALESCE(iw.final_arrival_date, '') AS final_arrival_date,
                    ROUND(COALESCE(sm.platform_gross_margin, 0), 4) AS gross_margin_rate,
                    ROUND(COALESCE(iw.available_units, 0), 2) AS wfs_available_qty,
                    ROUND(
                        CASE
                            WHEN COALESCE(iw.manual_inbound_units, 0) <> 0
                                THEN COALESCE(iw.manual_inbound_units, 0)
                            ELSE COALESCE(iw.wfs_inbound_units, iw.inbound_units, 0)
                        END,
                        2
                    ) AS wfs_inbound_qty,
                    ROUND(COALESCE(iw.overseas_warehouse_qty, 0), 2) AS overseas_warehouse_qty,
                    ROUND(COALESCE(iw.local_available_qty, 0), 2) AS domestic_available_qty,
                    0 AS carton_qty,
                    ROUND(COALESCE(sm.sale_price_usd, 0), 2) AS sale_price_usd,
                    ROUND(COALESCE(sm.return_rate, 0), 4) AS refund_rate
                FROM inventory_wfs iw
                LEFT JOIN sku_master sm
                  ON sm.sku = iw.sku
                WHERE COALESCE(TRIM(iw.sku), '') <> ''
            """
            params: list[Any] = []
            if store_code:
                sql += " AND iw.store_code = ?"
                params.append(store_code)
            if report_group:
                sql += " AND COALESCE(sm.product_group, '') = ?"
                params.append(report_group)
            cursor.execute(sql, params)
            rows: dict[tuple[str, str], dict[str, Any]] = {}
            for raw in cursor.fetchall():
                rows[self._key(raw["store_code"], raw["sku"])] = dict(raw)
            return rows
        finally:
            conn.close()

    def _load_inventory_snapshots(self, start_day: date, end_day: date, store_code: str, report_group: str) -> dict[tuple[str, str], list[dict[str, Any]]]:
        conn = get_readonly_connection()
        try:
            cursor = conn.cursor()
            sql = """
                SELECT snap.snapshot_date, snap.store_code, snap.sku, ROUND(COALESCE(snap.available_units, 0), 2) AS available_units
                FROM inventory_daily_snapshot snap
                LEFT JOIN sku_master sm
                  ON sm.sku = snap.sku
                WHERE snap.snapshot_date BETWEEN ? AND ?
                  AND COALESCE(TRIM(snap.sku), '') <> ''
            """
            params: list[Any] = [self._date_text(start_day), self._date_text(end_day)]
            if store_code:
                sql += " AND snap.store_code = ?"
                params.append(store_code)
            if report_group:
                sql += " AND COALESCE(sm.product_group, '') = ?"
                params.append(report_group)
            sql += " ORDER BY snap.snapshot_date, snap.store_code, snap.sku"
            cursor.execute(sql, params)
            rows: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
            for raw in cursor.fetchall():
                rows[self._key(raw["store_code"], raw["sku"])].append(dict(raw))
            return dict(rows)
        finally:
            conn.close()

    def _load_ad_metrics(self, start_day: date, end_day: date, store_code: str, report_group: str) -> dict[tuple[str, str], dict[str, Any]]:
        conn = get_readonly_connection()
        try:
            cursor = conn.cursor()
            sql = """
                SELECT
                    ad.store_code,
                    COALESCE(NULLIF(TRIM(ad.sku), ''), sm.sku) AS resolved_sku,
                    ROUND(SUM(COALESCE(ad.ad_spend, 0)), 2) AS ad_spend,
                    ROUND(SUM(COALESCE(ad.ad_sales, 0)), 2) AS ad_sales,
                    ROUND(SUM(COALESCE(ad.ad_orders, 0)), 2) AS ad_orders
                FROM ad_data ad
                LEFT JOIN sku_master sm
                  ON (COALESCE(TRIM(ad.sku), '') <> '' AND ad.sku = sm.sku)
                  OR (COALESCE(TRIM(ad.sku), '') = '' AND COALESCE(TRIM(ad.item_id), '') <> '' AND ad.item_id = sm.product_id)
                WHERE ad.report_date BETWEEN ? AND ?
                  AND COALESCE(ad.source_file, '') NOT LIKE '%KeywordPerformance%'
                  AND COALESCE(NULLIF(TRIM(ad.sku), ''), sm.sku, '') <> ''
            """
            params: list[Any] = [self._date_text(start_day), self._date_text(end_day)]
            if store_code:
                sql += " AND ad.store_code = ?"
                params.append(store_code)
            if report_group:
                sql += " AND COALESCE(sm.product_group, '') = ?"
                params.append(report_group)
            sql += " GROUP BY ad.store_code, COALESCE(NULLIF(TRIM(ad.sku), ''), sm.sku)"
            cursor.execute(sql, params)
            rows: dict[tuple[str, str], dict[str, Any]] = {}
            for raw in cursor.fetchall():
                rows[self._key(raw["store_code"], raw["resolved_sku"])] = {"ad_spend": self._safe_float(raw["ad_spend"]), "ad_sales": self._safe_float(raw["ad_sales"]), "ad_orders": self._safe_float(raw["ad_orders"])}
            return rows
        finally:
            conn.close()

    def _load_refund_metrics(self, start_day: date, end_day: date, store_code: str, report_group: str) -> dict[tuple[str, str], dict[str, Any]]:
        conn = get_readonly_connection()
        try:
            cursor = conn.cursor()
            sql = """
                SELECT
                    rr.store_code,
                    rr.sku,
                    ROUND(SUM(COALESCE(rr.total_refund_amount, 0)), 2) AS refund_amount,
                    ROUND(SUM(COALESCE(rr.quantity, 0)), 2) AS refund_units,
                    COUNT(DISTINCT rr.return_order_id || '|' || rr.return_order_line_number) AS refund_order_count,
                    GROUP_CONCAT(DISTINCT COALESCE(rr.return_reason, '')) AS refund_reasons
                FROM return_order_reasons rr
                LEFT JOIN sku_master sm
                  ON sm.sku = rr.sku
                WHERE DATE(COALESCE(NULLIF(rr.return_order_date, ''), SUBSTR(rr.status_time, 1, 10))) BETWEEN ? AND ?
                  AND COALESCE(TRIM(rr.sku), '') <> ''
            """
            params: list[Any] = [self._date_text(start_day), self._date_text(end_day)]
            if store_code:
                sql += " AND rr.store_code = ?"
                params.append(store_code)
            if report_group:
                sql += " AND COALESCE(sm.product_group, '') = ?"
                params.append(report_group)
            sql += " GROUP BY rr.store_code, rr.sku"
            cursor.execute(sql, params)
            rows: dict[tuple[str, str], dict[str, Any]] = {}
            for raw in cursor.fetchall():
                rows[self._key(raw["store_code"], raw["sku"])] = {"refund_amount": self._safe_float(raw["refund_amount"]), "refund_units": self._safe_float(raw["refund_units"]), "refund_order_count": self._safe_int(raw["refund_order_count"]), "refund_reasons": self._safe_str(raw["refund_reasons"])}
            return rows
        finally:
            conn.close()

    def _load_created_shipment_rows(self) -> dict[tuple[str, str], float]:
        shipping_dir = Path("shipping")
        if not shipping_dir.exists():
            return {}
        shipments: dict[tuple[str, str], float] = defaultdict(float)
        for workbook_path in shipping_dir.glob("*.xlsx"):
            if not any(keyword.lower() in workbook_path.name.lower() for keyword in self.SHIPMENT_KEYWORDS):
                continue
            try:
                workbook = load_workbook(workbook_path, read_only=True, data_only=True)
            except Exception:
                continue
            for worksheet in workbook.worksheets:
                rows = worksheet.iter_rows(values_only=True)
                try:
                    headers = [self._safe_str(value).lower() for value in next(rows)]
                except StopIteration:
                    continue
                sku_idx = self._find_header_index(headers, {"sku", "seller sku"})
                qty_idx = self._find_header_index(headers, {"qty", "quantity", "plan qty", "shipment qty", "发货数量", "计划数量"})
                store_idx = self._find_header_index(headers, {"store", "store code", "店铺", "店铺编码"})
                if sku_idx is None or qty_idx is None:
                    continue
                for row in rows:
                    sku = self._safe_str(row[sku_idx] if sku_idx < len(row) else "")
                    qty = self._safe_float(row[qty_idx] if qty_idx < len(row) else 0)
                    raw_store = self._safe_str(row[store_idx] if store_idx is not None and store_idx < len(row) else "")
                    store_key = self._extract_store_code(raw_store)
                    if sku and qty > 0:
                        shipments[self._key(store_key, sku)] += qty
        return dict(shipments)

    @staticmethod
    def _find_header_index(headers: list[str], alias_set: set[str]) -> int | None:
        for idx, header in enumerate(headers):
            if header in alias_set:
                return idx
        return None

    @staticmethod
    def _extract_store_code(value: str) -> str:
        value = str(value or "").strip()
        if "(" in value and ")" in value:
            return value.split("(")[-1].split(")")[0].strip()
        return value

    def _infer_brand(self, sku: str, config: ReplenishmentConfig) -> str:
        exact = config.get("brand_map", sku, "")
        if exact:
            return exact
        for prefix, brand in config.values.get("brand_prefix", {}).items():
            if sku.startswith(prefix):
                return brand
        return ""

    def _is_clearance_sku(self, sku: str, inventory: dict[str, Any], config: ReplenishmentConfig) -> bool:
        if config.get_bool("clearance_sku", sku, False):
            return True
        text = " ".join([self._safe_str(inventory.get("report_group")), self._safe_str(inventory.get("product_name")), self._safe_str(inventory.get("primary_category_path"))]).lower()
        return any(keyword.lower() in text for keyword in config.values.get("clearance_keyword", {}))

    def _build_variant_summary(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            group_id = self._safe_str(row.get("variant_group_id"))
            if group_id:
                grouped[group_id].append(row)
        summary: list[dict[str, Any]] = []
        for group_id, members in sorted(grouped.items()):
            substitution_risk = "Yes" if any("Stockout Impact" in self._safe_str(row.get("risk_tags")) for row in members) and any(row.get("trend_tag") == "Growth" for row in members) else "No"
            summary.append(
                {
                    "variant_group_id": group_id,
                    "sku_count": len(members),
                    "group_daily_sales": round(sum(self._safe_float(row.get("final_daily_sales")) for row in members), 2),
                    "group_inventory_qty": round(sum(self._safe_float(row.get("wfs_available_qty")) for row in members), 2),
                    "group_executable_ship_qty": round(sum(self._safe_float(row.get("rounded_ship_qty")) for row in members), 2),
                    "substitution_risk": substitution_risk,
                    "member_skus": ", ".join(sorted(self._safe_str(row.get("sku")) for row in members)),
                }
            )
        return summary

    def _apply_variant_substitution_flags(self, rows: list[dict[str, Any]], variant_summary: list[dict[str, Any]]) -> None:
        risky_groups = {row["variant_group_id"] for row in variant_summary if self._safe_str(row.get("substitution_risk")) == "Yes"}
        for row in rows:
            group_id = self._safe_str(row.get("variant_group_id"))
            if group_id and group_id in risky_groups:
                tags = self._safe_str(row.get("risk_tags"))
                existing_tags = tags.split(" | ") if tags else []
                row["risk_tags"] = " | ".join(self._dedupe_tags([*existing_tags, "替代需求"]))
                row["risk_reason"] = "；".join(self._dedupe_tags([row.get("risk_reason", ""), "父体内存在断货替代需求"]))

    def _build_risk_summary(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        buckets: list[dict[str, Any]] = []
        by_action: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            by_action[self._safe_str(row.get("suggested_action"))].append(row)
        for action, members in sorted(by_action.items()):
            buckets.append({"group_name": "suggested_action", "item_name": action, "sku_count": len(members), "notes": f"平均预测日销 {round(sum(self._safe_float(r.get('final_daily_sales')) for r in members) / max(len(members), 1), 2)}"})
        for level in ("High Stockout Risk", "Medium Stockout Risk", "Low Stockout Risk"):
            members = [row for row in rows if row.get("risk_level") == level]
            if members:
                buckets.append({"group_name": "risk_level", "item_name": level, "sku_count": len(members), "notes": "；".join(sorted({self._safe_str(row.get('suggested_action')) for row in members}))})
        relaxed_counts: dict[str, int] = defaultdict(int)
        block_counts: dict[str, int] = defaultdict(int)
        controlled_to_candidate = 0
        clearance_to_candidate = 0
        for row in rows:
            relaxed_counts[self._safe_str(row.get("relaxed_mode"))] += 1
            reasons = [item.strip() for item in self._safe_str(row.get("protect_sales_block_reasons")).split("|") if item.strip()]
            for reason in reasons:
                block_counts[reason] += 1
            if self._safe_str(row.get("strict_mode")) == "controlled_replenishment" and self._safe_str(row.get("relaxed_mode")) == "protect_sales_candidate":
                controlled_to_candidate += 1
            if self._safe_str(row.get("strict_mode")) == "clearance" and self._safe_str(row.get("relaxed_mode")) == "protect_sales_candidate":
                clearance_to_candidate += 1
        for mode in ("protect_sales_core", "protect_sales_candidate", "controlled_replenishment", "clearance_candidate", "clearance"):
            buckets.append({"group_name": "mode_summary", "item_name": mode, "sku_count": relaxed_counts.get(mode, 0), "notes": "relaxed mode count"})
        buckets.append({"group_name": "mode_change", "item_name": "controlled_to_candidate", "sku_count": controlled_to_candidate, "notes": "strict controlled -> relaxed candidate"})
        buckets.append({"group_name": "mode_change", "item_name": "clearance_to_candidate", "sku_count": clearance_to_candidate, "notes": "strict clearance -> relaxed candidate"})
        for reason, count in sorted(block_counts.items(), key=lambda item: (-item[1], item[0]))[:10]:
            buckets.append({"group_name": "protect_block_reason", "item_name": reason, "sku_count": count, "notes": "top protect-sales block reason"})
        return buckets

    def _build_mode_diagnosis(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        diagnosis_rows: list[dict[str, Any]] = []
        for row in rows:
            diagnosis_rows.append(
                {
                    "store": row.get("store", ""),
                    "report_group": row.get("report_group", ""),
                    "sku": row.get("sku", ""),
                    "product_name": row.get("product_name", ""),
                    "strict_mode": row.get("strict_mode", ""),
                    "strict_replenishment_mode": row.get("strict_replenishment_mode", ""),
                    "relaxed_mode": row.get("relaxed_mode", ""),
                    "mode_changed_flag": row.get("mode_changed_flag", ""),
                    "mode_change_reason": row.get("mode_change_reason", ""),
                    "manual_clearance_flag": row.get("manual_clearance_flag", ""),
                    "manual_discontinued_flag": row.get("manual_discontinued_flag", ""),
                    "do_not_replenish_flag": row.get("do_not_replenish_flag", ""),
                    "system_discontinued_suspected_flag": row.get("system_discontinued_suspected_flag", ""),
                    "clearance_candidate_flag": row.get("clearance_candidate_flag", ""),
                    "manual_review_required": row.get("manual_review_required", ""),
                    "protect_sales_eligible_flag": row.get("protect_sales_eligible_flag", ""),
                    "protect_sales_block_reasons": row.get("protect_sales_block_reasons", ""),
                    "data_quality_flags": row.get("data_quality_flags", ""),
                    "gross_margin_available_flag": row.get("gross_margin_available_flag", ""),
                    "refund_data_available_flag": row.get("refund_data_available_flag", ""),
                    "ad_data_available_flag": row.get("ad_data_available_flag", ""),
                    "sales_quality_score": row.get("sales_quality_score", 0),
                    "profit_quality_score": row.get("profit_quality_score", 0),
                    "refund_quality_score": row.get("refund_quality_score", 0),
                    "ad_quality_score": row.get("ad_quality_score", 0),
                    "final_protect_score": row.get("final_protect_score", 0),
                }
            )
        return diagnosis_rows

    def _build_diagnosis_crosstab(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        def has_reason(row: dict[str, Any], reason: str) -> bool:
            reasons = [item.strip() for item in self._safe_str(row.get("protect_sales_block_reasons")).split("|") if item.strip()]
            return reason in reasons

        combos = {
            "sales_not_enough + stockout_distorted": lambda row: has_reason(row, "sales_not_enough") and has_reason(row, "stockout_distorted"),
            "discontinued_flag + stockout_distorted": lambda row: has_reason(row, "discontinued_flag") and has_reason(row, "stockout_distorted"),
            "gross_margin_missing + sales_not_enough": lambda row: has_reason(row, "gross_margin_missing") and has_reason(row, "sales_not_enough"),
            "gross_margin_missing + stockout_distorted": lambda row: has_reason(row, "gross_margin_missing") and has_reason(row, "stockout_distorted"),
            "trend_declining + stockout_distorted": lambda row: has_reason(row, "trend_declining") and has_reason(row, "stockout_distorted"),
            "gross_margin_too_low + gross_margin_missing": lambda row: has_reason(row, "gross_margin_too_low") and has_reason(row, "gross_margin_missing"),
            "refund_rate_too_high + refund_order_count < 3": lambda row: has_reason(row, "refund_rate_too_high") and self._safe_int(row.get("refund_order_count")) < 3,
            "ad_efficiency_bad + ad_data_missing": lambda row: has_reason(row, "ad_efficiency_bad") and "ad_data_missing" in self._safe_str(row.get("data_quality_flags")),
        }
        return [{"combination": name, "sku_count": sum(1 for row in rows if matcher(row)), "notes": "mode diagnosis crosstab"} for name, matcher in combos.items()]

    def _build_mode_transition_summary(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        transitions = {
            "strict controlled -> relaxed protect_sales_core": lambda row: self._safe_str(row.get("strict_mode")) == "controlled_replenishment" and self._safe_str(row.get("relaxed_mode")) == "protect_sales_core",
            "strict controlled -> relaxed protect_sales_candidate": lambda row: self._safe_str(row.get("strict_mode")) == "controlled_replenishment" and self._safe_str(row.get("relaxed_mode")) == "protect_sales_candidate",
            "strict controlled -> relaxed controlled": lambda row: self._safe_str(row.get("strict_mode")) == "controlled_replenishment" and self._safe_str(row.get("relaxed_mode")) == "controlled_replenishment",
            "strict clearance -> relaxed clearance_candidate": lambda row: self._safe_str(row.get("strict_mode")) == "clearance" and self._safe_str(row.get("relaxed_mode")) == "clearance_candidate",
            "strict clearance -> relaxed controlled": lambda row: self._safe_str(row.get("strict_mode")) == "clearance" and self._safe_str(row.get("relaxed_mode")) == "controlled_replenishment",
            "strict clearance -> relaxed protect_sales_candidate": lambda row: self._safe_str(row.get("strict_mode")) == "clearance" and self._safe_str(row.get("relaxed_mode")) == "protect_sales_candidate",
            "strict clearance -> relaxed clearance": lambda row: self._safe_str(row.get("strict_mode")) == "clearance" and self._safe_str(row.get("relaxed_mode")) == "clearance",
        }
        return [{"transition": name, "sku_count": sum(1 for row in rows if matcher(row)), "notes": "strict vs relaxed mode transition"} for name, matcher in transitions.items()]

    def _score_sales_quality(self, adjusted_40d_units: float, adjusted_40d_daily_sales: float, stockout_days: int, last_14d_units: float) -> int:
        if adjusted_40d_units >= 20 or adjusted_40d_daily_sales >= 0.5:
            return 95
        if adjusted_40d_units >= 10 or adjusted_40d_daily_sales >= 0.25:
            return 75
        if last_14d_units > 0 or stockout_days > 0:
            return 55
        return 20

    def _score_profit_quality(self, gross_margin_available: bool, gross_margin_rate: float) -> int:
        if not gross_margin_available:
            return 60
        if gross_margin_rate >= 0.2:
            return 95
        if gross_margin_rate >= 0.15:
            return 80
        if gross_margin_rate >= 0.1:
            return 55
        return 25

    def _score_refund_quality(self, refund_data_available: bool, refund_rate: float, refund_order_count: int) -> int:
        if not refund_data_available:
            return 70
        if refund_order_count < 3:
            return 85
        if refund_rate < 0.05:
            return 95
        if refund_rate < 0.08:
            return 80
        if refund_rate < 0.12:
            return 60
        return 25

    def _score_ad_quality(self, ad_data_available: bool, ad_metrics: dict[str, Any]) -> int:
        if not ad_data_available:
            return 75
        if not ad_metrics.get("ad_driven"):
            return 90
        factor = self._safe_float(ad_metrics.get("factor"))
        if factor >= 0.9:
            return 70
        if factor >= 0.75:
            return 50
        return 25

    @staticmethod
    def _empty_sales_bucket() -> dict[str, Any]:
        return {"last_7d_units": 0.0, "last_14d_units": 0.0, "last_40d_units": 0.0, "last_7d_gmv": 0.0, "last_14d_gmv": 0.0, "last_40d_gmv": 0.0, "daily_sales_map": {}}

    @staticmethod
    def _empty_ad_bucket() -> dict[str, Any]:
        return {"ad_spend": 0.0, "ad_sales": 0.0, "ad_orders": 0.0}

    @staticmethod
    def _empty_refund_bucket() -> dict[str, Any]:
        return {"refund_amount": 0.0, "refund_units": 0.0, "refund_order_count": 0, "refund_reasons": ""}

    @staticmethod
    def _dedupe_tags(tags: list[str]) -> list[str]:
        normalized: list[str] = []
        for tag in tags:
            text = str(tag or "").strip()
            if text and text not in normalized:
                normalized.append(text)
        return normalized

    def _avg_price(self, gmv: Any, units: Any, fallback: Any = 0) -> float:
        units_value = self._safe_float(units)
        if units_value > 0:
            return self._safe_float(gmv) / units_value
        return self._safe_float(fallback)

    def _build_log_message(self, result: dict[str, Any], ad_metrics: dict[str, Any], refund_metrics: dict[str, Any], risk_metrics: dict[str, Any]) -> str:
        return (
            f"{result.get('sku')} | mode {result.get('replenishment_mode')} | "
            f"sales {round(self._safe_float(result.get('final_daily_sales')), 2)}/day | "
            f"stockout {result.get('stockout_days', 0)}d | ad {round(ad_metrics['factor'], 2)} | "
            f"refund {round(refund_metrics['factor'], 2)} | action {risk_metrics['suggested_action']} | "
            f"target {round(self._safe_float(result.get('target_coverage_days')), 1)}d | "
            f"ship {round(self._safe_float(result.get('rounded_ship_qty')), 2)}"
        )
