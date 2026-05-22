from __future__ import annotations

from app.models.db import get_connection
from app.utils.db_backup import create_db_backup
from app.utils.logger import get_logger

logger = get_logger("migrate_ad_data_dedup")


def migrate_ad_data_dedup() -> None:
    create_db_backup("migrate_ad_data_dedup", once_key="migrate_ad_data_dedup")
    conn = get_connection()
    try:
        cursor = conn.cursor()
        table_exists = cursor.execute(
            """
            SELECT 1
            FROM sqlite_master
            WHERE type = 'table' AND name = 'ad_data'
            LIMIT 1
            """
        ).fetchone()
        if not table_exists:
            return

        cursor.execute("UPDATE ad_data SET item_id = '' WHERE item_id IS NULL")
        cursor.execute("UPDATE ad_data SET sku = '' WHERE sku IS NULL")
        cursor.execute("UPDATE ad_data SET campaign_id = '' WHERE campaign_id IS NULL")

        before_groups = int(
            cursor.execute(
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
            or 0
        )

        if before_groups:
            cursor.execute(
                """
                DELETE FROM ad_data
                WHERE id IN (
                    SELECT id
                    FROM (
                        SELECT
                            id,
                            ROW_NUMBER() OVER (
                                PARTITION BY store_code, report_date, item_id, sku, campaign_id
                                ORDER BY COALESCE(created_at, '') DESC, id DESC
                            ) AS rn
                        FROM ad_data
                    ) ranked
                    WHERE rn > 1
                )
                """
            )

        cursor.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_ad_data_unique_business_key
            ON ad_data(store_code, report_date, item_id, sku, campaign_id)
            """
        )
        conn.commit()

        after_groups = int(
            cursor.execute(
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
            or 0
        )
        if before_groups:
            logger.warning(
                "Deduplicated ad_data business-key groups: before=%s after=%s",
                before_groups,
                after_groups,
            )
    finally:
        conn.close()
