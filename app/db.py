"""Подключение к SQLite и создание схемы."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
SCHEMA_PATH = APP_DIR / "schema.sql"
DEFAULT_DB_PATH = APP_DIR.parent / "data" / "expim.db"


def db_path() -> Path:
    return Path(os.environ.get("EXPIM_DB", DEFAULT_DB_PATH))


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path) if path else db_path()
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    # Соединение живёт один запрос, но FastAPI может создать и использовать его
    # в разных потоках пула — поэтому проверку потока отключаем.
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))


def load_sql(name: str) -> str:
    return (APP_DIR / "sql" / name).read_text(encoding="utf-8")
