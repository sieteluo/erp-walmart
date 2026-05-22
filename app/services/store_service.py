import json
from datetime import datetime
from pathlib import Path

from app.models.db import get_connection, serialized_write
from app.utils.logger import get_logger
from config.settings import BASE_DIR


class StoreService:
    def __init__(self) -> None:
        self.logger = get_logger("store_service")
        self.store_config_path = BASE_DIR / "config" / "stores.json"

    def load_store_config(self) -> list[dict]:
        if not self.store_config_path.exists():
            raise FileNotFoundError(f"Store configuration file not found: {self.store_config_path}")

        with open(self.store_config_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        if not isinstance(data, list):
            raise ValueError("stores.json format is invalid: expected a list.")

        enabled_stores = []
        for item in data:
            if item.get("enabled", True):
                enabled_stores.append({
                    "store_code": str(item.get("store_code", "")).strip(),
                    "store_name": str(item.get("store_name", "")).strip(),
                    "platform": str(item.get("platform", "Walmart")).strip(),
                    "enabled": bool(item.get("enabled", True)),
                })

        return enabled_stores

    @serialized_write(lambda self: "sync_stores_to_db")
    def sync_stores_to_db(self) -> int:
        stores = self.load_store_config()
        conn = get_connection()

        try:
            cursor = conn.cursor()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            count = 0

            for store in stores:
                store_code = store["store_code"]
                store_name = store["store_name"]
                platform = store["platform"]
                is_enabled = 1 if store["enabled"] else 0

                if not store_code or not store_name:
                    continue

                cursor.execute(
                    "SELECT id FROM stores WHERE store_code = ?",
                    (store_code,)
                )
                exists = cursor.fetchone()

                if exists:
                    cursor.execute(
                        """
                        UPDATE stores
                        SET store_name = ?,
                            platform = ?,
                            is_enabled = ?,
                            updated_at = ?
                        WHERE store_code = ?
                        """,
                        (store_name, platform, is_enabled, now_str, store_code)
                    )
                else:
                    cursor.execute(
                        """
                        INSERT INTO stores (
                            store_code,
                            store_name,
                            platform,
                            is_enabled,
                            created_at,
                            updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (store_code, store_name, platform, is_enabled, now_str, now_str)
                    )

                count += 1

            conn.commit()
            self.logger.info(f"Store configuration sync completed: {count} stores.")
            return count

        except Exception:
            conn.rollback()
            self.logger.exception("Store configuration sync failed")
            raise
        finally:
            conn.close()

    def get_store_list(self) -> list[dict]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT store_code, store_name, platform, is_enabled
                FROM stores
                WHERE is_enabled = 1
                ORDER BY store_code
                """
            )
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()
