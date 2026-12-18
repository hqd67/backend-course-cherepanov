"""Получатель событий (notifier): читает Redis Stream repair-events и пишет строку в лог.

Использует группу потребителей, поэтому события не теряются, если сервис был остановлен.
"""
import logging
import os
import sys
import time

import redis

log = logging.getLogger("notifier")
log.setLevel(logging.INFO)
_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
log.addHandler(_handler)
log.propagate = False

REDIS_URL = os.environ["REDIS_URL"]
STREAM = "repair-events"
GROUP = "notifier"
CONSUMER = os.getenv("HOSTNAME", "notifier-1")


def handle(fields: dict) -> None:
    text = " ".join(f"{key}={value!r}" for key, value in fields.items())
    log.info("notify %s", text)


def connect() -> "redis.Redis":
    client = redis.Redis.from_url(REDIS_URL, decode_responses=True)
    while True:
        try:
            client.ping()
            return client
        except redis.RedisError as exc:
            log.info("ожидание Redis: %s", exc)
            time.sleep(1)


def main() -> None:
    client = connect()
    try:
        client.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
    except redis.ResponseError as exc:
        if "BUSYGROUP" not in str(exc):  # группа уже есть: это нормально
            raise
    log.info("notifier запущен, читает поток %s", STREAM)

    while True:
        try:
            batches = client.xreadgroup(GROUP, CONSUMER, {STREAM: ">"}, count=10, block=5000)
            for _stream, messages in batches or []:
                for message_id, fields in messages:
                    handle(fields)
                    client.xack(STREAM, GROUP, message_id)
        except redis.RedisError as exc:
            log.info("ошибка Redis: %s, повтор через секунду", exc)
            time.sleep(1)


if __name__ == "__main__":
    main()
