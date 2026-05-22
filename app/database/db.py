from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3
import threading
from typing import Any, Callable, Iterator

import config.settings as settings

DEFAULT_BUSY_TIMEOUT_MS = 5000
DEFAULT_CONNECT_TIMEOUT_SECONDS = 5
WRITE_BUSY_MESSAGE = "后台同步正在执行，请稍后再试。"

_WRITE_LOCK = threading.RLock()
_WRITE_LOCK_STATE = threading.Lock()
_ACTIVE_WRITE_TASK = ""
_WAL_READY_PATHS: set[str] = set()


class WriteTaskBusyError(RuntimeError):
    pass


def _db_path() -> Path:
    return Path(settings.DB_PATH)


def _normalize_db_path(path: str | Path | None = None) -> str:
    target = Path(path) if path is not None else _db_path()
    return str(target.resolve())


def _apply_connection_pragmas(conn: sqlite3.Connection, readonly: bool = False) -> None:
    conn.execute(f"PRAGMA busy_timeout = {DEFAULT_BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA synchronous = NORMAL")
    if readonly:
        conn.execute("PRAGMA query_only = ON")


def ensure_database_runtime(path: str | Path | None = None) -> None:
    normalized_path = _normalize_db_path(path)
    if normalized_path in _WAL_READY_PATHS:
        return

    db_path = Path(normalized_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=DEFAULT_CONNECT_TIMEOUT_SECONDS)
    try:
        _apply_connection_pragmas(conn, readonly=False)
        conn.execute("PRAGMA journal_mode = WAL")
        conn.commit()
        _WAL_READY_PATHS.add(normalized_path)
    finally:
        conn.close()


def connect(*, readonly: bool = False, path: str | Path | None = None) -> sqlite3.Connection:
    target_path = Path(path) if path is not None else _db_path()
    if not readonly:
        ensure_database_runtime(target_path)
        conn = sqlite3.connect(target_path, timeout=DEFAULT_CONNECT_TIMEOUT_SECONDS)
    else:
        db_uri = f"file:{target_path.resolve()}?mode=ro"
        conn = sqlite3.connect(db_uri, uri=True, timeout=DEFAULT_CONNECT_TIMEOUT_SECONDS)
    conn.row_factory = sqlite3.Row
    _apply_connection_pragmas(conn, readonly=readonly)
    return conn


def get_connection(path: str | Path | None = None) -> sqlite3.Connection:
    return connect(readonly=False, path=path)


def get_readonly_connection(path: str | Path | None = None) -> sqlite3.Connection:
    return connect(readonly=True, path=path)


@contextmanager
def read_connection() -> Iterator[sqlite3.Connection]:
    conn = get_readonly_connection()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def write_connection(task_name: str = "sqlite_write") -> Iterator[sqlite3.Connection]:
    with write_task(task_name):
        conn = get_connection()
        try:
            yield conn
        finally:
            conn.close()


@contextmanager
def write_task(task_name: str = "sqlite_write") -> Iterator[None]:
    global _ACTIVE_WRITE_TASK
    acquired = _WRITE_LOCK.acquire(blocking=False)
    if not acquired:
        active_name = current_write_task_name()
        suffix = f" 当前任务：{active_name}。" if active_name else ""
        raise WriteTaskBusyError(f"{WRITE_BUSY_MESSAGE}{suffix}")

    with _WRITE_LOCK_STATE:
        _ACTIVE_WRITE_TASK = str(task_name or "sqlite_write")
    try:
        yield
    finally:
        with _WRITE_LOCK_STATE:
            _ACTIVE_WRITE_TASK = ""
        _WRITE_LOCK.release()


def current_write_task_name() -> str:
    with _WRITE_LOCK_STATE:
        return _ACTIVE_WRITE_TASK


def serialized_write(task_name: str | Callable[..., str]):
    def decorator(fn):
        def wrapper(*args, **kwargs) -> Any:
            resolved = task_name(*args, **kwargs) if callable(task_name) else task_name
            with write_task(str(resolved or fn.__name__)):
                return fn(*args, **kwargs)

        wrapper.__name__ = getattr(fn, "__name__", "wrapper")
        wrapper.__doc__ = getattr(fn, "__doc__", None)
        wrapper.__module__ = getattr(fn, "__module__", __name__)
        return wrapper

    return decorator
