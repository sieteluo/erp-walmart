from __future__ import annotations

from datetime import timedelta
import unittest

import app.database.init_db as init_db_mod
from app.database.migrate_ad_management import ensure_ad_management_tables
import app.startup as startup_mod
from app.services.daily_feishu_summary_service import DailyFeishuSummaryService
from app.services.dashboard_service import DashboardService
from tests.test_smoke import TempDbTestCase


class DailyFeishuSummaryServiceTests(TempDbTestCase):
    def test_build_message_includes_store_daily_and_inventory_metrics(self) -> None:
        startup_mod.run_startup_migrations()
        ensure_ad_management_tables()
        dashboard = DashboardService()
        today = dashboard._today()
        yesterday = today - timedelta(days=1)
        yesterday_text = yesterday.strftime("%Y-%m-%d")
        yesterday_timestamp = f"{yesterday_text} 12:00:00"

        conn = self.connect()
        try:
            conn.execute(
                """
                INSERT INTO stores (
                    store_code, store_name, platform, is_enabled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                ("WM_US_001", "Walmart-YM", "Walmart", 1, yesterday_timestamp, yesterday_timestamp),
            )
            conn.execute(
                """
                INSERT INTO sku_master (
                    sku, product_id, product_name_cn, product_group, total_cost_usd, gross_profit_usd,
                    listing_quality_score, exchange_rate, net_profit_rmb, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("SKU1", "ITEM1", "Garden Fence", "Garden", 20.0, 30.0, 82.0, 7.0, 70.0, yesterday_timestamp, yesterday_timestamp),
            )
            conn.execute(
                """
                INSERT INTO sku_master (
                    sku, product_id, product_name_cn, product_group, total_cost_usd, gross_profit_usd,
                    listing_quality_score, exchange_rate, net_profit_rmb, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("SKU2", "ITEM2", "Loss Item", "Garden", 20.0, 30.0, 82.0, 7.0, -70.0, yesterday_timestamp, yesterday_timestamp),
            )
            conn.execute(
                """
                INSERT INTO orders (
                    store_code, store_name, platform_order_id, purchase_order_id,
                    order_type, payment_time, ship_deadline, ship_time, delivery_date,
                    customer_name, shipping_method, tracking_number, order_status,
                    is_exception, order_total_amount, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "WM_US_001", "Walmart-YM", "PO-1", "", "WFS", yesterday_timestamp, "", "", "",
                    "Alice", "Ground", "TRK1", "Created", 1, 100.0, yesterday_timestamp, yesterday_timestamp,
                ),
            )
            conn.execute(
                """
                INSERT INTO order_items (
                    store_code, store_name, platform_order_id, line_no, sku, product_name,
                    unit_price, quantity, item_amount, carrier, tracking_number, ad_cost, ad_batch_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("WM_US_001", "Walmart-YM", "PO-1", "1", "SKU1", "Garden Fence", 100.0, 1, 100.0, "", "TRK1", 5.0, ""),
            )
            conn.execute(
                """
                INSERT INTO orders (
                    store_code, store_name, platform_order_id, purchase_order_id,
                    order_type, payment_time, ship_deadline, ship_time, delivery_date,
                    customer_name, shipping_method, tracking_number, order_status,
                    is_exception, order_total_amount, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "WM_US_001", "Walmart-YM", "PO-LOSS", "", "WFS", yesterday_timestamp, "", "", "",
                    "Bob", "Ground", "TRK2", "Created", 0, 10.0, yesterday_timestamp, yesterday_timestamp,
                ),
            )
            conn.execute(
                """
                INSERT INTO order_items (
                    store_code, store_name, platform_order_id, line_no, sku, product_name,
                    unit_price, quantity, item_amount, carrier, tracking_number, ad_cost, ad_batch_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("WM_US_001", "Walmart-YM", "PO-LOSS", "1", "SKU2", "Loss Item", 10.0, 1, 10.0, "", "TRK2", 0.0, ""),
            )
            conn.execute(
                """
                INSERT INTO inventory_wfs (
                    store_code, store_name, sku, item_id, product_name_cn,
                    available_units, reserved_units, inbound_units, total_available_qty,
                    daily_units_sold, sales_group, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "WM_US_001", "Walmart-YM", "SKU1", "ITEM1", "Garden Fence",
                    2.0, 0.0, 0.0, 2.0, 1.0, "高销量", yesterday_timestamp,
                ),
            )
            conn.execute(
                """
                INSERT INTO ad_data (
                    batch_id, store_code, store_name, report_date, sku, item_id,
                    ad_spend, ad_sales, ad_orders, impressions, clicks,
                    campaign_name, campaign_id, ad_type, allocation_status, source_file, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "B1", "WM_US_001", "Walmart-YM", yesterday_text, "SKU1", "ITEM1",
                    5.0, 100.0, 1.0, 100.0, 10.0, "Campaign 1", "CID1", "auto", "", "ad.xlsx", yesterday_timestamp,
                ),
            )
            conn.commit()
        finally:
            conn.close()

        service = DailyFeishuSummaryService()
        payload = service.build_summary_payload(anchor_date=today)
        message = service.build_message(payload)

        self.assertEqual(payload["business_date"], yesterday_text)
        self.assertEqual(payload["totals"]["orders"], 2)
        self.assertEqual(payload["totals"]["loss_order_count"], 1)
        self.assertIn("Walmart 店铺每日摘要", message)
        self.assertIn("Walmart-YM (WM_US_001)", message)
        self.assertIn("昨日订单 2", message)
        self.assertIn("昨日GMV: $110.00", message)
        self.assertIn("近7天TACOS 4.55%", message)
        self.assertIn("当前可售 2", message)
        self.assertIn("亏损订单: 1 单 | 订单号: PO-LOSS($-10.00)", message)
        self.assertIn("断货风险SKU明细: [Garden] Garden Fence (SKU1)", message)


if __name__ == "__main__":
    unittest.main()
