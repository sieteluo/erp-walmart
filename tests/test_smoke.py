from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import unittest
import json
from datetime import datetime, timedelta
from pathlib import Path

import app.database.init_db as init_db_mod
import app.database.migrate_inventory_wfs as migrate_inventory_wfs_mod
import app.models.db as db_mod
import app.startup as startup_mod
import app.utils.db_backup as db_backup_mod
import config.settings as settings
from app.database.migrate_ad_data_dedup import migrate_ad_data_dedup
from app.database.migrate_ad_management import ensure_ad_management_tables
from app.database.migrate_order_index_cleanup import migrate_order_index_cleanup
from app.database.migrate_order_totals import migrate_order_totals
from app.controllers.order_page_controller import OrderPageController
from app.services.dashboard_service import DashboardService
from app.services.alert_service import AlertService
from app.services.import_service import ImportService
from app.services.inventory_service import InventoryService
from app.services.order_sync_service import OrderSyncService
from app.services.store_service import StoreService
from app.ui.inventory_window import InventoryWindow
from app.ui.sku_analysis_window import SkuAnalysisWindow
from app.ui.display_name_map import field_label, text_label


class TempDbTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = tempfile.TemporaryDirectory(prefix="walmart_erp_tests_")
        self.temp_root = Path(self._temp_dir.name)
        self.original_cwd = Path.cwd()
        self._original_values = {
            "settings.DATA_DIR": settings.DATA_DIR,
            "settings.IMPORT_DIR": settings.IMPORT_DIR,
            "settings.EXPORT_DIR": settings.EXPORT_DIR,
            "settings.REPORT_DIR": settings.REPORT_DIR,
            "settings.BACKUP_DIR": settings.BACKUP_DIR,
            "settings.AUDIT_DIR": settings.AUDIT_DIR,
            "settings.DB_PATH": settings.DB_PATH,
            "settings.ALERT_CONFIG_PATH": settings.ALERT_CONFIG_PATH,
            "db_mod.DB_PATH": db_mod.DB_PATH,
            "init_db_mod.DB_PATH": init_db_mod.DB_PATH,
            "migrate_inventory_wfs_mod.DB_PATH": migrate_inventory_wfs_mod.DB_PATH,
            "db_backup_mod.DB_PATH": db_backup_mod.DB_PATH,
            "db_backup_mod.BACKUP_DIR": db_backup_mod.BACKUP_DIR,
            "startup_mod._STARTUP_MIGRATIONS_DONE": startup_mod._STARTUP_MIGRATIONS_DONE,
        }
        self._configure_temp_paths()
        db_backup_mod._PROCESS_BACKUP_KEYS.clear()
        startup_mod._STARTUP_MIGRATIONS_DONE = False

    def tearDown(self) -> None:
        os.chdir(self.original_cwd)
        settings.DATA_DIR = self._original_values["settings.DATA_DIR"]
        settings.IMPORT_DIR = self._original_values["settings.IMPORT_DIR"]
        settings.EXPORT_DIR = self._original_values["settings.EXPORT_DIR"]
        settings.REPORT_DIR = self._original_values["settings.REPORT_DIR"]
        settings.BACKUP_DIR = self._original_values["settings.BACKUP_DIR"]
        settings.AUDIT_DIR = self._original_values["settings.AUDIT_DIR"]
        settings.DB_PATH = self._original_values["settings.DB_PATH"]
        settings.ALERT_CONFIG_PATH = self._original_values["settings.ALERT_CONFIG_PATH"]
        db_mod.DB_PATH = self._original_values["db_mod.DB_PATH"]
        init_db_mod.DB_PATH = self._original_values["init_db_mod.DB_PATH"]
        migrate_inventory_wfs_mod.DB_PATH = self._original_values["migrate_inventory_wfs_mod.DB_PATH"]
        db_backup_mod.DB_PATH = self._original_values["db_backup_mod.DB_PATH"]
        db_backup_mod.BACKUP_DIR = self._original_values["db_backup_mod.BACKUP_DIR"]
        startup_mod._STARTUP_MIGRATIONS_DONE = self._original_values["startup_mod._STARTUP_MIGRATIONS_DONE"]
        db_backup_mod._PROCESS_BACKUP_KEYS.clear()
        self._temp_dir.cleanup()

    def _configure_temp_paths(self) -> None:
        data_dir = self.temp_root / "data"
        import_dir = data_dir / "imports"
        export_dir = data_dir / "exports"
        report_dir = data_dir / "reports"
        backup_dir = data_dir / "backups"
        audit_dir = data_dir / "audits"
        db_path = data_dir / "walmart_erp.db"
        alert_config_path = data_dir / "alert_config.json"

        for path in (data_dir, import_dir, export_dir, report_dir, backup_dir, audit_dir):
            path.mkdir(parents=True, exist_ok=True)

        settings.DATA_DIR = data_dir
        settings.IMPORT_DIR = import_dir
        settings.EXPORT_DIR = export_dir
        settings.REPORT_DIR = report_dir
        settings.BACKUP_DIR = backup_dir
        settings.AUDIT_DIR = audit_dir
        settings.DB_PATH = db_path
        settings.ALERT_CONFIG_PATH = alert_config_path

        db_mod.DB_PATH = db_path
        init_db_mod.DB_PATH = db_path
        migrate_inventory_wfs_mod.DB_PATH = db_path
        db_backup_mod.DB_PATH = db_path
        db_backup_mod.BACKUP_DIR = backup_dir

    @property
    def db_path(self) -> Path:
        return settings.DB_PATH

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn


class _StaticLabel:
    def __init__(self) -> None:
        self.value = ""

    def setText(self, value: str) -> None:
        self.value = value

    def text(self) -> str:
        return self.value


class _StaticInput:
    def __init__(self, value: str = "") -> None:
        self.value = value

    def text(self) -> str:
        return self.value


class _StaticCombo:
    def __init__(self, data="") -> None:
        self.data = data

    def currentData(self):
        return self.data


class _StaticCheck:
    def __init__(self, checked: bool = False) -> None:
        self.checked = checked

    def isChecked(self) -> bool:
        return self.checked


class _DeferredTaskRunner:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def run(self, fn, on_success, on_error, on_progress=None, on_finished=None) -> None:
        self.calls.append(
            {
                "fn": fn,
                "on_success": on_success,
                "on_error": on_error,
                "on_progress": on_progress,
                "on_finished": on_finished,
            }
        )


class SmokeTests(TempDbTestCase):
    def test_fresh_database_startup_chain(self) -> None:
        startup_mod._STARTUP_MIGRATIONS_DONE = False
        startup_mod.run_startup_migrations()

        conn = self.connect()
        try:
            tables = {
                row["name"]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            }
            self.assertIn("orders", tables)
            self.assertIn("order_items", tables)
            self.assertIn("migration_meta", tables)
            self.assertIn("ad_data", tables)

            migration_count = conn.execute("SELECT COUNT(*) AS c FROM migration_meta").fetchone()["c"]
            self.assertGreaterEqual(migration_count, 1)

            index_exists = conn.execute(
                """
                SELECT 1
                FROM sqlite_master
                WHERE type = 'index' AND name = 'idx_ad_data_unique_business_key'
                """
            ).fetchone()
            self.assertIsNotNone(index_exists)
        finally:
            conn.close()

    def test_managed_connection_applies_sqlite_pragmas(self) -> None:
        startup_mod.run_startup_migrations()
        conn = db_mod.get_connection()
        try:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
            self.assertEqual(conn.execute("PRAGMA synchronous").fetchone()[0], 1)
        finally:
            conn.close()

    def test_write_lock_blocks_parallel_writer(self) -> None:
        errors: list[str] = []

        def attempt_parallel_write():
            try:
                with db_mod.write_task("parallel_writer"):
                    pass
            except Exception as exc:
                errors.append(str(exc))

        with db_mod.write_task("primary_writer"):
            thread = threading.Thread(target=attempt_parallel_write)
            thread.start()
            thread.join()

        self.assertTrue(errors)
        self.assertIn("后台同步正在执行", errors[0])

    def test_serialized_write_decorator_rejects_parallel_task(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        results: list[str] = []

        class DecoratedWriter:
            @db_mod.serialized_write(lambda self, task_name: f"decorated:{task_name}")
            def run(self, task_name: str) -> str:
                entered.set()
                release.wait(timeout=2)
                return task_name

        writer = DecoratedWriter()

        def run_primary():
            results.append(writer.run("primary"))

        thread = threading.Thread(target=run_primary)
        thread.start()
        self.assertTrue(entered.wait(timeout=2))

        with self.assertRaises(db_mod.WriteTaskBusyError):
            writer.run("secondary")

        release.set()
        thread.join(timeout=2)
        self.assertEqual(results, ["primary"])

    def test_order_page_load_orders_uses_task_runner_without_sync_service_call(self) -> None:
        task_runner = _DeferredTaskRunner()
        status_label = _StaticLabel()
        service_called = {"value": False}

        class FakeOrderService:
            def get_order_list(self, **kwargs):
                service_called["value"] = True
                return []

        class FakeWindow:
            def __init__(self):
                self._orders_loading = False
                self.status_label = status_label
                self.task_runner = task_runner
                self.order_service = FakeOrderService()
                self.report_group_filter_combo = _StaticCombo("")
                self.search_input = _StaticInput("")
                self.order_table_controller = type("State", (), {"current_page": 1})()
                self.order_rows = []
                self.action_state = None

            def get_current_store(self):
                return "", ""

            def get_date_range(self):
                return "", ""

            def _set_order_actions_enabled(self, enabled: bool):
                self.action_state = enabled

        window = FakeWindow()
        controller = OrderPageController(window)
        controller.load_orders()

        self.assertTrue(window._orders_loading)
        self.assertFalse(service_called["value"])
        self.assertEqual(len(task_runner.calls), 1)
        self.assertEqual(window.action_state, False)
        self.assertTrue(status_label.text())

    def test_inventory_window_load_inventory_uses_task_runner_without_sync_query(self) -> None:
        task_runner = _DeferredTaskRunner()
        status_label = _StaticLabel()
        service_called = {"value": False}
        busy_states: list[tuple[bool, str]] = []

        class FakeInventoryService:
            def get_inventory_list(self, **kwargs):
                service_called["value"] = True
                return []

        window = InventoryWindow.__new__(InventoryWindow)
        window._inventory_loading = False
        window.quick_group_filter_combo = _StaticCombo("")
        window.risk_filter_combo = _StaticCombo("")
        window.movement_filter_combo = _StaticCombo("")
        window.store_filter_combo = _StaticCombo("")
        window.group_filter_combo = _StaticCombo("")
        window.keyword_input = _StaticInput("")
        window.restock_checkbox = _StaticCheck(False)
        window.show_hidden_zero_order_checkbox = _StaticCheck(False)
        window.high_stock_checkbox = _StaticCheck(False)
        window.new_checkbox = _StaticCheck(False)
        window.no_movement_checkbox = _StaticCheck(False)
        window.high_tacos_checkbox = _StaticCheck(False)
        window.low_profit_checkbox = _StaticCheck(False)
        window.low_listing_checkbox = _StaticCheck(False)
        window.manual_inbound_only_checkbox = _StaticCheck(False)
        window.inventory_service = FakeInventoryService()
        window.task_runner = task_runner
        window.status_label = status_label
        window._safe_float = lambda value: float(value or 0)
        window._should_highlight_missing_name = lambda row: False
        window._set_busy = lambda busy, text="": busy_states.append((busy, text))
        window.refresh_inventory_table = lambda: None
        window.inventory_rows = []
        window.inventory_table_controller = type("State", (), {"current_page": 1})()

        InventoryWindow.load_inventory(window)

        self.assertTrue(window._inventory_loading)
        self.assertFalse(service_called["value"])
        self.assertEqual(len(task_runner.calls), 1)
        self.assertTrue(busy_states)

    def test_sku_analysis_load_payload_async_uses_task_runner_without_sync_query(self) -> None:
        task_runner = _DeferredTaskRunner()
        status_label = _StaticLabel()
        service_called = {"value": False}

        class FakeSkuService:
            def get_sku_analysis_payload(self, scope, days):
                service_called["value"] = True
                return {}

        window = SkuAnalysisWindow.__new__(SkuAnalysisWindow)
        window._loading_payload = False
        window.status_label = status_label
        window.task_runner = task_runner
        window.service = FakeSkuService()
        window._current_sku_scope = lambda: "ALL"
        window._current_days = lambda: 30

        SkuAnalysisWindow.load_payload_async(window, refresh_skus=False)

        self.assertTrue(window._loading_payload)
        self.assertFalse(service_called["value"])
        self.assertEqual(len(task_runner.calls), 1)
        self.assertTrue(status_label.text())

    def test_config_paths_do_not_depend_on_cwd(self) -> None:
        other_dir = self.temp_root / "other_cwd"
        other_dir.mkdir(parents=True, exist_ok=True)
        os.chdir(other_dir)

        store_service = StoreService()
        import_service = ImportService()

        self.assertTrue(store_service.store_config_path.exists())
        self.assertTrue(import_service.mapping)
        self.assertIn("platform_order_id", import_service.mapping)

    def test_create_db_backup_applies_safe_retention_cleanup(self) -> None:
        init_db_mod.init_database()

        backup_dir = settings.BACKUP_DIR
        now = datetime.now()

        def write_backup(dt: datetime, reason: str, suffix: str = ".db") -> Path:
            path = backup_dir / f"{dt.strftime('%Y%m%d_%H%M%S')}_{reason}{suffix}"
            path.write_bytes(b"backup")
            return path

        oldest = write_backup(now - timedelta(days=20, minutes=3), "sync_orders_WM_US_001_3d")
        kept_old_1 = write_backup(now - timedelta(days=20, minutes=2), "sync_orders_WM_US_001_3d")
        kept_old_2 = write_backup(now - timedelta(days=20, minutes=1), "sync_orders_WM_US_001_3d")
        recent = write_backup(now - timedelta(days=2), "sync_orders_WM_US_001_3d")
        manual = backup_dir / "walmart_erp_before_manual_snapshot.db"
        manual.write_bytes(b"manual")
        journal = write_backup(now - timedelta(days=30), "sync_orders_WM_US_001_3d", ".db-journal")

        created_path = Path(db_backup_mod.create_db_backup("sync_orders_WM_US_001_3d"))

        self.assertTrue(created_path.exists())
        self.assertFalse(oldest.exists())
        self.assertTrue(kept_old_1.exists())
        self.assertTrue(kept_old_2.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(manual.exists())
        self.assertFalse(journal.exists())

        remaining_standard = sorted(
            path.name
            for path in backup_dir.glob("*.db")
            if path.name.endswith("_sync_orders_WM_US_001_3d.db")
        )
        self.assertEqual(len(remaining_standard), 4)
        self.assertIn(created_path.name, remaining_standard)

    def test_backup_cleanup_defaults_follow_settings(self) -> None:
        from app.utils.backup_cleanup import build_cleanup_plan

        plan = build_cleanup_plan(root=settings.BACKUP_DIR)
        self.assertEqual(plan["keep_recent_days"], settings.BACKUP_RETENTION_RECENT_DAYS)
        self.assertEqual(plan["keep_per_reason"], settings.BACKUP_RETENTION_PER_REASON)

    def test_display_name_map_returns_clean_labels(self) -> None:
        self.assertEqual(field_label("store_name"), "店铺")
        self.assertEqual(field_label("order_total_amount"), "订单总金额")
        self.assertEqual(field_label("ad_spend"), "广告花费")
        self.assertEqual(text_label("daily_review"), "SKU 异常复盘")

    def test_order_sync_summary_upsert_does_not_zero_existing_order_total(self) -> None:
        init_db_mod.init_database()

        conn = self.connect()
        try:
            conn.execute(
                """
                INSERT INTO orders (
                    store_code, store_name, platform_order_id, purchase_order_id,
                    order_type, payment_time, ship_deadline, ship_time, delivery_date,
                    customer_name, shipping_method, tracking_number, order_status,
                    order_total_amount, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "S1", "Store 1", "PO-1", "PUR-1", "SellerFulfilled", "2026-04-01 09:00:00",
                    "", "", "", "Alice", "WFS", "", "Created", 99.98, "2026-04-01 09:00:00", "2026-04-01 09:00:00",
                ),
            )
            conn.execute(
                """
                INSERT INTO order_items (
                    store_code, store_name, platform_order_id, line_no, sku, product_name,
                    unit_price, quantity, item_amount, carrier, tracking_number, ad_batch_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("S1", "Store 1", "PO-1", "1", "SKU1", "Item 1", 99.98, 1, 99.98, "", "", ""),
            )

            service = OrderSyncService()
            summary_order = service._build_summary_order(
                {
                    "purchaseOrderId": "PUR-1",
                    "customerOrderId": "PO-1",
                    "orderType": "SellerFulfilled",
                    "orderDateText": "2026-04-02 10:00:00",
                },
                "S1",
                "Store 1",
            )
            order_id, outcome = service._upsert_order_header(
                conn.cursor(),
                "S1",
                "Store 1",
                summary_order,
                "2026-04-02 10:00:00",
                source_module="test_order_sync_summary",
            )
            conn.commit()

            row = conn.execute(
                "SELECT order_total_amount FROM orders WHERE store_code = 'S1' AND platform_order_id = 'PO-1'"
            ).fetchone()
            self.assertEqual(order_id, "PO-1")
            self.assertEqual(outcome, "updated")
            self.assertEqual(row["order_total_amount"], 99.98)
        finally:
            conn.close()

    def test_dashboard_excludes_chinese_cancelled_orders(self) -> None:
        init_db_mod.init_database()

        conn = self.connect()
        try:
            conn.execute(
                """
                INSERT INTO orders (
                    store_code, store_name, platform_order_id, purchase_order_id,
                    order_type, payment_time, ship_deadline, ship_time, delivery_date,
                    customer_name, shipping_method, tracking_number, order_status,
                    order_total_amount, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "S1", "Store 1", "PO-CANCEL", "", "", "2026-04-26 12:00:00", "", "", "",
                    "Alice", "WFS", "", "已取消", 39.99, "2026-04-26 12:00:00", "2026-04-26 12:00:00",
                ),
            )
            conn.execute(
                """
                INSERT INTO order_items (
                    store_code, store_name, platform_order_id, line_no, sku, product_name,
                    unit_price, quantity, item_amount, carrier, tracking_number, ad_batch_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("S1", "Store 1", "PO-CANCEL", "1", "SKU1", "Item 1", 39.99, 1, 39.99, "", "", ""),
            )
            conn.commit()
        finally:
            conn.close()

        summary = DashboardService()._order_metrics("2026-04-26", "2026-04-26", "S1")
        self.assertEqual(summary["order_count"], 0)
        self.assertEqual(summary["gmv"], 0.0)

    def test_ad_data_dedup_migration_removes_duplicate_business_keys(self) -> None:
        init_db_mod.init_database()
        ensure_ad_management_tables()

        conn = self.connect()
        try:
            conn.executemany(
                """
                INSERT INTO ad_data (
                    batch_id, store_code, store_name, report_date, sku, item_id,
                    ad_spend, ad_sales, ad_orders, impressions, clicks,
                    campaign_name, campaign_id, ad_type, allocation_status,
                    source_file, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        "B1", "S1", "Store 1", "2026-04-01", "SKU1", "ITEM1",
                        10, 20, 1, 100, 5, "Campaign A", "C1", "auto", "", "a.xlsx", "2026-04-01 10:00:00",
                    ),
                    (
                        "B2", "S1", "Store 1", "2026-04-01", "SKU1", "ITEM1",
                        12, 22, 2, 120, 6, "Campaign A", "C1", "auto", "", "b.xlsx", "2026-04-01 11:00:00",
                    ),
                    (
                        "B3", "S1", "Store 1", "2026-04-01", "SKU2", "ITEM2",
                        5, 8, 1, 50, 3, "Campaign B", "C2", "auto", "", "c.xlsx", "2026-04-01 12:00:00",
                    ),
                ],
            )
            conn.commit()
        finally:
            conn.close()

        migrate_ad_data_dedup()

        conn = self.connect()
        try:
            duplicate_group_count = conn.execute(
                """
                SELECT COUNT(*)
                FROM (
                    SELECT 1
                    FROM ad_data
                    GROUP BY store_code, report_date, item_id, sku, campaign_id
                    HAVING COUNT(*) > 1
                )
                """
            ).fetchone()[0]
            remaining_rows = conn.execute("SELECT COUNT(*) FROM ad_data").fetchone()[0]
            latest_batch = conn.execute(
                """
                SELECT batch_id
                FROM ad_data
                WHERE store_code = 'S1' AND report_date = '2026-04-01'
                  AND item_id = 'ITEM1' AND sku = 'SKU1' AND campaign_id = 'C1'
                """
            ).fetchone()[0]
            index_exists = conn.execute(
                """
                SELECT 1
                FROM sqlite_master
                WHERE type = 'index' AND name = 'idx_ad_data_unique_business_key'
                """
            ).fetchone()

            self.assertEqual(duplicate_group_count, 0)
            self.assertEqual(remaining_rows, 2)
            self.assertEqual(latest_batch, "B2")
            self.assertIsNotNone(index_exists)
        finally:
            conn.close()

    def test_order_total_backfill_migration_corrects_dirty_totals(self) -> None:
        init_db_mod.init_database()

        conn = self.connect()
        try:
            conn.execute(
                """
                INSERT INTO orders (
                    store_code, store_name, platform_order_id, purchase_order_id,
                    order_type, payment_time, ship_deadline, ship_time, delivery_date,
                    customer_name, shipping_method, tracking_number, order_status,
                    order_total_amount, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "S1", "Store 1", "PO-2", "", "", "2026-04-01", "", "", "",
                    "Alice", "WFS", "", "Created", 0, "2026-04-01 09:00:00", "",
                ),
            )
            conn.executemany(
                """
                INSERT INTO order_items (
                    store_code, store_name, platform_order_id, line_no, sku, product_name,
                    unit_price, quantity, item_amount, carrier, tracking_number, ad_batch_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    ("S1", "Store 1", "PO-2", "1", "SKU1", "Item 1", 5.0, 1, 5.0, "", "", ""),
                    ("S1", "Store 1", "PO-2", "2", "SKU2", "Item 2", 7.5, 1, 7.5, "", "", ""),
                ],
            )
            conn.commit()
        finally:
            conn.close()

        updated_count = migrate_order_totals()

        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT order_total_amount, updated_at FROM orders WHERE store_code = 'S1' AND platform_order_id = 'PO-2'"
            ).fetchone()
            self.assertEqual(updated_count, 1)
            self.assertEqual(row["order_total_amount"], 12.5)
            self.assertTrue(row["updated_at"])
        finally:
            conn.close()

    def test_schema_does_not_define_redundant_store_order_unique_constraint(self) -> None:
        schema_text = (Path(__file__).resolve().parents[1] / "app" / "database" / "schema.sql").read_text(encoding="utf-8")
        self.assertNotIn("UNIQUE(store_code, platform_order_id)", schema_text)
        self.assertNotIn("idx_orders_unique_store_platform", schema_text)
        self.assertIn("idx_orders_unique_platform", schema_text)

    def test_inventory_snapshot_is_only_captured_when_today_is_missing(self) -> None:
        startup_mod.run_startup_migrations()
        service = DashboardService()
        today = service._date_text(service._today())
        updated_at = f"{today} 10:00:00"
        conn = self.connect()
        try:
            conn.execute(
                """
                INSERT INTO inventory_wfs (
                    store_code, store_name, sku, item_id, product_name_cn,
                    available_units, reserved_units, inbound_units, total_available_qty, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("S1", "Store 1", "SKU1", "ITEM1", "Item 1", 10, 0, 2, 10, updated_at),
            )
            conn.commit()
        finally:
            conn.close()

        first_created = service.ensure_inventory_snapshot_for_today()
        second_created = service.ensure_inventory_snapshot_for_today()

        self.assertTrue(first_created)
        self.assertFalse(second_created)

        conn = self.connect()
        try:
            row_count = conn.execute(
                "SELECT COUNT(*) FROM inventory_daily_snapshot WHERE snapshot_date = ?",
                (today,),
            ).fetchone()[0]
            self.assertGreaterEqual(row_count, 1)
        finally:
            conn.close()

    def test_wfs_inventory_sync_deducts_arrived_inbound_units(self) -> None:
        startup_mod.run_startup_migrations()
        conn = self.connect()
        try:
            conn.execute(
                """
                INSERT INTO inventory_wfs (
                    store_code, store_name, sku, item_id, product_name_cn,
                    available_units, reserved_units, inbound_units, total_available_qty, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("S1", "Store 1", "SKU1", "ITEM1", "Item 1", 20, 0, 30, 20, "2026-04-01 10:00:00"),
            )
            conn.commit()
        finally:
            conn.close()

        class FakeApiService:
            def get_store_config(self, store_code: str) -> dict:
                return {"store_code": store_code}

            def fetch_wfs_inventory(self, config: dict, progress_callback=None) -> list[dict]:
                return [
                    {
                        "sku": "SKU1",
                        "shipNodes": [
                            {
                                "shipNodeType": "WFSFulfilled",
                                "availToSellQty": 35,
                                "onHandQty": 35,
                            }
                        ],
                    }
                ]

        service = InventoryService()
        service.api_service = FakeApiService()
        result = service.sync_wfs_inventory_from_api("S1", "Store 1")

        conn = self.connect()
        try:
            row = conn.execute(
                "SELECT available_units, inbound_units, total_available_qty FROM inventory_wfs WHERE store_code = 'S1' AND sku = 'SKU1'"
            ).fetchone()
            self.assertTrue(result["success"])
            self.assertEqual(row["available_units"], 35)
            self.assertEqual(row["inbound_units"], 15)
            self.assertEqual(row["total_available_qty"], 35)
        finally:
            conn.close()

    def test_arrived_inbound_deduction_never_goes_negative(self) -> None:
        service = InventoryService()

        self.assertEqual(
            service._deduct_arrived_inbound_units({"available_units": 10, "inbound_units": 5}, 25),
            0,
        )
        self.assertEqual(
            service._deduct_arrived_inbound_units({"available_units": 10, "inbound_units": 5}, 8),
            5,
        )

    def test_dashboard_trends_profit_does_not_double_count_ad_spend(self) -> None:
        init_db_mod.init_database()
        ensure_ad_management_tables()
        service = DashboardService()
        today = service._date_text(service._today())
        timestamp = f"{today} 12:00:00"

        conn = self.connect()
        try:
            conn.execute(
                """
                INSERT INTO sku_master (
                    sku, product_id, total_cost_usd, exchange_rate, net_profit_rmb, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                ("SKU1", "ITEM1", 30.0, 7.0, 0.0, timestamp, timestamp),
            )
            conn.execute(
                """
                INSERT INTO orders (
                    store_code, store_name, platform_order_id, purchase_order_id,
                    order_type, payment_time, ship_deadline, ship_time, delivery_date,
                    customer_name, shipping_method, tracking_number, order_status,
                    order_total_amount, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "S1", "Store 1", "PO-PROFIT", "", "", timestamp, "", "", "",
                    "Alice", "WFS", "", "Created", 100.0, timestamp, timestamp,
                ),
            )
            conn.execute(
                """
                INSERT INTO order_items (
                    store_code, store_name, platform_order_id, line_no, sku, product_name,
                    unit_price, quantity, item_amount, carrier, tracking_number, ad_cost, ad_batch_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("S1", "Store 1", "PO-PROFIT", "1", "SKU1", "Item 1", 100.0, 1, 100.0, "", "", 10.0, ""),
            )
            conn.execute(
                """
                INSERT INTO ad_data (
                    batch_id, store_code, store_name, report_date, sku, item_id,
                    ad_spend, ad_sales, ad_orders, impressions, clicks,
                    campaign_name, campaign_id, ad_type, allocation_status, source_file, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("B1", "S1", "Store 1", today, "SKU1", "ITEM1", 10.0, 100.0, 1, 100, 10, "C1", "CID1", "auto", "", "a.xlsx", timestamp),
            )
            conn.commit()
        finally:
            conn.close()

        trends = service.get_dashboard_trends(store_scope="S1", days=1)
        self.assertEqual(len(trends), 1)
        self.assertEqual(trends[0]["profit"], 60.0)
        self.assertEqual(trends[0]["ad_spend"], 10.0)

    def test_alert_service_detects_daily_metric_anomalies(self) -> None:
        init_db_mod.init_database()
        ensure_ad_management_tables()
        dashboard = DashboardService()
        alert_service = AlertService()
        dashboard._ensure_inventory_snapshot_schema()
        today = dashboard._today()
        days = [today - timedelta(days=offset) for offset in range(8, 0, -1)]

        conn = self.connect()
        try:
            conn.execute(
                """
                INSERT INTO sku_master (
                    sku, product_id, total_cost_usd, exchange_rate, net_profit_rmb, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                ("SKU1", "ITEM1", 20.0, 7.0, 0.0, "2026-01-01 00:00:00", "2026-01-01 00:00:00"),
            )

            for idx, day in enumerate(days, start=1):
                day_text = day.strftime("%Y-%m-%d")
                is_latest = idx == len(days)
                order_count = 3 if is_latest else 10
                order_amount = 40.0 if is_latest else 100.0
                ad_spend = 60.0 if is_latest else 120.0
                ad_sales = 60.0 if is_latest else 500.0
                oos_risk = 8 if is_latest else 2
                for order_idx in range(order_count):
                    order_id = f"{day_text}-O{order_idx}"
                    timestamp = f"{day_text} 12:{order_idx:02d}:00"
                    conn.execute(
                        """
                        INSERT INTO orders (
                            store_code, store_name, platform_order_id, purchase_order_id,
                            order_type, payment_time, ship_deadline, ship_time, delivery_date,
                            customer_name, shipping_method, tracking_number, order_status,
                            order_total_amount, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            "S1", "Store 1", order_id, "", "SellerFulfilled", timestamp, "", "", "",
                            "Alice", "Ground", "TRK", "Created", order_amount, timestamp, timestamp,
                        ),
                    )
                    conn.execute(
                        """
                        INSERT INTO order_items (
                            store_code, store_name, platform_order_id, line_no, sku, product_name,
                            unit_price, quantity, item_amount, carrier, tracking_number, ad_cost, ad_batch_id
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        ("S1", "Store 1", order_id, "1", "SKU1", "Item 1", order_amount, 1, order_amount, "", "TRK", 0.0, ""),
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
                        f"B{idx}", "S1", "Store 1", day_text, "SKU1", "ITEM1",
                        ad_spend, ad_sales, 1, 100, 10, "Campaign", "CID1", "auto", "", "a.xlsx", f"{day_text} 18:00:00",
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO inventory_daily_snapshot (
                        snapshot_date, store_code, sku, available_units, inbound_units,
                        total_inbound_units, is_oos_risk, is_high_stock, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (day_text, "S1", "SKU1", 20.0, 5.0, 5.0, oos_risk, 1, f"{day_text} 20:00:00"),
                )
            conn.commit()
        finally:
            conn.close()

        payload = alert_service.get_alert_payload(store_scope="S1", limit=12)
        titles = {row["title"] for row in payload["alerts"]}
        self.assertIn("订单量异常下滑", titles)
        self.assertIn("GMV 异常下滑", titles)
        self.assertIn("TACOS 异常抬升", titles)
        self.assertGreaterEqual(payload["summary"]["high"] + payload["summary"]["medium"], 1)

    def test_alert_service_detects_overdue_tracking_orders(self) -> None:
        init_db_mod.init_database()
        alert_service = AlertService()
        overdue_time = (datetime.now() - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")

        conn = self.connect()
        try:
            conn.execute(
                """
                INSERT INTO orders (
                    store_code, store_name, platform_order_id, purchase_order_id,
                    order_type, payment_time, ship_deadline, ship_time, delivery_date,
                    customer_name, shipping_method, tracking_number, order_status,
                    order_total_amount, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "S1", "Store 1", "PO-OVERDUE", "", "SellerFulfilled", overdue_time, "", "", "",
                    "Alice", "Ground", "", "Created", 20.0, overdue_time, overdue_time,
                ),
            )
            conn.commit()
        finally:
            conn.close()

        payload = alert_service.get_alert_payload(store_scope="S1", limit=12)
        titles = {row["title"] for row in payload["alerts"]}
        self.assertIn("超 2 天未上传物流单号", titles)

    def test_alert_service_creates_default_config_file(self) -> None:
        init_db_mod.init_database()
        self.assertFalse(settings.ALERT_CONFIG_PATH.exists())

        service = AlertService()
        config = service.load_config()

        self.assertTrue(settings.ALERT_CONFIG_PATH.exists())
        self.assertIn("change_rules", config)
        self.assertIn("operational_rules", config)
        saved = json.loads(settings.ALERT_CONFIG_PATH.read_text(encoding="utf-8"))
        self.assertIn("orders_drop", saved["change_rules"])
        self.assertIn("overdue_tracking", saved["operational_rules"])

    def test_alert_service_uses_overridden_config_thresholds(self) -> None:
        init_db_mod.init_database()
        service = AlertService()
        service.save_config(
            {
                "operational_rules": {
                    "overdue_tracking": {
                        "enabled": True,
                        "medium_min": 2,
                        "high_min": 4,
                    }
                }
            }
        )
        overdue_time = (datetime.now() - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")

        conn = self.connect()
        try:
            conn.execute(
                """
                INSERT INTO orders (
                    store_code, store_name, platform_order_id, purchase_order_id,
                    order_type, payment_time, ship_deadline, ship_time, delivery_date,
                    customer_name, shipping_method, tracking_number, order_status,
                    order_total_amount, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "S1", "Store 1", "PO-ONLY1", "", "SellerFulfilled", overdue_time, "", "", "",
                    "Alice", "Ground", "", "Created", 20.0, overdue_time, overdue_time,
                ),
            )
            conn.commit()
        finally:
            conn.close()

        payload = service.get_alert_payload(store_scope="S1", limit=12)
        titles = {row["title"] for row in payload["alerts"]}
        self.assertNotIn("超 2 天未上传物流单号", titles)

    def test_order_index_cleanup_drops_redundant_named_index_only(self) -> None:
        init_db_mod.init_database()
        conn = self.connect()
        try:
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_unique_store_platform
                ON orders(store_code, platform_order_id)
                """
            )
            conn.commit()
        finally:
            conn.close()

        migrate_order_index_cleanup()

        conn = self.connect()
        try:
            indexes = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'orders'"
                )
            }
            self.assertIn("idx_orders_unique_platform", indexes)
            self.assertNotIn("idx_orders_unique_store_platform", indexes)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
