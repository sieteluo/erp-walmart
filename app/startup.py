from __future__ import annotations

from app.database.init_db import init_database
from app.database.migrate_ad_data_dedup import migrate_ad_data_dedup
from app.database.migrate_ad_management import ensure_ad_management_tables
from app.database.migrate_import_log import migrate_import_log
from app.database.migrate_inventory_wfs import ensure_inventory_wfs_table
from app.database.migration_meta import ensure_migration_meta_table, run_migration_once
from app.database.migrate_operation_audit import migrate_operation_audit
from app.database.migrate_order_edit_fields import migrate_order_edit_fields
from app.database.migrate_order_index_cleanup import migrate_order_index_cleanup
from app.database.migrate_order_sync_log import migrate_order_sync_log
from app.database.migrate_order_totals import migrate_order_totals
from app.database.migrate_orders_uniqueness import migrate_orders_uniqueness
from app.database.migrate_replenishment_config import init_replenishment_config
from app.database.migrate_seller_tail_shipping_cost import migrate_seller_tail_shipping_cost
from app.database.migrate_sku_cost_breakdown import migrate_sku_cost_breakdown
from app.database.migrate_sku_seller_tail_shipping import migrate_sku_seller_tail_shipping
from app.database.migrate_sku_packaging_fields import migrate_sku_packaging_fields
from app.database.migrate_sku_master import migrate_sku_master
from app.utils.logger import get_logger

_STARTUP_MIGRATIONS_DONE = False


def run_startup_migrations() -> None:
    global _STARTUP_MIGRATIONS_DONE
    if _STARTUP_MIGRATIONS_DONE:
        return

    logger = get_logger("startup")
    logger.info("Starting startup schema initialization and migrations.")

    init_database()
    ensure_migration_meta_table()

    startup_migrations = (
        ("startup.migrate_sku_master.v1", migrate_sku_master),
        ("startup.migrate_orders_uniqueness.v1", migrate_orders_uniqueness),
        ("startup.ensure_inventory_wfs_table.v1", ensure_inventory_wfs_table),
        ("startup.ensure_ad_management_tables.v1", ensure_ad_management_tables),
        ("startup.migrate_ad_data_dedup.v1", migrate_ad_data_dedup),
        ("startup.migrate_import_log.v1", migrate_import_log),
        ("startup.migrate_order_edit_fields.v1", migrate_order_edit_fields),
        ("startup.migrate_order_index_cleanup.v1", migrate_order_index_cleanup),
        ("startup.migrate_order_sync_log.v1", migrate_order_sync_log),
        ("startup.migrate_operation_audit.v1", migrate_operation_audit),
        ("startup.migrate_order_totals.v1", migrate_order_totals),
        ("startup.migrate_seller_tail_shipping_cost.v1", migrate_seller_tail_shipping_cost),
        ("startup.migrate_sku_seller_tail_shipping.v1", migrate_sku_seller_tail_shipping),
        ("startup.migrate_sku_cost_breakdown.v1", migrate_sku_cost_breakdown),
        ("startup.migrate_sku_packaging_fields.v1", migrate_sku_packaging_fields),
        ("startup.migrate_replenishment_config.v1", init_replenishment_config),
    )
    for migration_key, migration_func in startup_migrations:
        executed = run_migration_once(migration_key, migration_func)
        if executed:
            logger.info("Executed startup migration: %s", migration_key)

    _STARTUP_MIGRATIONS_DONE = True
    logger.info("Startup schema initialization and migrations completed.")
