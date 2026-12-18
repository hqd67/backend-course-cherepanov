"""Соседние сервисы: reports (по HTTP), Redis (кэш и очередь событий).

Если REPORTS_URL или REDIS_URL не заданы (запуск без Docker), соответствующая
часть отключается, и сервис работает как раньше.
"""
import json
import logging
import os
from pathlib import Path
from typing import Any, Optional

import httpx
from dotenv import load_dotenv
from fastapi import HTTPException

load_dotenv(Path(__file__).resolve().parent / ".env")
log = logging.getLogger("api")

REPORTS_URL = os.getenv("REPORTS_URL", "").rstrip("/")
REDIS_URL = os.getenv("REDIS_URL", "")
STATS_CACHE_TTL = int(os.getenv("STATS_CACHE_TTL", "60"))
EVENTS_STREAM = "repair-events"

# ------------------------------------------------------------------ второй сервис (reports)


def register_work_order(car_id: int, description: str, cost: float) -> Optional[dict]:
    """Оформляет наряд-заказ во втором сервисе. Если он недоступен, отвечаем 503:
    это временная ошибка зависимости (повторите позже), а не поломка самого бэкенда (500)."""
    if not REPORTS_URL:
        return None
    try:
        response = httpx.post(
            f"{REPORTS_URL}/work-orders",
            json={"car_id": car_id, "description": description, "cost": cost},
            timeout=httpx.Timeout(2.0),
        )
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("сервис reports недоступен: %s", exc)
        raise HTTPException(
            503,
            "Сервис отчётов временно недоступен, повторите запрос позже",
            headers={"Retry-After": "5"},
        )


# ------------------------------------------------------------------ Redis: кэш и события

_redis: Any = None


def _client():
    global _redis
    if not REDIS_URL:
        return None
    if _redis is None:
        import redis

        _redis = redis.Redis.from_url(
            REDIS_URL, socket_connect_timeout=1, socket_timeout=1, decode_responses=True
        )
    return _redis


def cache_get(key: str) -> Optional[Any]:
    client = _client()
    if client is None:
        return None
    try:
        raw = client.get(key)
        return json.loads(raw) if raw is not None else None
    except Exception as exc:  # Redis не должен ронять запрос: считаем напрямую из базы
        log.warning("кэш недоступен (get): %s", exc)
        return None


def cache_set(key: str, value: Any, ttl: int = STATS_CACHE_TTL) -> None:
    client = _client()
    if client is None:
        return
    try:
        client.set(key, json.dumps(value), ex=ttl)
    except Exception as exc:
        log.warning("кэш недоступен (set): %s", exc)


def cache_invalidate(prefix: str) -> None:
    """Сбрасывает все ключи с префиксом (вызывается после изменения данных)."""
    client = _client()
    if client is None:
        return
    try:
        for key in client.scan_iter(f"{prefix}*"):
            client.delete(key)
    except Exception as exc:
        log.warning("кэш недоступен (invalidate): %s", exc)


def publish_event(event_type: str, **fields: Any) -> None:
    """Кладёт событие в Redis Stream, его читает отдельный сервис notifier.
    Недоступность брокера не ломает основной запрос."""
    client = _client()
    if client is None:
        return
    try:
        message = {"type": event_type, **{k: str(v) for k, v in fields.items()}}
        client.xadd(EVENTS_STREAM, message, maxlen=10_000, approximate=True)
    except Exception as exc:
        log.warning("брокер недоступен: %s", exc)
