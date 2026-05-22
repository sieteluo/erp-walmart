from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable

from config.settings import BACKUP_DIR, BACKUP_RETENTION_PER_REASON, BACKUP_RETENTION_RECENT_DAYS


STANDARD_BACKUP_TS_LEN = 15  # YYYYMMDD_HHMMSS


@dataclass(frozen=True)
class BackupFile:
    path: Path
    timestamp: datetime
    reason: str

    @property
    def size_bytes(self) -> int:
        return self.path.stat().st_size


def _parse_standard_backup(path: Path) -> BackupFile | None:
    stem = path.stem
    if len(stem) <= STANDARD_BACKUP_TS_LEN + 1:
        return None
    prefix = stem[:STANDARD_BACKUP_TS_LEN]
    if len(prefix) != STANDARD_BACKUP_TS_LEN or prefix[8] != "_":
        return None
    try:
        timestamp = datetime.strptime(prefix, "%Y%m%d_%H%M%S")
    except ValueError:
        return None
    if stem[STANDARD_BACKUP_TS_LEN] != "_":
        return None
    reason = stem[STANDARD_BACKUP_TS_LEN + 1 :].strip()
    if not reason:
        return None
    return BackupFile(path=path, timestamp=timestamp, reason=reason)


def _iter_backup_files(root: Path) -> Iterable[Path]:
    if not root.exists():
        return []
    return (path for path in root.iterdir() if path.is_file())


def build_cleanup_plan(
    root: Path | None = None,
    keep_recent_days: int = BACKUP_RETENTION_RECENT_DAYS,
    keep_per_reason: int = BACKUP_RETENTION_PER_REASON,
) -> dict:
    backup_root = Path(root or BACKUP_DIR)
    standard_backups: list[BackupFile] = []
    preserved_nonstandard: list[Path] = []
    journal_files: list[Path] = []

    for path in _iter_backup_files(backup_root):
        if path.suffix.lower() == ".db-journal":
            journal_files.append(path)
            continue
        if path.suffix.lower() != ".db":
            preserved_nonstandard.append(path)
            continue
        parsed = _parse_standard_backup(path)
        if parsed is None:
            preserved_nonstandard.append(path)
            continue
        standard_backups.append(parsed)

    now = datetime.now()
    cutoff = now - timedelta(days=max(1, int(keep_recent_days)))
    keep_paths: set[Path] = set()
    delete_paths: list[Path] = []

    grouped: dict[str, list[BackupFile]] = {}
    for backup in standard_backups:
        grouped.setdefault(backup.reason, []).append(backup)

    for backups in grouped.values():
        backups.sort(key=lambda item: item.timestamp, reverse=True)
        older_candidates: list[BackupFile] = []
        retained_older = 0
        for backup in backups:
            if backup.timestamp >= cutoff:
                keep_paths.add(backup.path)
                continue
            if retained_older < keep_per_reason:
                keep_paths.add(backup.path)
                retained_older += 1
            else:
                older_candidates.append(backup)
        delete_paths.extend(item.path for item in older_candidates)

    delete_paths.extend(journal_files)
    delete_paths = sorted(set(delete_paths))
    keep_standard = [backup.path for backup in standard_backups if backup.path in keep_paths]

    def _sum_size(paths: Iterable[Path]) -> int:
        return sum(path.stat().st_size for path in paths if path.exists())

    return {
        "root": backup_root,
        "keep_recent_days": keep_recent_days,
        "keep_per_reason": keep_per_reason,
        "cutoff": cutoff,
        "standard_total": len(standard_backups),
        "standard_kept": len(keep_standard),
        "standard_deleted": len([path for path in delete_paths if path.suffix.lower() == ".db"]),
        "journal_deleted": len([path for path in delete_paths if path.suffix.lower() == ".db-journal"]),
        "nonstandard_kept": len(preserved_nonstandard),
        "delete_paths": delete_paths,
        "delete_bytes": _sum_size(delete_paths),
        "keep_bytes": _sum_size(keep_standard) + _sum_size(preserved_nonstandard),
    }


def apply_cleanup_plan(plan: dict) -> dict:
    deleted = 0
    freed_bytes = 0
    for path in plan.get("delete_paths", []):
        if not isinstance(path, Path) or not path.exists():
            continue
        freed_bytes += path.stat().st_size
        path.unlink()
        deleted += 1
    return {
        "deleted_files": deleted,
        "freed_bytes": freed_bytes,
    }
