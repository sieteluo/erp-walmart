from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from config.settings import AUDIT_DIR


def write_audit_report(category: str, payload: dict) -> str:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_category = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in str(category or "audit"))
    path = Path(AUDIT_DIR) / f"{timestamp}_{safe_category}.json"
    document = {
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "category": category,
        **(payload or {}),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(document, f, ensure_ascii=False, indent=2)
    return str(path)
