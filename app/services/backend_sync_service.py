from __future__ import annotations

from typing import Callable
from datetime import datetime

from app.services.ad_auto_import_service import AdAutoImportService
from app.services.inventory_service import InventoryService
from app.services.order_sync_service import OrderSyncService
from app.services.store_service import StoreService


class BackendSyncService:
    ORDER_SYNC_LOOKBACK_DAYS = 45
    DASHBOARD_ORDER_SYNC_LOOKBACK_DAYS = 7
    DASHBOARD_ORDER_DETAIL_REFRESH_DAYS = 7
    DASHBOARD_RETURN_SYNC_LOOKBACK_DAYS = 7

    def __init__(self) -> None:
        self.store_service = StoreService()
        self.order_sync_service = OrderSyncService()
        self.ad_auto_import_service = AdAutoImportService()
        self.inventory_service = InventoryService()

    @staticmethod
    def _now_text() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def _emit(progress_callback: Callable[[dict], None] | None, step: str, message: str) -> None:
        if progress_callback:
            progress_callback({"step": step, "message": message, "time": BackendSyncService._now_text()})

    def _run_step(self, step: str, label: str, fn: Callable[[], dict], progress_callback=None) -> dict:
        self._emit(progress_callback, step, f"{label}...")
        try:
            result = fn() or {}
            message = result.get("message") or f"{label} completed."
            self._emit(progress_callback, step, message)
            return {"step": step, "label": label, "success": True, "message": message, "result": result}
        except Exception as exc:
            message = f"{label} failed: {exc}"
            self._emit(progress_callback, step, message)
            return {"step": step, "label": label, "success": False, "message": message, "result": {}}

    def sync_stores(self) -> dict:
        count = self.store_service.sync_stores_to_db()
        return {"success": True, "message": f"Store configuration synced: {count} stores.", "count": count}

    def sync_orders(
        self,
        progress_callback=None,
        days: int | None = None,
        detail_refresh_days: int | None = None,
        force_refresh_recent_details: bool = True,
        return_days: int | None = None,
    ) -> dict:
        order_days = int(days or self.ORDER_SYNC_LOOKBACK_DAYS)
        detail_days = int(detail_refresh_days or order_days)
        recent_return_days = int(return_days or order_days)
        stores = self.store_service.get_store_list()
        details = []
        failed_count = 0
        for index, store in enumerate(stores, start=1):
            store_code = str(store.get("store_code", "") or "")
            store_name = str(store.get("store_name", "") or "")
            self._emit(progress_callback, "orders", f"Syncing orders {index}/{len(stores)}: {store_name} ({store_code})")
            try:
                order_result = self.order_sync_service.sync_recent_orders(
                    store_code,
                    store_name,
                    days=order_days,
                    detail_refresh_days=detail_days,
                    force_refresh_recent_details=force_refresh_recent_details,
                    progress_callback=progress_callback,
                )
                return_result = self.order_sync_service.sync_recent_returns(
                    store_code,
                    store_name,
                    days=recent_return_days,
                    progress_callback=progress_callback,
                )
                message = f"{order_result.get('message', '')}; {return_result.get('message', '')}".strip("; ")
                details.append(
                    {
                        "store_code": store_code,
                        "success": True,
                        "message": message,
                        "result": {"orders": order_result, "returns": return_result},
                    }
                )
            except Exception as exc:
                failed_count += 1
                details.append({"store_code": store_code, "success": False, "message": str(exc), "result": {}})
        return {
            "success": failed_count == 0,
            "message": f"Order sync finished: {len(stores) - failed_count} succeeded, {failed_count} failed.",
            "details": details,
        }

    def sync_ads(self, progress_callback=None) -> dict:
        self._emit(progress_callback, "ads", "Scanning ad inbox...")
        result = self.ad_auto_import_service.auto_import_inbox()
        self._emit(progress_callback, "ads", result.get("message", "Ad sync completed."))
        return result

    def sync_inventory(self, progress_callback=None) -> dict:
        stores = self.store_service.get_store_list()
        details = []
        failed_count = 0
        for index, store in enumerate(stores, start=1):
            store_code = str(store.get("store_code", "") or "")
            store_name = str(store.get("store_name", "") or "")
            self._emit(progress_callback, "inventory", f"Syncing WFS inventory {index}/{len(stores)}: {store_name} ({store_code})")
            try:
                result = self.inventory_service.sync_wfs_inventory_from_api(store_code, store_name, progress_callback=progress_callback)
                details.append({"store_code": store_code, "success": True, "message": result.get("message", ""), "result": result})
            except Exception as exc:
                failed_count += 1
                details.append({"store_code": store_code, "success": False, "message": str(exc), "result": {}})
        return {
            "success": failed_count == 0,
            "message": f"Inventory sync finished: {len(stores) - failed_count} succeeded, {failed_count} failed.",
            "details": details,
        }

    @staticmethod
    def _count_success_details(result: dict) -> int:
        details = list(result.get("details", []) or [])
        return sum(1 for item in details if bool(item.get("success")))

    @staticmethod
    def _sum_new_orders(result: dict) -> int:
        details = list(result.get("details", []) or [])
        total_new = 0
        for item in details:
            nested = dict(item.get("result", {}) or {})
            order_result = dict(nested.get("orders", {}) or {})
            total_new += int(order_result.get("new_order_count", 0) or 0)
        return total_new

    @staticmethod
    def _sum_order_updates(result: dict) -> int:
        details = list(result.get("details", []) or [])
        total_updated = 0
        for item in details:
            nested = dict(item.get("result", {}) or {})
            order_result = dict(nested.get("orders", {}) or {})
            total_updated += int(order_result.get("updated_order_count", 0) or 0)
        return total_updated

    @staticmethod
    def _sum_detail_refreshes(result: dict) -> int:
        details = list(result.get("details", []) or [])
        total_refreshed = 0
        for item in details:
            nested = dict(item.get("result", {}) or {})
            order_result = dict(nested.get("orders", {}) or {})
            total_refreshed += int(order_result.get("api_detail_refresh_count", 0) or 0)
        return total_refreshed

    @staticmethod
    def _extract_ads_imported_count(result: dict) -> int:
        return int(result.get("imported_count", 0) or 0)

    def _build_dashboard_sync_summary(self, results: list[dict]) -> str:
        new_orders_synced = 0
        details_refreshed = 0
        ads_imported = 0
        inventory_synced = 0

        for step in results:
            step_name = str(step.get("step", "") or "")
            result = dict(step.get("result", {}) or {})
            if step_name == "orders":
                new_orders_synced = self._sum_new_orders(result)
                details_refreshed = self._sum_detail_refreshes(result)
            elif step_name == "ads":
                ads_imported = self._extract_ads_imported_count(result)
            elif step_name == "inventory":
                inventory_synced = self._count_success_details(result)

        return (
            f"new orders synced {new_orders_synced} | "
            f"details refreshed {details_refreshed} | "
            f"Ads: imported {ads_imported} | "
            f"Inventory: synced {inventory_synced} stores"
        )

    def refresh_derived_metrics(self) -> dict:
        # Derived fields are calculated on read. Inventory snapshots are captured here so
        # Dashboard daily inventory risk metrics can keep historical values going forward.
        from app.services.dashboard_service import DashboardService

        snapshot_result = DashboardService().capture_inventory_daily_snapshot()
        return {
            "success": True,
            "message": f"Derived metrics refreshed. {snapshot_result.get('message', '')}".strip(),
            "snapshot": snapshot_result,
        }

    def run_full_sync(self, progress_callback=None) -> dict:
        started_at = self._now_text()
        results = []
        self._emit(progress_callback, "start", "Backend sync started.")
        results.append(self._run_step("stores", "Syncing store configuration", self.sync_stores, progress_callback))
        results.append(self._run_step("orders", "Syncing orders", lambda: self.sync_orders(progress_callback), progress_callback))
        results.append(self._run_step("ads", "Syncing ads", lambda: self.sync_ads(progress_callback), progress_callback))
        results.append(self._run_step("inventory", "Refreshing inventory", lambda: self.sync_inventory(progress_callback), progress_callback))
        results.append(self._run_step("derived", "Refreshing derived metrics", self.refresh_derived_metrics, progress_callback))
        success = all(item["success"] for item in results)
        finished_at = self._now_text()
        message = "Backend sync completed." if success else "Backend sync completed with errors."
        self._emit(progress_callback, "done", message)
        return {
            "success": success,
            "current_step": "done",
            "message": message,
            "started_at": started_at,
            "last_sync_time": finished_at,
            "steps": results,
        }

    def run_dashboard_sync(self, progress_callback=None) -> dict:
        started_at = self._now_text()
        results = []
        self._emit(progress_callback, "start", "Dashboard backend sync started.")
        results.append(self._run_step("stores", "Syncing store configuration", self.sync_stores, progress_callback))
        results.append(
            self._run_step(
                "orders",
                "Syncing recent orders and pending details",
                lambda: self.sync_orders(
                    progress_callback,
                    days=self.DASHBOARD_ORDER_SYNC_LOOKBACK_DAYS,
                    detail_refresh_days=self.DASHBOARD_ORDER_DETAIL_REFRESH_DAYS,
                    force_refresh_recent_details=False,
                    return_days=self.DASHBOARD_RETURN_SYNC_LOOKBACK_DAYS,
                ),
                progress_callback,
            )
        )
        results.append(self._run_step("ads", "Syncing ads", lambda: self.sync_ads(progress_callback), progress_callback))
        results.append(self._run_step("inventory", "Refreshing inventory", lambda: self.sync_inventory(progress_callback), progress_callback))
        results.append(self._run_step("derived", "Refreshing derived metrics", self.refresh_derived_metrics, progress_callback))
        success = all(item["success"] for item in results)
        finished_at = self._now_text()
        summary_message = self._build_dashboard_sync_summary(results)
        message = summary_message if success else f"{summary_message} | Completed with errors"
        self._emit(progress_callback, "done", message)
        return {
            "success": success,
            "current_step": "done",
            "message": message,
            "started_at": started_at,
            "last_sync_time": finished_at,
            "steps": results,
        }
