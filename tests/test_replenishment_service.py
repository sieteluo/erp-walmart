from __future__ import annotations

import unittest

from app.services.replenishment_service import ReplenishmentConfig, ReplenishmentService


class ReplenishmentServiceTests(unittest.TestCase):
    def setUp(self):
        self.service = ReplenishmentService()
        self.config = ReplenishmentConfig(
            values={
                "global": {
                    "lead_time_days": "60",
                    "shipment_interval_days": "14",
                    "target_coverage_stable": "75",
                    "target_coverage_growth": "85",
                    "target_coverage_low": "55",
                    "target_coverage_declining": "40",
                    "target_coverage_new": "45",
                    "target_coverage_clearance": "15",
                    "target_coverage_discontinued": "0",
                    "allow_clearance_replenishment": "0",
                },
                "refund_reason_keyword": {
                    "quality": "quality",
                    "size": "size",
                    "missing": "missing",
                },
            }
        )

    def _base_record(self) -> dict:
        return {
            "store": "Walmart-US",
            "store_code": "WM_US_001",
            "report_group": "garden",
            "sku": "TESTSKU",
            "product_name": "Garden Fence",
            "variant_group_id": "",
            "last_7d_units": 35.0,
            "last_14d_units": 56.0,
            "last_40d_units": 120.0,
            "last_7d_gmv": 700.0,
            "last_14d_gmv": 1120.0,
            "last_40d_gmv": 2400.0,
            "wfs_available_qty": 40.0,
            "wfs_inbound_qty": 10.0,
            "created_shipment_qty": 0.0,
            "overseas_warehouse_qty": 120.0,
            "domestic_available_qty": 60.0,
            "carton_qty": 10.0,
            "offer_start_date": "2026-01-01",
            "gross_margin_rate": 0.25,
            "sale_price_usd": 20.0,
            "ad_spend": 50.0,
            "ad_sales": 300.0,
            "ad_orders": 12.0,
            "refund_units": 2.0,
            "refund_order_count": 2,
            "refund_reasons": "",
            "clearance_flag": False,
            "manual_allow_replenish": False,
            "manual_discontinued_flag": False,
            "daily_sales_map": {
                "2026-05-01": 3,
                "2026-05-02": 4,
                "2026-05-03": 4,
                "2026-05-04": 3,
                "2026-05-05": 3,
                "2026-05-06": 5,
            },
            "ad_data_available_flag": "Y",
            "refund_data_available_flag": "Y",
            "gross_margin_available_flag": "Y",
        }

    def test_normal_sku_is_relaxed_core(self):
        result = self.service.analyze_sku_record(self._base_record(), [], 60, self.config)
        self.assertEqual(result["strict_mode"], "protect_sales")
        self.assertEqual(result["relaxed_mode"], "protect_sales_core")
        self.assertEqual(result["protect_sales_eligible_flag"], "Y")

    def test_stockout_distorted_can_move_into_candidate(self):
        record = self._base_record()
        record.update(
            {
                "last_7d_units": 1.2,
                "last_14d_units": 2.4,
                "last_40d_units": 9.0,
                "last_7d_gmv": 24.0,
                "last_14d_gmv": 48.0,
                "last_40d_gmv": 180.0,
                "wfs_available_qty": 0.0,
                "daily_sales_map": {
                    "2026-05-01": 0.6,
                    "2026-05-04": 0.6,
                },
            }
        )
        snapshots = [
            {"snapshot_date": "2026-05-01", "available_units": 3},
            {"snapshot_date": "2026-05-02", "available_units": 0},
            {"snapshot_date": "2026-05-03", "available_units": 0},
            {"snapshot_date": "2026-05-04", "available_units": 3},
        ]
        result = self.service.analyze_sku_record(record, snapshots, 60, self.config)
        self.assertEqual(result["strict_mode"], "controlled_replenishment")
        self.assertEqual(result["relaxed_mode"], "protect_sales_candidate")
        self.assertEqual(result["mode_changed_flag"], "Y")
        self.assertIn("stockout_distorted", result["protect_sales_block_reasons"])

    def test_system_discontinued_suspected_does_not_force_clearance_in_diagnosis(self):
        diagnosis = self.service.diagnose_protect_sales(
            result={
                "adjusted_40d_units": 24,
                "gross_margin_rate": 0.18,
                "gross_margin_available_flag": "Y",
                "refund_data_available_flag": "N",
                "ad_data_available_flag": "N",
                "refund_order_count": 0,
                "stockout_days": 3,
                "healthy_daily_sales": 1.2,
                "last_14d_units": 6,
                "wfs_available_qty": 0,
                "total_coverage_days": 0,
                "clearance_flag": False,
                "manual_discontinued_flag": False,
            },
            adjusted_40d_daily_sales=0.6,
            final_daily_sales=0.0,
            trend_tag="Declining",
            ad_metrics={"factor": 1.0, "ad_driven": False},
            refund_metrics={"refund_rate": 0.0, "high_refund_quality_flag": False},
            strict_mode="clearance",
        )
        self.assertEqual(diagnosis["relaxed_mode"], "protect_sales_core")
        self.assertTrue(diagnosis["system_discontinued_suspected_flag"])
        self.assertFalse(diagnosis["manual_discontinued_flag"])

    def test_manual_discontinued_stays_clearance(self):
        diagnosis = self.service.diagnose_protect_sales(
            result={
                "adjusted_40d_units": 50,
                "gross_margin_rate": 0.2,
                "gross_margin_available_flag": "Y",
                "refund_data_available_flag": "Y",
                "ad_data_available_flag": "Y",
                "refund_order_count": 0,
                "stockout_days": 0,
                "healthy_daily_sales": 1.5,
                "last_14d_units": 20,
                "wfs_available_qty": 30,
                "total_coverage_days": 20,
                "clearance_flag": False,
                "manual_discontinued_flag": True,
            },
            adjusted_40d_daily_sales=1.25,
            final_daily_sales=1.1,
            trend_tag="Stable",
            ad_metrics={"factor": 1.0, "ad_driven": False},
            refund_metrics={"refund_rate": 0.02, "high_refund_quality_flag": False},
            strict_mode="clearance",
        )
        self.assertEqual(diagnosis["relaxed_mode"], "clearance")

    def test_missing_margin_can_stay_candidate(self):
        record = self._base_record()
        record["gross_margin_rate"] = 0.0
        record["gross_margin_available_flag"] = "N"
        result = self.service.analyze_sku_record(record, [], 60, self.config)
        self.assertEqual(result["relaxed_mode"], "protect_sales_candidate")
        self.assertIn("gross_margin_missing", result["protect_sales_block_reasons"])
        self.assertEqual(result["suggested_action"], "候选补货，需补充毛利数据确认")

    def test_refund_small_sample_is_not_hard_block(self):
        record = self._base_record()
        record["refund_units"] = 20.0
        record["refund_order_count"] = 2
        result = self.service.analyze_sku_record(record, [], 60, self.config)
        self.assertIn("refund_rate_small_sample", result["data_quality_flags"])
        self.assertNotEqual(result["relaxed_mode"], "clearance")

    def test_build_diagnosis_crosstab(self):
        rows = [
            {
                "protect_sales_block_reasons": "sales_not_enough | stockout_distorted | gross_margin_missing",
                "data_quality_flags": "ad_data_missing",
                "refund_order_count": 1,
            },
            {
                "protect_sales_block_reasons": "trend_declining | stockout_distorted | ad_efficiency_bad",
                "data_quality_flags": "ad_data_missing",
                "refund_order_count": 4,
            },
        ]
        summary = {row["combination"]: row["sku_count"] for row in self.service._build_diagnosis_crosstab(rows)}
        self.assertEqual(summary["sales_not_enough + stockout_distorted"], 1)
        self.assertEqual(summary["gross_margin_missing + stockout_distorted"], 1)
        self.assertEqual(summary["trend_declining + stockout_distorted"], 1)
        self.assertEqual(summary["ad_efficiency_bad + ad_data_missing"], 1)


if __name__ == "__main__":
    unittest.main()
