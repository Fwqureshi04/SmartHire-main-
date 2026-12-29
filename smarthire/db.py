import sqlite3
from pathlib import Path
from typing import Any, Iterable, Optional

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = BASE_DIR.parent / "smarthire.db"
SCHEMA_PATH = BASE_DIR / "schema.sql"


def get_connection(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys enabled and Row factory set."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path | str = DEFAULT_DB_PATH) -> None:
    """Create all tables defined in schema.sql."""
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with get_connection(db_path) as conn:
        conn.executescript(schema_sql)


def execute_query(
    sql: str,
    params: Iterable[Any] = (),
    db_path: Path | str = DEFAULT_DB_PATH,
) -> int:
    """Run an INSERT, UPDATE, or DELETE query using ? placeholders only."""
    if "%s" in sql or ":" in sql.split("?")[0]:
        raise ValueError("Only '?' placeholders are permitted in SQL queries.")

    with get_connection(db_path) as conn:
        cursor = conn.execute(sql, tuple(params))
        conn.commit()
        return cursor.lastrowid


def fetch_one(
    sql: str,
    params: Iterable[Any] = (),
    db_path: Path | str = DEFAULT_DB_PATH,
) -> Optional[sqlite3.Row]:
    """Fetch a single row using ? placeholders only."""
    with get_connection(db_path) as conn:
        cursor = conn.execute(sql, tuple(params))
        return cursor.fetchone()


def fetch_all(
    sql: str,
    params: Iterable[Any] = (),
    db_path: Path | str = DEFAULT_DB_PATH,
) -> list[sqlite3.Row]:
    """Fetch all matching rows using ? placeholders only."""
    with get_connection(db_path) as conn:
        cursor = conn.execute(sql, tuple(params))
        return cursor.fetchall()


if __name__ == "__main__":
    init_db()
    print(f"Database initialized at {DEFAULT_DB_PATH}")
