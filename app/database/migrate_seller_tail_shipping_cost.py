from app.models.db import get_connection
from app.utils.db_backup import create_db_backup
from app.utils.logger import get_logger

logger = get_logger("migrate_seller_tail_shipping_cost")


def migrate_seller_tail_shipping_cost():
    create_db_backup("migrate_seller_tail_shipping_cost", once_key="migrate_seller_tail_shipping_cost")
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(orders)")
        columns = {str(row["name"]) for row in cursor.fetchall()}

        if "seller_tail_shipping_usd" not in columns:
            cursor.execute("ALTER TABLE orders ADD COLUMN seller_tail_shipping_usd REAL DEFAULT 0")
            logger.info("orders table added column seller_tail_shipping_usd")

        conn.commit()
        logger.info("seller tail shipping migration completed")
    finally:
        conn.close()


if __name__ == "__main__":
    migrate_seller_tail_shipping_cost()
