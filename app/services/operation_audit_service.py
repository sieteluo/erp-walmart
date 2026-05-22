from __future__ import annotations

import json
from datetime import datetime

from app.models.db import get_connection


class OperationAuditService:
    def __init__(self) -> None:
        pass

    @staticmethod
    def _now_text() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def create_snapshot(
        self,
        module_name: str,
        operation_type: str,
        payload: dict,
        target_id: str = "",
        batch_id: str = "",
        store_code: str = "",
    ) -> int:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO operation_rollback_snapshot (
                    operation_type,
                    module_name,
                    target_id,
                    batch_id,
                    store_code,
                    payload_json,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(operation_type or "").strip(),
                    str(module_name or "").strip(),
                    str(target_id or "").strip(),
                    str(batch_id or "").strip(),
                    str(store_code or "").strip(),
                    json.dumps(payload or {}, ensure_ascii=False, indent=2),
                    self._now_text(),
                ),
            )
            conn.commit()
            return int(cursor.lastrowid or 0)
        finally:
            conn.close()

    def create_log(
        self,
        module_name: str,
        operation_type: str,
        status: str,
        summary: str,
        target_id: str = "",
        batch_id: str = "",
        store_code: str = "",
        detail: dict | None = None,
        rollback_snapshot_id: int | None = None,
    ) -> int:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO operation_audit_log (
                    module_name,
                    operation_type,
                    target_id,
                    batch_id,
                    store_code,
                    status,
                    summary,
                    detail_json,
                    rollback_snapshot_id,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(module_name or "").strip(),
                    str(operation_type or "").strip(),
                    str(target_id or "").strip(),
                    str(batch_id or "").strip(),
                    str(store_code or "").strip(),
                    str(status or "").strip() or "success",
                    str(summary or "").strip(),
                    json.dumps(detail or {}, ensure_ascii=False, indent=2),
                    int(rollback_snapshot_id or 0) or None,
                    self._now_text(),
                ),
            )
            conn.commit()
            return int(cursor.lastrowid or 0)
        finally:
            conn.close()
