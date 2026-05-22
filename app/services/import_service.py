import json
import shutil
from datetime import datetime
from pathlib import Path

from app.models.db import ensure_orders_recipient_schema, get_connection, serialized_write
from app.services.import_log_service import ImportLogService
from app.services.operation_audit_service import OperationAuditService
from app.services.order_store_conflict_service import OrderStoreConflictService
from app.utils.db_backup import create_db_backup
from app.utils.excel_helper import read_table
from app.utils.logger import get_logger
from app.utils.sku_helper import normalize_sku_token
from config.settings import BASE_DIR, IMPORT_DIR


class ImportService:
    def __init__(self) -> None:
        self.logger = get_logger("import_service")
        self.mapping = self._load_mapping()
        self.import_log_service = ImportLogService()
        self.audit_service = OperationAuditService()
        self.conflict_service = OrderStoreConflictService()

    def _load_mapping(self) -> dict:
        mapping_path = BASE_DIR / "config" / "field_mapping.json"
        if not mapping_path.exists():
            raise FileNotFoundError(f"字段映射文件不存在: {mapping_path}")

        with open(mapping_path, "r", encoding="utf-8") as f:
            return json.load(f)

    @staticmethod
    def _find_column(df_columns, alias_list):
        normalized = {}
        for col in df_columns:
            key = str(col).strip().lower()
            normalized[key] = col

        for alias in alias_list:
            alias_key = str(alias).strip().lower()
            if alias_key in normalized:
                return normalized[alias_key]

        return None

    @staticmethod
    def _safe_str(value) -> str:
        if value is None:
            return ""
        text = str(value).strip()
        if text.lower() in ("nan", "nat"):
            return ""
        return text

    @staticmethod
    def _safe_int(value) -> int:
        try:
            if value in ("", None):
                return 0
            text = str(value).strip().replace(",", "")
            return int(float(text))
        except Exception:
            return 0

    @staticmethod
    def _safe_float(value) -> float:
        try:
            if value in ("", None):
                return 0.0
            text = str(value).strip().replace("$", "").replace(",", "").replace("%", "")
            if text == "":
                return 0.0
            return float(text)
        except Exception:
            return 0.0

    @classmethod
    def _has_input_value(cls, value) -> bool:
        return cls._safe_str(value) != ""

    @classmethod
    def _merge_text(cls, new_value, old_value):
        return new_value if cls._has_input_value(new_value) else cls._safe_str(old_value)

    @classmethod
    def _merge_int(cls, raw_value, parsed_value, old_value):
        return parsed_value if cls._has_input_value(raw_value) else cls._safe_int(old_value)

    @classmethod
    def _merge_float(cls, raw_value, parsed_value, old_value):
        return parsed_value if cls._has_input_value(raw_value) else cls._safe_float(old_value)

    def _load_dataframe(self, file_path: str):
        df = read_table(file_path)
        df = df.fillna("")
        return df

    def _resolve_columns(self, df):
        col_platform_order_id = self._find_column(
            df.columns, self.mapping["platform_order_id"]
        )
        if not col_platform_order_id:
            raise ValueError("Platform order ID column was not recognized: Order#")

        resolved = {
            "platform_order_id": col_platform_order_id,
            "purchase_order_id": self._find_column(
                df.columns, self.mapping.get("purchase_order_id", [])
            ),
            "payment_time": self._find_column(
                df.columns, self.mapping.get("payment_time", [])
            ),
            "ship_deadline": self._find_column(
                df.columns, self.mapping.get("ship_deadline", [])
            ),
            "delivery_date": self._find_column(
                df.columns, self.mapping.get("delivery_date", [])
            ),
            "customer_name": self._find_column(
                df.columns, self.mapping.get("customer_name", [])
            ),
            "recipient_phone": self._find_column(
                df.columns, self.mapping.get("recipient_phone", []) + self.mapping.get("phone", [])
            ),
            "address1": self._find_column(
                df.columns, self.mapping.get("address1", []) + self.mapping.get("shipping_address", [])
            ),
            "address2": self._find_column(
                df.columns, self.mapping.get("address2", [])
            ),
            "city": self._find_column(
                df.columns, self.mapping.get("city", [])
            ),
            "state": self._find_column(
                df.columns, self.mapping.get("state", [])
            ),
            "postal_code": self._find_column(
                df.columns, self.mapping.get("postal_code", []) + self.mapping.get("zip_code", [])
            ),
            "country": self._find_column(
                df.columns, self.mapping.get("country", [])
            ),
            "line_no": self._find_column(
                df.columns, self.mapping.get("line_no", [])
            ),
            "order_status": self._find_column(
                df.columns, self.mapping.get("order_status", [])
            ),
            "product_name": self._find_column(
                df.columns, self.mapping.get("product_name", [])
            ),
            "shipping_method": self._find_column(
                df.columns, self.mapping.get("shipping_method", [])
            ),
            "quantity": self._find_column(
                df.columns, self.mapping.get("quantity", [])
            ),
            "sku": self._find_column(
                df.columns, self.mapping.get("sku", [])
            ),
            "unit_price": self._find_column(
                df.columns, self.mapping.get("unit_price", [])
            ),
            "carrier": self._find_column(
                df.columns, self.mapping.get("carrier", [])
            ),
            "tracking_number": self._find_column(
                df.columns, self.mapping.get("tracking_number", [])
            ),
            "order_type": self._find_column(
                df.columns, self.mapping.get("order_type", [])
            ),
        }
        return resolved

    def _resolve_tracking_columns(self, df):
        order_aliases = ["Order#", "订单号", "平台单号", "订单编号", "Platform Order ID"]
        tracking_aliases = self.mapping.get("tracking_number", []) + ["跟踪号", "物流单号", "Tracking Number"]

        col_platform_order_id = self._find_column(df.columns, order_aliases)
        col_tracking_number = self._find_column(df.columns, tracking_aliases)

        if not col_platform_order_id:
            raise ValueError("Order ID column was not recognized. Expected one of: Order#, Order ID, Platform Order ID.")
        if not col_tracking_number:
            raise ValueError("Tracking number column was not recognized. Expected one of: Tracking Number, Tracking No., Logistics Tracking No.")

        return {
            "platform_order_id": col_platform_order_id,
            "tracking_number": col_tracking_number,
        }

    def _build_item_key(self, store_code: str, platform_order_id: str, line_no: str, sku: str):
        return (
            self._safe_str(store_code),
            self._safe_str(platform_order_id),
            self._safe_str(line_no),
            normalize_sku_token(sku),
        )

    def preview_import(self, file_path: str, store_code: str) -> dict:
        if not store_code:
            raise ValueError("Pre-check failed: store code cannot be empty.")

        df = self._load_dataframe(file_path)
        columns = self._resolve_columns(df)

        col_platform_order_id = columns["platform_order_id"]
        col_line_no = columns["line_no"]
        col_sku = columns["sku"]

        df["_platform_order_id"] = df[col_platform_order_id].apply(self._safe_str)
        df = df[df["_platform_order_id"] != ""]

        file_order_counts = df["_platform_order_id"].value_counts()
        duplicated_in_file = file_order_counts[file_order_counts > 1]

        platform_order_ids = df["_platform_order_id"].drop_duplicates().tolist()

        file_duplicate_item_keys = {}
        file_item_key_seen = set()

        for _, row in df.iterrows():
            platform_order_id = self._safe_str(row.get(col_platform_order_id, ""))
            line_no = self._safe_str(row.get(col_line_no, "")) if col_line_no else ""
            sku = normalize_sku_token(row.get(col_sku, "")) if col_sku else ""
            item_key = self._build_item_key(store_code, platform_order_id, line_no, sku)

            if item_key in file_item_key_seen:
                file_duplicate_item_keys[item_key] = file_duplicate_item_keys.get(item_key, 1) + 1
            else:
                file_item_key_seen.add(item_key)

        conn = get_connection()
        try:
            cursor = conn.cursor()
            existed_order_ids = []
            existed_item_keys = []

            for order_id in platform_order_ids:
                cursor.execute(
                    """
                    SELECT 1
                    FROM orders
                    WHERE store_code = ? AND platform_order_id = ?
                    LIMIT 1
                    """,
                    (store_code, order_id),
                )
                if cursor.fetchone():
                    existed_order_ids.append(order_id)

            for item_key in file_item_key_seen:
                cur_store_code, cur_platform_order_id, cur_line_no, cur_sku = item_key
                cursor.execute(
                    """
                    SELECT 1
                    FROM order_items
                    WHERE store_code = ?
                      AND platform_order_id = ?
                      AND line_no = ?
                      AND sku = ?
                    LIMIT 1
                    """,
                    (cur_store_code, cur_platform_order_id, cur_line_no, cur_sku),
                )
                if cursor.fetchone():
                    existed_item_keys.append(item_key)

            estimated_new_item_count = len(file_item_key_seen) - len(existed_item_keys)

            return {
                "total_rows": len(df),
                "total_platform_orders": len(platform_order_ids),
                "duplicated_in_file_count": len(duplicated_in_file),
                "duplicated_in_file_details": duplicated_in_file.to_dict(),
                "existed_in_db_count": len(existed_order_ids),
                "existed_in_db_details": existed_order_ids,
                "existed_item_count": len(existed_item_keys),
                "estimated_new_item_count": estimated_new_item_count,
                "estimated_update_item_count": len(existed_item_keys),
                "estimated_skip_item_count": 0,
                "recognized_columns": columns,
            }
        finally:
            conn.close()

    @serialized_write(lambda self, file_path, store_code, store_name: f"import_orders:{store_code}")
    def import_orders(self, file_path: str, store_code: str, store_name: str) -> dict:
        if not store_code or not store_name:
            raise ValueError("Import failed: store information cannot be empty.")

        try:
            ensure_orders_recipient_schema()
        except Exception as exc:
            raise ValueError(f"Failed to prepare order recipient fields: {exc}") from exc
        file_name = Path(file_path).name
        batch_id = datetime.now().strftime("%Y%m%d_%H%M%S")

        df = self._load_dataframe(file_path)
        columns = self._resolve_columns(df)

        backup_name = f"{batch_id}_{store_code}_{file_name}"
        shutil.copy(file_path, IMPORT_DIR / backup_name)

        col_platform_order_id = columns["platform_order_id"]
        col_purchase_order_id = columns["purchase_order_id"]
        col_payment_time = columns["payment_time"]
        col_ship_deadline = columns["ship_deadline"]
        col_delivery_date = columns["delivery_date"]
        col_customer_name = columns["customer_name"]
        col_recipient_phone = columns["recipient_phone"]
        col_address1 = columns["address1"]
        col_address2 = columns["address2"]
        col_city = columns["city"]
        col_state = columns["state"]
        col_postal_code = columns["postal_code"]
        col_country = columns["country"]
        col_line_no = columns["line_no"]
        col_order_status = columns["order_status"]
        col_product_name = columns["product_name"]
        col_shipping_method = columns["shipping_method"]
        col_quantity = columns["quantity"]
        col_sku = columns["sku"]
        col_unit_price = columns["unit_price"]
        col_carrier = columns["carrier"]
        col_tracking_number = columns["tracking_number"]
        col_order_type = columns["order_type"]

        normalized_rows = []
        platform_order_ids = set()
        for _, row in df.iterrows():
            platform_order_id = self._safe_str(row.get(col_platform_order_id, ""))
            if not platform_order_id:
                continue
            normalized = {
                "platform_order_id": platform_order_id,
                "purchase_order_id": self._safe_str(row.get(col_purchase_order_id, "")) if col_purchase_order_id else "",
                "payment_time": self._safe_str(row.get(col_payment_time, "")) if col_payment_time else "",
                "ship_deadline": self._safe_str(row.get(col_ship_deadline, "")) if col_ship_deadline else "",
                "delivery_date": self._safe_str(row.get(col_delivery_date, "")) if col_delivery_date else "",
                "customer_name": self._safe_str(row.get(col_customer_name, "")) if col_customer_name else "",
                "recipient_phone": self._safe_str(row.get(col_recipient_phone, "")) if col_recipient_phone else "",
                "address1": self._safe_str(row.get(col_address1, "")) if col_address1 else "",
                "address2": self._safe_str(row.get(col_address2, "")) if col_address2 else "",
                "city": self._safe_str(row.get(col_city, "")) if col_city else "",
                "state": self._safe_str(row.get(col_state, "")) if col_state else "",
                "postal_code": self._safe_str(row.get(col_postal_code, "")) if col_postal_code else "",
                "country": self._safe_str(row.get(col_country, "")) if col_country else "",
                "line_no": self._safe_str(row.get(col_line_no, "")) if col_line_no else "",
                "order_status": self._safe_str(row.get(col_order_status, "")) if col_order_status else "",
                "product_name": self._safe_str(row.get(col_product_name, "")) if col_product_name else "",
                "shipping_method": self._safe_str(row.get(col_shipping_method, "")) if col_shipping_method else "",
                "quantity": self._safe_int(row.get(col_quantity, 0)) if col_quantity else 0,
                "sku": normalize_sku_token(row.get(col_sku, "")) if col_sku else "",
                "unit_price": self._safe_float(row.get(col_unit_price, 0)) if col_unit_price else 0.0,
                "raw_quantity": row.get(col_quantity, 0) if col_quantity else "",
                "raw_unit_price": row.get(col_unit_price, 0) if col_unit_price else "",
                "carrier": self._safe_str(row.get(col_carrier, "")) if col_carrier else "",
                "tracking_number": self._safe_str(row.get(col_tracking_number, "")) if col_tracking_number else "",
                "order_type": self._safe_str(row.get(col_order_type, "")) if col_order_type else "",
                "raw_data": {str(key): self._safe_str(value) for key, value in row.items()},
            }
            normalized["item_amount"] = round(normalized["quantity"] * normalized["unit_price"], 2)
            normalized_rows.append(normalized)
            platform_order_ids.add(platform_order_id)

        create_db_backup(f"import_orders_{store_code}")

        conn = get_connection()
        inserted_orders = 0
        updated_orders = 0
        inserted_items = 0
        updated_items = 0
        conflict_orders = 0
        skipped_items = 0

        try:
            cursor = conn.cursor()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            touched_order_keys = set()
            platform_order_ids = sorted(platform_order_ids)
            before_orders = []
            before_items = []
            if platform_order_ids:
                placeholders = ",".join("?" for _ in platform_order_ids)
                cursor.execute(
                    f"""
                    SELECT *
                    FROM orders
                    WHERE store_code = ?
                      AND platform_order_id IN ({placeholders})
                    ORDER BY id ASC
                    """,
                    (store_code, *platform_order_ids),
                )
                before_orders = [dict(row) for row in cursor.fetchall()]
                cursor.execute(
                    f"""
                    SELECT *
                    FROM order_items
                    WHERE store_code = ?
                      AND platform_order_id IN ({placeholders})
                    ORDER BY id ASC
                    """,
                    (store_code, *platform_order_ids),
                )
                before_items = [dict(row) for row in cursor.fetchall()]
            existing_orders = {
                self._safe_str(row.get("platform_order_id")): dict(row)
                for row in before_orders
                if self._safe_str(row.get("platform_order_id"))
            }
            existing_items = {
                (
                    self._safe_str(row.get("platform_order_id")),
                    self._safe_str(row.get("line_no")),
                    normalize_sku_token(row.get("sku", "")),
                ): dict(row)
                for row in before_items
            }
            snapshot_id = self.audit_service.create_snapshot(
                module_name="order_management",
                operation_type="import_orders",
                target_id=store_code,
                batch_id=batch_id,
                store_code=store_code,
                payload={
                    "file_name": file_name,
                    "platform_order_ids": platform_order_ids,
                    "orders_before": before_orders,
                    "order_items_before": before_items,
                },
            )

            for normalized in normalized_rows:
                platform_order_id = normalized["platform_order_id"]
                purchase_order_id = normalized["purchase_order_id"]
                payment_time = normalized["payment_time"]
                ship_deadline = normalized["ship_deadline"]
                delivery_date = normalized["delivery_date"]
                customer_name = normalized["customer_name"]
                recipient_phone = normalized["recipient_phone"]
                address1 = normalized["address1"]
                address2 = normalized["address2"]
                city = normalized["city"]
                state = normalized["state"]
                postal_code = normalized["postal_code"]
                country = normalized["country"]
                line_no = normalized["line_no"]
                order_status = normalized["order_status"]
                product_name = normalized["product_name"]
                shipping_method = normalized["shipping_method"]
                quantity = normalized["quantity"]
                sku = normalized["sku"]
                unit_price = normalized["unit_price"]
                raw_unit_price = normalized["raw_unit_price"]
                raw_quantity = normalized["raw_quantity"]
                carrier = normalized["carrier"]
                tracking_number = normalized["tracking_number"]
                order_type = normalized["order_type"]
                item_amount = normalized["item_amount"]

                conflicting_order = self.conflict_service.find_cross_store_conflict(cursor, platform_order_id, store_code)
                if conflicting_order is not None:
                    self.conflict_service.record_conflict(
                        cursor=cursor,
                        platform_order_id=platform_order_id,
                        purchase_order_id=purchase_order_id,
                        existing_order=conflicting_order,
                        incoming_store_code=store_code,
                        incoming_store_name=store_name,
                        source_module="order_import",
                        source_batch_id=batch_id,
                        resolution="blocked",
                        detail={
                            "file_name": file_name,
                            "row_data": normalized["raw_data"],
                        },
                    )
                    conflict_orders += 1
                    skipped_items += 1
                    continue

                exists = existing_orders.get(platform_order_id)

                if exists:
                    existing_order = dict(exists)
                    cursor.execute(
                        """
                        UPDATE orders
                        SET store_name = ?,
                            purchase_order_id = ?,
                            order_type = ?,
                            payment_time = ?,
                            ship_deadline = ?,
                            delivery_date = ?,
                            customer_name = ?,
                            recipient_phone = ?,
                            address1 = ?,
                            address2 = ?,
                            city = ?,
                            state = ?,
                            postal_code = ?,
                            country = ?,
                            shipping_method = ?,
                            tracking_number = ?,
                            order_status = ?,
                            updated_at = ?
                        WHERE store_code = ? AND platform_order_id = ?
                        """,
                        (
                            self._merge_text(store_name, existing_order.get("store_name", "")),
                            self._merge_text(purchase_order_id, existing_order.get("purchase_order_id", "")),
                            self._merge_text(order_type, existing_order.get("order_type", "")),
                            self._merge_text(payment_time, existing_order.get("payment_time", "")),
                            self._merge_text(ship_deadline, existing_order.get("ship_deadline", "")),
                            self._merge_text(delivery_date, existing_order.get("delivery_date", "")),
                            self._merge_text(customer_name, existing_order.get("customer_name", "")),
                            self._merge_text(recipient_phone, existing_order.get("recipient_phone", "")),
                            self._merge_text(address1, existing_order.get("address1", "")),
                            self._merge_text(address2, existing_order.get("address2", "")),
                            self._merge_text(city, existing_order.get("city", "")),
                            self._merge_text(state, existing_order.get("state", "")),
                            self._merge_text(postal_code, existing_order.get("postal_code", "")),
                            self._merge_text(country, existing_order.get("country", "")),
                            self._merge_text(shipping_method, existing_order.get("shipping_method", "")),
                            self._merge_text(tracking_number, existing_order.get("tracking_number", "")),
                            self._merge_text(order_status, existing_order.get("order_status", "")),
                            now_str,
                            store_code,
                            platform_order_id,
                        ),
                    )
                    updated_orders += 1
                    existing_orders[platform_order_id] = {
                        **existing_order,
                        "store_name": self._merge_text(store_name, existing_order.get("store_name", "")),
                        "purchase_order_id": self._merge_text(purchase_order_id, existing_order.get("purchase_order_id", "")),
                        "order_type": self._merge_text(order_type, existing_order.get("order_type", "")),
                        "payment_time": self._merge_text(payment_time, existing_order.get("payment_time", "")),
                        "ship_deadline": self._merge_text(ship_deadline, existing_order.get("ship_deadline", "")),
                        "delivery_date": self._merge_text(delivery_date, existing_order.get("delivery_date", "")),
                        "customer_name": self._merge_text(customer_name, existing_order.get("customer_name", "")),
                        "recipient_phone": self._merge_text(recipient_phone, existing_order.get("recipient_phone", "")),
                        "address1": self._merge_text(address1, existing_order.get("address1", "")),
                        "address2": self._merge_text(address2, existing_order.get("address2", "")),
                        "city": self._merge_text(city, existing_order.get("city", "")),
                        "state": self._merge_text(state, existing_order.get("state", "")),
                        "postal_code": self._merge_text(postal_code, existing_order.get("postal_code", "")),
                        "country": self._merge_text(country, existing_order.get("country", "")),
                        "shipping_method": self._merge_text(shipping_method, existing_order.get("shipping_method", "")),
                        "tracking_number": self._merge_text(tracking_number, existing_order.get("tracking_number", "")),
                        "order_status": self._merge_text(order_status, existing_order.get("order_status", "")),
                    }
                else:
                    cursor.execute(
                        """
                        INSERT INTO orders (
                            store_code,
                            store_name,
                            platform_order_id,
                            purchase_order_id,
                            order_type,
                            payment_time,
                            ship_deadline,
                            ship_time,
                            delivery_date,
                            customer_name,
                            recipient_phone,
                            address1,
                            address2,
                            city,
                            state,
                            postal_code,
                            country,
                            shipping_method,
                            tracking_number,
                            order_status,
                            order_total_amount,
                            created_at,
                            updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            store_code,
                            store_name,
                            platform_order_id,
                            purchase_order_id,
                            order_type,
                            payment_time,
                            ship_deadline,
                            "",
                            delivery_date,
                            customer_name,
                            recipient_phone,
                            address1,
                            address2,
                            city,
                            state,
                            postal_code,
                            country,
                            shipping_method,
                            tracking_number,
                            order_status,
                            0,
                            now_str,
                            now_str,
                        ),
                    )
                    inserted_orders += 1
                    existing_orders[platform_order_id] = {
                        "store_code": store_code,
                        "store_name": store_name,
                        "platform_order_id": platform_order_id,
                        "purchase_order_id": purchase_order_id,
                        "order_type": order_type,
                        "payment_time": payment_time,
                        "ship_deadline": ship_deadline,
                        "delivery_date": delivery_date,
                        "customer_name": customer_name,
                        "recipient_phone": recipient_phone,
                        "address1": address1,
                        "address2": address2,
                        "city": city,
                        "state": state,
                        "postal_code": postal_code,
                        "country": country,
                        "shipping_method": shipping_method,
                        "tracking_number": tracking_number,
                        "order_status": order_status,
                        "order_total_amount": 0,
                    }

                item_key = (platform_order_id, line_no, sku)
                item_exists = existing_items.get(item_key)

                if item_exists:
                    existing_item = dict(item_exists)
                    merged_unit_price = self._merge_float(
                        raw_unit_price,
                        unit_price,
                        existing_item.get("unit_price", 0),
                    )
                    merged_quantity = self._merge_int(
                        raw_quantity,
                        quantity,
                        existing_item.get("quantity", 0),
                    )
                    merged_item_amount = round(merged_quantity * merged_unit_price, 2)
                    cursor.execute(
                        """
                        UPDATE order_items
                        SET store_name = ?,
                            product_name = ?,
                            unit_price = ?,
                            quantity = ?,
                            item_amount = ?,
                            carrier = ?,
                            tracking_number = ?,
                            ad_batch_id = ?
                        WHERE store_code = ?
                          AND platform_order_id = ?
                          AND line_no = ?
                          AND sku = ?
                        """,
                        (
                            self._merge_text(store_name, existing_item.get("store_name", "")),
                            self._merge_text(product_name, existing_item.get("product_name", "")),
                            merged_unit_price,
                            merged_quantity,
                            merged_item_amount,
                            self._merge_text(carrier, existing_item.get("carrier", "")),
                            self._merge_text(tracking_number, existing_item.get("tracking_number", "")),
                            batch_id,
                            store_code,
                            platform_order_id,
                            line_no,
                            sku,
                        ),
                    )
                    updated_items += 1
                    existing_items[item_key] = {
                        **existing_item,
                        "store_name": self._merge_text(store_name, existing_item.get("store_name", "")),
                        "product_name": self._merge_text(product_name, existing_item.get("product_name", "")),
                        "unit_price": merged_unit_price,
                        "quantity": merged_quantity,
                        "item_amount": merged_item_amount,
                        "carrier": self._merge_text(carrier, existing_item.get("carrier", "")),
                        "tracking_number": self._merge_text(tracking_number, existing_item.get("tracking_number", "")),
                    }
                    touched_order_keys.add((store_code, platform_order_id))
                    continue

                cursor.execute(
                    """
                    INSERT INTO order_items (
                        store_code,
                        store_name,
                        platform_order_id,
                        line_no,
                        sku,
                        product_name,
                        unit_price,
                        quantity,
                        item_amount,
                        carrier,
                        tracking_number,
                        ad_batch_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        store_code,
                        store_name,
                        platform_order_id,
                        line_no,
                        sku,
                        product_name,
                        unit_price,
                        quantity,
                        item_amount,
                        carrier,
                        tracking_number,
                        batch_id,
                    ),
                )
                inserted_items += 1
                existing_items[item_key] = {
                    "store_code": store_code,
                    "store_name": store_name,
                    "platform_order_id": platform_order_id,
                    "line_no": line_no,
                    "sku": sku,
                    "product_name": product_name,
                    "unit_price": unit_price,
                    "quantity": quantity,
                    "item_amount": item_amount,
                    "carrier": carrier,
                    "tracking_number": tracking_number,
                }
                touched_order_keys.add((store_code, platform_order_id))

            for cur_store_code, cur_platform_order_id in touched_order_keys:
                cursor.execute(
                    """
                    SELECT COALESCE(SUM(item_amount), 0)
                    FROM order_items
                    WHERE store_code = ? AND platform_order_id = ?
                    """,
                    (cur_store_code, cur_platform_order_id),
                )
                total_amount = cursor.fetchone()[0] or 0

                cursor.execute(
                    """
                    UPDATE orders
                    SET order_total_amount = ?,
                        updated_at = ?
                    WHERE store_code = ? AND platform_order_id = ?
                    """,
                    (round(total_amount, 2), now_str, cur_store_code, cur_platform_order_id),
                )

            conn.commit()

            self.import_log_service.create_log(
                batch_id=batch_id,
                store_code=store_code,
                store_name=store_name,
                file_name=file_name,
                file_path=str(Path(file_path).resolve()),
                import_type="order",
                inserted_orders=inserted_orders,
                updated_orders=updated_orders,
                inserted_items=inserted_items,
                skipped_items=skipped_items,
                status="success",
                error_message=""
            )

            result = {
                "success": True,
                "batch_id": batch_id,
                "inserted_orders": inserted_orders,
                "updated_orders": updated_orders,
                "inserted_items": inserted_items,
                "updated_items": updated_items,
                "conflict_orders": conflict_orders,
                "skipped_items": skipped_items,
                "message": (
                    f"Import completed for store [{store_name}]: inserted {inserted_orders} orders, "
                    f"updated {updated_orders} orders, inserted {inserted_items} items, "
                    f"overwrote {updated_items} items, blocked {conflict_orders} cross-store conflicts, "
                    f"batch ID: {batch_id}"
                ),
            }
            self.logger.info(result["message"])
            self.audit_service.create_log(
                module_name="order_management",
                operation_type="import_orders",
                target_id=store_code,
                batch_id=batch_id,
                store_code=store_code,
                status="success",
                summary=result["message"],
                detail={
                    "file_name": file_name,
                    "inserted_orders": inserted_orders,
                    "updated_orders": updated_orders,
                    "inserted_items": inserted_items,
                    "updated_items": updated_items,
                    "conflict_orders": conflict_orders,
                    "skipped_items": skipped_items,
                },
                rollback_snapshot_id=snapshot_id,
            )
            result["rollback_snapshot_id"] = snapshot_id
            return result

        except Exception as e:
            conn.rollback()

            try:
                self.import_log_service.create_log(
                    batch_id=batch_id,
                    store_code=store_code,
                    store_name=store_name,
                    file_name=file_name,
                    file_path=str(Path(file_path).resolve()),
                    import_type="order",
                    inserted_orders=inserted_orders,
                    updated_orders=updated_orders,
                    inserted_items=inserted_items,
                    skipped_items=skipped_items,
                    status="failed",
                    error_message=str(e)
                )
            except Exception:
                pass

            self.logger.exception("Import failed")
            self.audit_service.create_log(
                module_name="order_management",
                operation_type="import_orders",
                target_id=store_code,
                batch_id=batch_id,
                store_code=store_code,
                status="failed",
                summary="Order import failed",
                detail={"file_name": file_name, "error": str(e)},
            )
            raise
        finally:
            conn.close()

    @serialized_write(lambda self, file_path, store_code, store_name: f"import_tracking_numbers:{store_code}")
    def import_tracking_numbers(self, file_path: str, store_code: str, store_name: str) -> dict:
        if not store_code or not store_name:
            raise ValueError("Select a specific store before importing tracking numbers.")

        file_name = Path(file_path).name
        batch_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        df = self._load_dataframe(file_path)
        columns = self._resolve_tracking_columns(df)
        tracking_rows = []
        platform_order_ids = set()
        for _, row in df.iterrows():
            platform_order_id = self._safe_str(row.get(columns["platform_order_id"], ""))
            tracking_number = self._safe_str(row.get(columns["tracking_number"], ""))
            if not platform_order_id or not tracking_number:
                tracking_rows.append({"platform_order_id": platform_order_id, "tracking_number": tracking_number, "skip": True})
                continue
            tracking_rows.append({"platform_order_id": platform_order_id, "tracking_number": tracking_number, "skip": False})
            platform_order_ids.add(platform_order_id)

        backup_name = f"{batch_id}_{store_code}_tracking_{file_name}"
        shutil.copy(file_path, IMPORT_DIR / backup_name)

        create_db_backup(f"import_tracking_{store_code}")

        conn = get_connection()
        updated_orders = 0
        skipped_rows = 0

        try:
            cursor = conn.cursor()
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            platform_order_ids = sorted(platform_order_ids)
            before_orders = []
            before_items = []
            if platform_order_ids:
                placeholders = ",".join("?" for _ in platform_order_ids)
                cursor.execute(
                    f"""
                    SELECT *
                    FROM orders
                    WHERE store_code = ?
                      AND platform_order_id IN ({placeholders})
                    ORDER BY id ASC
                    """,
                    (store_code, *platform_order_ids),
                )
                before_orders = [dict(row) for row in cursor.fetchall()]
                cursor.execute(
                    f"""
                    SELECT *
                    FROM order_items
                    WHERE store_code = ?
                      AND platform_order_id IN ({placeholders})
                    ORDER BY id ASC
                    """,
                    (store_code, *platform_order_ids),
                )
                before_items = [dict(row) for row in cursor.fetchall()]
            existing_order_ids = {
                self._safe_str(row.get("platform_order_id"))
                for row in before_orders
                if self._safe_str(row.get("platform_order_id"))
            }
            snapshot_id = self.audit_service.create_snapshot(
                module_name="order_management",
                operation_type="import_tracking_numbers",
                target_id=store_code,
                batch_id=batch_id,
                store_code=store_code,
                payload={
                    "file_name": file_name,
                    "platform_order_ids": platform_order_ids,
                    "orders_before": before_orders,
                    "order_items_before": before_items,
                },
            )

            for tracking_row in tracking_rows:
                platform_order_id = tracking_row["platform_order_id"]
                tracking_number = tracking_row["tracking_number"]
                if tracking_row["skip"]:
                    skipped_rows += 1
                    continue

                if platform_order_id not in existing_order_ids:
                    skipped_rows += 1
                    continue

                cursor.execute(
                    """
                    UPDATE orders
                    SET tracking_number = ?,
                        updated_at = ?
                    WHERE store_code = ? AND platform_order_id = ?
                    """,
                    (tracking_number, now_str, store_code, platform_order_id),
                )
                cursor.execute(
                    """
                    UPDATE order_items
                    SET tracking_number = ?,
                        ad_batch_id = ?
                    WHERE store_code = ? AND platform_order_id = ?
                    """,
                    (tracking_number, batch_id, store_code, platform_order_id),
                )
                updated_orders += 1

            conn.commit()

            self.import_log_service.create_log(
                batch_id=batch_id,
                store_code=store_code,
                store_name=store_name,
                file_name=file_name,
                file_path=str(Path(file_path).resolve()),
                import_type="tracking",
                inserted_orders=0,
                updated_orders=updated_orders,
                inserted_items=0,
                skipped_items=skipped_rows,
                status="success",
                error_message="",
            )

            message = f"Tracking import completed: updated {updated_orders} orders, skipped {skipped_rows}, batch ID: {batch_id}"
            self.logger.info(message)
            self.audit_service.create_log(
                module_name="order_management",
                operation_type="import_tracking_numbers",
                target_id=store_code,
                batch_id=batch_id,
                store_code=store_code,
                status="success",
                summary=message,
                detail={
                    "file_name": file_name,
                    "updated_orders": updated_orders,
                    "skipped_rows": skipped_rows,
                },
                rollback_snapshot_id=snapshot_id,
            )
            return {
                "success": True,
                "batch_id": batch_id,
                "updated_orders": updated_orders,
                "skipped_rows": skipped_rows,
                "rollback_snapshot_id": snapshot_id,
                "message": message,
            }
        except Exception as e:
            conn.rollback()
            try:
                self.import_log_service.create_log(
                    batch_id=batch_id,
                    store_code=store_code,
                    store_name=store_name,
                    file_name=file_name,
                    file_path=str(Path(file_path).resolve()),
                    import_type="tracking",
                    inserted_orders=0,
                    updated_orders=updated_orders,
                    inserted_items=0,
                    skipped_items=skipped_rows,
                    status="failed",
                    error_message=str(e),
                )
            except Exception:
                pass
            self.logger.exception("Tracking import failed")
            self.audit_service.create_log(
                module_name="order_management",
                operation_type="import_tracking_numbers",
                target_id=store_code,
                batch_id=batch_id,
                store_code=store_code,
                status="failed",
                summary="跟踪号导入失败",
                detail={"file_name": file_name, "error": str(e)},
            )
            raise
        finally:
            conn.close()
