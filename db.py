"""Подключение к SQLite и запуск миграций.

Строка подключения берётся из переменной окружения DATABASE_URL
(или из файла .env, которого нет в git). Пароля и путей в коде нет.
"""
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./autoservice.db")
_PREFIX = "sqlite:///"


def db_path() -> str:
    if not DATABASE_URL.startswith(_PREFIX):
        raise RuntimeError("DATABASE_URL должен иметь вид sqlite:///./autoservice.db")
    return DATABASE_URL[len(_PREFIX):]


def _py_lower(value):
    # В SQLite встроенный lower() работает только для латиницы,
    # эта функция умеет и кириллицу.
    return value.lower() if isinstance(value, str) else value


@contextmanager
def get_conn():
    """Одно соединение = одна транзакция: commit при успехе, rollback при любой ошибке."""
    conn = sqlite3.connect(db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.create_function("py_lower", 1, _py_lower)
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate() -> None:
    """Применяет миграции Alembic (alembic upgrade head)."""
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(BASE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BASE_DIR / "migrations"))
    command.upgrade(cfg, "head")
