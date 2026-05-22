from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
IMPORT_DIR = DATA_DIR / "imports"
EXPORT_DIR = DATA_DIR / "exports"
REPORT_DIR = DATA_DIR / "reports"
BACKUP_DIR = DATA_DIR / "backups"
BACKUP_RETENTION_RECENT_DAYS = 7
BACKUP_RETENTION_PER_REASON = 2
AUDIT_DIR = DATA_DIR / "audits"
ADS_DIR = BASE_DIR / "ads"
ADS_INBOX_DIR = ADS_DIR / "inbox"
ADS_ARCHIVE_DIR = ADS_DIR / "archive"
ADS_FAILED_DIR = ADS_DIR / "failed"
DB_PATH = DATA_DIR / "walmart_erp.db"
LOG_DIR = BASE_DIR / "logs"
LOG_PATH = LOG_DIR / "app.log"
ALERT_CONFIG_PATH = DATA_DIR / "alert_config.json"
PROMOTION_LOCKED_SKUS_PATH = DATA_DIR / "promotion_locked_skus.json"
WALMART_ORDER_SYNC_CONFIG_PATH = DATA_DIR / "walmart_order_sync_config.json"
SECRET_STORE_PATH = DATA_DIR / "secure_store.json"


def ensure_dir(path: Path):
    if path.exists() and path.is_file():
        raise NotADirectoryError(f"Expected directory path but found file: {path}")
    path.mkdir(parents=True, exist_ok=True)


ensure_dir(DATA_DIR)
ensure_dir(IMPORT_DIR)
ensure_dir(EXPORT_DIR)
ensure_dir(REPORT_DIR)
ensure_dir(BACKUP_DIR)
ensure_dir(AUDIT_DIR)
ensure_dir(ADS_DIR)
ensure_dir(ADS_INBOX_DIR)
ensure_dir(ADS_ARCHIVE_DIR)
ensure_dir(ADS_FAILED_DIR)
ensure_dir(LOG_DIR)
