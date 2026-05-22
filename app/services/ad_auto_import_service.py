from __future__ import annotations

import re
import shutil
import threading
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from app.models.db import get_connection
from app.services.ad_service import AdService
from app.services.store_service import StoreService
from app.utils.logger import get_logger
from config.settings import ADS_ARCHIVE_DIR, ADS_FAILED_DIR, ADS_INBOX_DIR


class AdAutoImportService:
    SUPPORTED_SUFFIXES = {".csv", ".xlsx", ".xls"}
    COMMON_ALIAS_TOKENS = {"walmart", "wm", "us", "ad", "ads", "itemperformance", "item", "performance"}
    _queue_lock = threading.Lock()

    def __init__(self) -> None:
        self.logger = get_logger("ad_auto_import_service")
        self.ad_service = AdService()
        self.store_service = StoreService()
        ADS_INBOX_DIR.mkdir(parents=True, exist_ok=True)
        ADS_ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        ADS_FAILED_DIR.mkdir(parents=True, exist_ok=True)
        self._ensure_store_subdirs()

    @staticmethod
    def _normalize_text(value: str) -> str:
        text = (value or "").strip().lower()
        return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", text)

    @staticmethod
    def _split_tokens(value: str) -> list[str]:
        parts = re.split(r"[^a-zA-Z0-9\u4e00-\u9fff]+", (value or "").lower())
        return [part for part in parts if part]

    @staticmethod
    def _safe_text(value: object) -> str:
        return str(value or "").strip()

    def _build_store_aliases(self, store: dict) -> dict:
        store_code = self._safe_text(store.get("store_code"))
        store_name = self._safe_text(store.get("store_name"))
        code_alias = self._normalize_text(store_code)
        name_alias = self._normalize_text(store_name)
        token_aliases = set()
        for token in self._split_tokens(store_name):
            if token not in self.COMMON_ALIAS_TOKENS:
                token_aliases.add(token)
        code_parts = [part for part in re.split(r"[^a-zA-Z0-9]+", store_code.lower()) if part]
        if code_parts and code_parts[-1].isdigit():
            token_aliases.add(code_parts[-1])
        if "-" in store_name:
            tail = store_name.split("-")[-1].strip().lower()
            if tail and tail not in self.COMMON_ALIAS_TOKENS:
                token_aliases.add(tail)
        return {
            "store_code": store_code,
            "store_name": store_name,
            "code_alias": code_alias,
            "name_alias": name_alias,
            "token_aliases": token_aliases,
        }

    def _canonical_store_folder_name(self, store: dict) -> str:
        return self._safe_text(store.get("store_code"))

    def _ensure_store_subdirs(self) -> None:
        for store in self.store_service.get_store_list():
            alias_info = self._build_store_aliases(store)
            canonical_name = self._canonical_store_folder_name(store)
            if canonical_name:
                (ADS_INBOX_DIR / canonical_name).mkdir(parents=True, exist_ok=True)

            legacy_aliases = {
                alias_info["store_name"],
                *alias_info["token_aliases"],
            }
            for folder_name in legacy_aliases:
                safe_name = self._safe_text(folder_name)
                legacy_dir = ADS_INBOX_DIR / safe_name
                if safe_name and legacy_dir.exists() and legacy_dir.is_dir():
                    try:
                        next(legacy_dir.iterdir())
                    except StopIteration:
                        legacy_dir.rmdir()

    def _load_sample_frame(self, file_path: Path):
        import pandas as pd

        if file_path.suffix.lower() == ".csv":
            try:
                return pd.read_csv(file_path, nrows=50, encoding="utf-8-sig")
            except Exception:
                return pd.read_csv(file_path, nrows=50, encoding="gbk")
        return pd.read_excel(file_path, nrows=50)

    def _extract_sample_identifiers(self, file_path: Path) -> tuple[list[str], list[str], str]:
        parts = [file_path.stem, file_path.parent.name]
        sku_values: list[str] = []
        item_id_values: list[str] = []
        try:
            sample = self._load_sample_frame(file_path)
        except Exception:
            return sku_values, item_id_values, " ".join(parts)

        for column in ("Campaign Name", "Item Name", "SKU Id", "Item Id"):
            if column in sample.columns:
                parts.extend(self._safe_text(value) for value in sample[column].head(10).tolist())

        if "SKU Id" in sample.columns:
            sku_values = [
                self._safe_text(value)
                for value in sample["SKU Id"].dropna().tolist()
                if self._safe_text(value)
            ]
        if "Item Id" in sample.columns:
            item_id_values = [
                self._safe_text(value)
                for value in sample["Item Id"].dropna().tolist()
                if self._safe_text(value)
            ]
        return sku_values[:20], item_id_values[:20], " ".join(parts)

    def _load_detection_text(self, file_path: Path) -> str:
        _, _, detection_text = self._extract_sample_identifiers(file_path)
        return detection_text

    def _detect_store_for_file(self, file_path: Path) -> tuple[dict | None, str]:
        stores = self.store_service.get_store_list()
        if not stores:
            return None, "当前没有可用店铺配置"

        if file_path.parent == ADS_INBOX_DIR:
            return None, "请将广告文件放入 ads/inbox 下的店铺子文件夹后再导入"

        folder_name = self._safe_text(file_path.parent.name)
        normalized_folder = self._normalize_text(folder_name)
        if not normalized_folder:
            return None, "未能识别店铺文件夹，请按店铺建立子文件夹后再导入"

        folder_matched: list[dict] = []
        for store in stores:
            alias_info = self._build_store_aliases(store)
            folder_aliases = {
                alias_info["code_alias"],
                alias_info["name_alias"],
                *{self._normalize_text(token) for token in alias_info["token_aliases"]},
            }
            folder_aliases = {alias for alias in folder_aliases if alias}
            if normalized_folder in folder_aliases:
                folder_matched.append(store)

        if len(folder_matched) == 1:
            return folder_matched[0], ""
        if len(folder_matched) > 1:
            return None, f"店铺文件夹 {folder_name} 匹配到多个店铺，请改用更明确的店铺文件夹名称"

        detection_text = self._load_detection_text(file_path)
        normalized_text = self._normalize_text(detection_text)
        token_set = set(self._split_tokens(detection_text))
        scores: list[tuple[int, dict]] = []

        for store in stores:
            alias_info = self._build_store_aliases(store)
            score = 0
            if alias_info["code_alias"] and alias_info["code_alias"] in normalized_text:
                score += 100
            if alias_info["name_alias"] and alias_info["name_alias"] in normalized_text:
                score += 80
            for token in alias_info["token_aliases"]:
                if token in token_set:
                    score += 30 if len(token) > 2 else 15
            if score > 0:
                scores.append((score, store))

        if not scores:
            return None, f"未能从店铺文件夹 {folder_name} 识别店铺，请使用明确的店铺子文件夹名称"

        scores.sort(key=lambda item: item[0], reverse=True)
        best_score, best_store = scores[0]
        if len(scores) > 1 and scores[1][0] == best_score:
            return None, "店铺识别结果不唯一，请检查文件名中的店铺特征"
        if best_score < 15:
            return None, "店铺识别置信度不足，请在文件名中明确带上店铺标识"
        return best_store, ""

    def _validate_detected_store(self, file_path: Path, detected_store: dict) -> tuple[bool, str]:
        sku_values, item_id_values, _ = self._extract_sample_identifiers(file_path)
        sku_values = sorted({value for value in sku_values if value})[:20]
        item_id_values = sorted({value for value in item_id_values if value})[:20]
        if not sku_values and not item_id_values:
            return True, ""

        conn = get_connection()
        try:
            cursor = conn.cursor()
            scores: dict[str, int] = defaultdict(int)

            if sku_values:
                placeholders = ",".join("?" for _ in sku_values)
                for row in cursor.execute(
                    f"""
                    SELECT o.store_code, COUNT(*) AS hit_count
                    FROM order_items i
                    INNER JOIN orders o
                        ON i.store_code = o.store_code
                       AND i.platform_order_id = o.platform_order_id
                    WHERE i.sku IN ({placeholders})
                    GROUP BY o.store_code
                    """,
                    tuple(sku_values),
                ).fetchall():
                    scores[row["store_code"]] += int(row["hit_count"] or 0)

                for row in cursor.execute(
                    f"""
                    SELECT store_code, COUNT(*) AS hit_count
                    FROM inventory_wfs
                    WHERE sku IN ({placeholders})
                    GROUP BY store_code
                    """,
                    tuple(sku_values),
                ).fetchall():
                    scores[row["store_code"]] += int(row["hit_count"] or 0)

            if item_id_values:
                placeholders = ",".join("?" for _ in item_id_values)
                for row in cursor.execute(
                    f"""
                    SELECT store_code, COUNT(*) AS hit_count
                    FROM inventory_wfs
                    WHERE item_id IN ({placeholders})
                    GROUP BY store_code
                    """,
                    tuple(item_id_values),
                ).fetchall():
                    scores[row["store_code"]] += int(row["hit_count"] or 0)
        finally:
            conn.close()

        if not scores:
            return True, ""

        detected_code = self._safe_text(detected_store.get("store_code"))
        detected_score = scores.get(detected_code, 0)
        best_code, best_score = max(scores.items(), key=lambda item: item[1])
        if best_code != detected_code and best_score > 0 and detected_score == 0:
            return False, f"导入错误店铺：文件疑似属于 {best_code}，当前识别为 {detected_code}。样本SKU/Item ID 与当前店铺无订单或库存匹配。"
        if best_code != detected_code and best_score >= max(detected_score * 3, 3):
            return False, f"导入错误店铺：文件疑似属于 {best_code}，当前识别为 {detected_code}。样本SKU/Item ID 更强匹配其他店铺，请核对文件来源。"
        return True, ""

    @staticmethod
    def _timestamp_prefix() -> str:
        return datetime.now().strftime("%Y%m%d_%H%M%S")

    def _move_to_dir(self, file_path: Path, target_dir: Path, suffix_label: str = "") -> Path:
        target_dir.mkdir(parents=True, exist_ok=True)
        stem = file_path.stem
        timestamp = self._timestamp_prefix()
        extra = f"_{suffix_label}" if suffix_label else ""
        destination = target_dir / f"{timestamp}_{stem}{extra}{file_path.suffix}"
        counter = 1
        while destination.exists():
            destination = target_dir / f"{timestamp}_{stem}{extra}_{counter}{file_path.suffix}"
            counter += 1
        shutil.move(str(file_path), destination)
        return destination

    def get_pending_inbox_files(self) -> list[Path]:
        ADS_INBOX_DIR.mkdir(parents=True, exist_ok=True)
        return sorted(
            [
                path
                for path in ADS_INBOX_DIR.rglob("*")
                if path.is_file() and path.suffix.lower() in self.SUPPORTED_SUFFIXES
            ],
            key=lambda item: str(item).lower(),
        )

    def get_pending_inbox_summary(self) -> dict:
        files = self.get_pending_inbox_files()
        return {
            "count": len(files),
            "inbox_dir": str(ADS_INBOX_DIR),
            "files": [file.name for file in files],
        }

    def auto_import_inbox(self) -> dict:
        if not self._queue_lock.acquire(blocking=False):
            return {
                "success": False,
                "message": "Ad inbox import is already running. The current request was skipped to avoid concurrent database writes.",
                "imported_count": 0,
                "duplicate_count": 0,
                "failed_count": 0,
                "details": [],
            }
        try:
            return self._auto_import_inbox_queue()
        finally:
            self._queue_lock.release()

    def _auto_import_inbox_queue(self) -> dict:
        files = self.get_pending_inbox_files()
        if not files:
            return {
                "success": True,
                "message": f"No importable files were found in inbox: {ADS_INBOX_DIR}",
                "imported_count": 0,
                "duplicate_count": 0,
                "failed_count": 0,
                "details": [],
            }

        imported_count = 0
        duplicate_count = 0
        failed_count = 0
        store_counter: dict[str, int] = defaultdict(int)
        details: list[dict] = []
        queue_items: list[dict] = []

        for file_path in files:
            detected_store, reason = self._detect_store_for_file(file_path)
            if detected_store is None:
                failed_count += 1
                failed_path = self._move_to_dir(file_path, ADS_FAILED_DIR, "unrecognized")
                details.append(
                    {
                        "file_name": failed_path.name,
                        "status": "failed",
                        "store_code": "",
                        "store_name": "",
                        "message": reason,
                    }
                )
                continue

            valid_store, validation_message = self._validate_detected_store(file_path, detected_store)
            if not valid_store:
                failed_count += 1
                failed_path = self._move_to_dir(file_path, ADS_FAILED_DIR, "store_mismatch")
                details.append(
                    {
                        "file_name": failed_path.name,
                        "status": "failed",
                        "store_code": self._safe_text(detected_store.get("store_code")),
                        "store_name": self._safe_text(detected_store.get("store_name")),
                        "message": validation_message,
                    }
                )
                continue

            store_code = detected_store["store_code"]
            store_name = detected_store["store_name"]
            queue_items.append(
                {
                    "file_path": file_path,
                    "store_code": store_code,
                    "store_name": store_name,
                }
            )

        for index, queue_item in enumerate(queue_items, start=1):
            file_path = queue_item["file_path"]
            store_code = queue_item["store_code"]
            store_name = queue_item["store_name"]
            try:
                self.logger.info(
                    "Processing ad import queue item %s/%s: %s | %s",
                    index,
                    len(queue_items),
                    store_code,
                    file_path,
                )
                result = self.ad_service.import_ad_report(str(file_path), store_code, store_name)
                archive_path = self._move_to_dir(file_path, ADS_ARCHIVE_DIR, store_code)
                imported_count += 1
                store_counter[store_code] += 1
                details.append(
                    {
                        "file_name": archive_path.name,
                        "status": "imported",
                        "store_code": store_code,
                        "store_name": store_name,
                        "message": result.get("message", ""),
                        "batch_id": result.get("batch_id", ""),
                    }
                )
            except Exception as exc:
                message = str(exc)
                if "already been imported" in message.lower() or "已导入" in message or "duplicate" in message.lower():
                    archive_path = self._move_to_dir(file_path, ADS_ARCHIVE_DIR, f"{store_code}_duplicate")
                    duplicate_count += 1
                    details.append(
                        {
                            "file_name": archive_path.name,
                            "status": "duplicate",
                            "store_code": store_code,
                            "store_name": store_name,
                            "message": message,
                        }
                    )
                else:
                    failed_path = self._move_to_dir(file_path, ADS_FAILED_DIR, store_code)
                    failed_count += 1
                    details.append(
                        {
                            "file_name": failed_path.name,
                            "status": "failed",
                            "store_code": store_code,
                            "store_name": store_name,
                            "message": message,
                        }
                    )

        summary_parts = [
            f"Scanned {len(files)} files",
            f"Queued {len(queue_items)} files",
            f"Imported {imported_count}",
            f"Duplicates {duplicate_count}",
            f"Failed {failed_count}",
        ]
        if store_counter:
            store_text = "; ".join(f"{code}: imported {count}" for code, count in sorted(store_counter.items()))
            summary_parts.append(store_text)
        message = "; ".join(summary_parts)
        self.logger.info(message)
        return {
            "success": True,
            "message": message,
            "imported_count": imported_count,
            "duplicate_count": duplicate_count,
            "failed_count": failed_count,
            "details": details,
            "store_counter": dict(store_counter),
            "inbox_dir": str(ADS_INBOX_DIR),
            "archive_dir": str(ADS_ARCHIVE_DIR),
            "failed_dir": str(ADS_FAILED_DIR),
        }
