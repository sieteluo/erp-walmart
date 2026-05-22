from __future__ import annotations

import base64
import ctypes
import json
from ctypes import wintypes
from pathlib import Path

from config.settings import SECRET_STORE_PATH


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


_crypt32 = ctypes.windll.crypt32
_kernel32 = ctypes.windll.kernel32


def _bytes_to_blob(data: bytes) -> _DataBlob:
    if not data:
        return _DataBlob(0, None)
    buffer = ctypes.create_string_buffer(data)
    blob = _DataBlob()
    blob.cbData = len(data)
    blob.pbData = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))
    blob._buffer = buffer
    return blob


def _blob_to_bytes(blob: _DataBlob) -> bytes:
    if not blob.cbData or not blob.pbData:
        return b""
    return ctypes.string_at(blob.pbData, blob.cbData)


def _protect_text(value: str) -> str:
    raw = str(value or "").encode("utf-8")
    if not raw:
        return ""
    in_blob = _bytes_to_blob(raw)
    out_blob = _DataBlob()
    if not _crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "walmart_erp",
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    ):
        raise OSError("无法使用 Windows 数据保护 API 保存敏感信息")
    try:
        return base64.b64encode(_blob_to_bytes(out_blob)).decode("ascii")
    finally:
        if out_blob.pbData:
            _kernel32.LocalFree(out_blob.pbData)


def _unprotect_text(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    raw = base64.b64decode(text)
    in_blob = _bytes_to_blob(raw)
    out_blob = _DataBlob()
    if not _crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    ):
        raise OSError("无法使用 Windows 数据保护 API 读取敏感信息")
    try:
        return _blob_to_bytes(out_blob).decode("utf-8")
    finally:
        if out_blob.pbData:
            _kernel32.LocalFree(out_blob.pbData)


class SecretStore:
    def __init__(self) -> None:
        self.path = Path(SECRET_STORE_PATH)

    def _load_all(self) -> dict:
        if not self.path.exists():
            return {}
        with open(self.path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}

    def _save_all(self, payload: dict) -> None:
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)

    def get_secret(self, namespace: str, key: str) -> str:
        payload = self._load_all()
        encrypted = (
            payload.get(str(namespace), {}).get(str(key), "")
            if isinstance(payload.get(str(namespace), {}), dict)
            else ""
        )
        return _unprotect_text(encrypted)

    def set_secret(self, namespace: str, key: str, value: str) -> None:
        payload = self._load_all()
        payload.setdefault(str(namespace), {})
        if str(value or "").strip():
            payload[str(namespace)][str(key)] = _protect_text(str(value).strip())
        else:
            payload[str(namespace)].pop(str(key), None)
            if not payload[str(namespace)]:
                payload.pop(str(namespace), None)
        self._save_all(payload)
