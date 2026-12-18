"""Настройка тестов: временная база и отключённые соседние сервисы.
Переменные окружения задаём до импорта приложения: db.py читает их при импорте."""
import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["JWT_SECRET"] = "test-secret-" + "x" * 32
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "admin-test-pass"
os.environ["REPORTS_URL"] = ""  # в тестах второй сервис и Redis отключены
os.environ["REDIS_URL"] = ""

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="session")
def client():
    from main import app

    with TestClient(app) as test_client:  # запускает lifespan: миграции и создание админа
        yield test_client
