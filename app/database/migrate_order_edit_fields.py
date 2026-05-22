from app.models.db import get_connection
from app.utils.db_backup import create_db_backup
from app.utils.logger import get_logger

logger = get_logger("migrate_order_edit_fields")


def migrate_order_edit_fields():
    create_db_backup("migrate_order_edit_fields", once_key="migrate_order_edit_fields")
    conn = get_connection()
    try:
        cursor = conn.cursor()

        try:
            cursor.execute("ALTER TABLE orders ADD COLUMN is_exception INTEGER DEFAULT 0")
            logger.info("orders 表已新增字段 is_exception")
        except Exception as e:
            logger.debug("is_exception 跳过: %s", e)

        try:
            cursor.execute("ALTER TABLE orders ADD COLUMN exception_remark TEXT")
            logger.info("orders 表已新增字段 exception_remark")
        except Exception as e:
            logger.debug("exception_remark 跳过: %s", e)

        conn.commit()
        logger.info("订单修正字段迁移完成")
    finally:
        conn.close()


if __name__ == "__main__":
    migrate_order_edit_fields()
