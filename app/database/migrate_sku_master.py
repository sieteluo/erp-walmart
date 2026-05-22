import re

from app.models.db import get_connection
from app.utils.audit_logger import write_audit_report
from app.utils.db_backup import create_db_backup
from app.utils.logger import get_logger

logger = get_logger("migrate_sku_master")


def migrate_sku_master():
    create_db_backup("migrate_sku_master", once_key="migrate_sku_master")
    conn = get_connection()
    try:
        cursor = conn.cursor()

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS sku_master (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                store TEXT,
                sku TEXT NOT NULL UNIQUE,
                parent_sku TEXT,
                product_id TEXT,
                variant_group_id TEXT,
                primary_category_path TEXT,
                product_name TEXT,
                product_name_en TEXT,
                product_name_cn TEXT,
                product_group TEXT,
                exchange_rate REAL DEFAULT 0,
                sale_price_usd REAL DEFAULT 0,
                volume TEXT,
                weight_kg REAL DEFAULT 0,
                package_length_in REAL DEFAULT 0,
                package_width_in REAL DEFAULT 0,
                package_height_in REAL DEFAULT 0,
                product_weight_lb REAL DEFAULT 0,
                chargeable_weight_lb REAL DEFAULT 0,
                product_cost_rmb REAL DEFAULT 0,
                product_cost_usd REAL DEFAULT 0,
                first_leg_usd REAL DEFAULT 0,
                platform_commission_rate REAL DEFAULT 0,
                monthly_storage_usd REAL DEFAULT 0,
                transaction_fee_usd REAL DEFAULT 0,
                base_cost_usd REAL DEFAULT 0,
                wfs_fee_usd REAL DEFAULT 0,
                seller_tail_shipping_usd REAL DEFAULT 0,
                wfs_total_cost_usd REAL DEFAULT 0,
                seller_total_cost_usd REAL DEFAULT 0,
                tax_usd REAL DEFAULT 0,
                total_cost_usd REAL DEFAULT 0,
                gross_profit_usd REAL DEFAULT 0,
                offer_start_date TEXT,
                reviews_count INTEGER DEFAULT 0,
                average_rating REAL DEFAULT 0,
                primary_image_url TEXT,
                item_page_url TEXT,
                platform_gross_margin REAL DEFAULT 0,
                gross_profit_rmb REAL DEFAULT 0,
                ad_rate REAL DEFAULT 0,
                return_rate REAL DEFAULT 0,
                net_margin REAL DEFAULT 0,
                net_profit_rmb REAL DEFAULT 0,
                is_active INTEGER DEFAULT 1,
                created_at TEXT,
                updated_at TEXT
            )
            """
        )

        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_sku_master_sku
            ON sku_master(sku)
            """
        )

        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_sku_master_product_id
            ON sku_master(product_id)
            """
        )

        existing_columns = {
            row["name"]
            for row in cursor.execute("PRAGMA table_info(sku_master)").fetchall()
        }
        if "store" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN store TEXT")
        if "parent_sku" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN parent_sku TEXT")
        if "product_name_en" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN product_name_en TEXT")
        if "product_name_cn" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN product_name_cn TEXT")
        if "variant_group_id" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN variant_group_id TEXT")
        if "primary_category_path" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN primary_category_path TEXT")
        if "product_group" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN product_group TEXT")
        if "listing_quality_score" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN listing_quality_score REAL DEFAULT 0")
        if "content_discoverability_score" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN content_discoverability_score REAL DEFAULT 0")
        if "offer_score" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN offer_score REAL DEFAULT 0")
        if "rating_review_score" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN rating_review_score REAL DEFAULT 0")
        if "shipping_score" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN shipping_score REAL DEFAULT 0")
        if "price_score" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN price_score REAL DEFAULT 0")
        if "publish_instock_score" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN publish_instock_score REAL DEFAULT 0")
        if "listing_issue_count" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN listing_issue_count INTEGER DEFAULT 0")
        if "listing_issue_summary" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN listing_issue_summary TEXT")
        if "listing_quality_store_code" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN listing_quality_store_code TEXT")
        if "listing_quality_updated_at" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN listing_quality_updated_at TEXT")
        if "offer_start_date" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN offer_start_date TEXT")
        if "reviews_count" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN reviews_count INTEGER DEFAULT 0")
        if "average_rating" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN average_rating REAL DEFAULT 0")
        if "primary_image_url" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN primary_image_url TEXT")
        if "item_page_url" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN item_page_url TEXT")
        if "package_length_in" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN package_length_in REAL DEFAULT 0")
        if "package_width_in" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN package_width_in REAL DEFAULT 0")
        if "package_height_in" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN package_height_in REAL DEFAULT 0")
        if "product_weight_lb" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN product_weight_lb REAL DEFAULT 0")
        if "chargeable_weight_lb" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN chargeable_weight_lb REAL DEFAULT 0")
        if "base_cost_usd" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN base_cost_usd REAL DEFAULT 0")
        if "seller_tail_shipping_usd" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN seller_tail_shipping_usd REAL DEFAULT 0")
        if "wfs_total_cost_usd" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN wfs_total_cost_usd REAL DEFAULT 0")
        if "seller_total_cost_usd" not in existing_columns:
            cursor.execute("ALTER TABLE sku_master ADD COLUMN seller_total_cost_usd REAL DEFAULT 0")

        cursor.execute(
            """
            SELECT COUNT(1)
            FROM (
                SELECT 1
                FROM sku_master
                WHERE COALESCE(TRIM(sku), '') <> ''
                GROUP BY sku
                HAVING COUNT(*) > 1
            )
            """
        )
        duplicate_groups = int(cursor.fetchone()[0] or 0)

        if duplicate_groups == 0:
            cursor.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_sku_master_unique_sku
                ON sku_master(sku)
                """
            )
        else:
            cursor.execute(
                """
                SELECT sku,
                       COUNT(*) AS duplicate_count,
                       MIN(created_at) AS earliest_created_at,
                       MAX(updated_at) AS latest_updated_at
                FROM sku_master
                WHERE COALESCE(TRIM(sku), '') <> ''
                GROUP BY sku
                HAVING COUNT(*) > 1
                ORDER BY duplicate_count DESC, sku ASC
                LIMIT 200
                """
            )
            audit_path = write_audit_report(
                "sku_master_duplicate_groups",
                {
                    "duplicate_group_count": duplicate_groups,
                    "sample_groups": [dict(row) for row in cursor.fetchall()],
                },
            )
            logger.warning("SKU 唯一性检查警告：存在 %s 组重复 SKU，已跳过唯一索引创建。审计清单：%s", duplicate_groups, audit_path)

        cursor.execute(
            """
            SELECT id, product_name, product_name_en, product_name_cn
            FROM sku_master
            """
        )
        updates = []
        for row in cursor.fetchall():
            row_id = row["id"]
            product_name = str(row["product_name"] or "").strip()
            product_name_en = str(row["product_name_en"] or "").strip()
            product_name_cn = str(row["product_name_cn"] or "").strip()
            if not product_name:
                continue
            if not product_name_cn and re.search(r"[\u4e00-\u9fff]", product_name):
                product_name_cn = product_name
            if not product_name_en and re.search(r"[A-Za-z]", product_name):
                product_name_en = product_name
            if product_name_en != str(row["product_name_en"] or "").strip() or product_name_cn != str(row["product_name_cn"] or "").strip():
                updates.append((product_name_en, product_name_cn, row_id))
        if updates:
            cursor.executemany(
                """
                UPDATE sku_master
                SET product_name_en = ?,
                    product_name_cn = ?
                WHERE id = ?
                """,
                updates,
            )

        conn.commit()
        logger.info("sku_master 表迁移完成")
    finally:
        conn.close()


if __name__ == "__main__":
    migrate_sku_master()
