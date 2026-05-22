from pathlib import Path

from app.database.db import ensure_database_runtime, get_connection
from config.settings import DB_PATH


def init_database() -> None:
    """
    Safe initialization:
    - only creates missing tables
    - only adds missing indexes
    - never drops existing tables
    - never clears existing data
    """
    schema_path = Path(__file__).resolve().parent / "schema.sql"

    if not schema_path.exists():
        raise FileNotFoundError(f"Schema file not found: {schema_path}")

    with open(schema_path, "r", encoding="utf-8") as f:
        sql = f.read()

    ensure_database_runtime(DB_PATH)
    conn = get_connection()
    try:
        conn.executescript(sql)
        conn.commit()
        print(f"Database initialization completed safely: {DB_PATH}")
    finally:
        conn.close()


if __name__ == "__main__":
    init_database()
