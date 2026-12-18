"""Проверка доступа в одном месте: зависимости FastAPI require_user и ensure_can_modify."""
import logging
import os
from typing import Optional

from fastapi import HTTPException, Security
from fastapi.security import APIKeyHeader

import repository as repo
from db import get_conn
from security import (
    InvalidToken,
    decode_token,
    dummy_hash,
    hash_password,
    limiter,
    parse_basic,
    verify_password,
)

log = logging.getLogger("api")

# Нужен, чтобы в Swagger появилась кнопка Authorize (в поле вводится "Basic ..." или "Bearer ...")
_authorization_header = APIKeyHeader(name="Authorization", auto_error=False)

_CHALLENGE = {"WWW-Authenticate": 'Basic realm="autoservice", charset="UTF-8"'}


def _unauthorized(detail: str = "Требуется аутентификация") -> HTTPException:
    return HTTPException(401, detail, headers=_CHALLENGE)


def check_credentials(username: str, password: str) -> dict:
    """Проверяет логин и пароль, считает неудачные попытки. Одинаковый ответ
    для неверного пароля и несуществующего логина (без подсказки)."""
    key = username.strip().lower()
    wait = limiter.retry_after(key)
    if wait:
        raise HTTPException(
            429,
            "Слишком много неудачных попыток входа, повторите позже",
            headers={"Retry-After": str(wait)},
        )
    with get_conn() as conn:
        user = repo.get_user_by_username(conn, username.strip())
    stored = user["password_hash"] if user else dummy_hash()
    if not verify_password(stored, password) or user is None:
        limiter.fail(key)
        raise _unauthorized("Неверный логин или пароль")
    limiter.reset(key)
    return user


def require_user(authorization: Optional[str] = Security(_authorization_header)) -> dict:
    """Единая точка аутентификации: Basic или Bearer (JWT). Возвращает пользователя без хэша."""
    if not authorization:
        raise _unauthorized()
    scheme, _, value = authorization.partition(" ")
    scheme, value = scheme.lower(), value.strip()

    if scheme == "basic":
        credentials = parse_basic(value)
        if credentials is None:
            raise _unauthorized("Неверный логин или пароль")
        user = check_credentials(*credentials)
    elif scheme == "bearer":
        try:
            user_id = decode_token(value)
        except InvalidToken:
            raise _unauthorized("Недействительный или просроченный токен")
        with get_conn() as conn:
            user = repo.get_user_by_id(conn, user_id)
        if user is None:
            raise _unauthorized("Недействительный или просроченный токен")
    else:
        raise _unauthorized()

    return {k: v for k, v in user.items() if k != "password_hash"}


def ensure_can_modify(user: dict, car: dict) -> None:
    """Менять запись может её автор или администратор, иначе 403."""
    if user["role"] == "admin" or car["owner_id"] == user["id"]:
        return
    raise HTTPException(403, "Нельзя изменять чужую запись")


def ensure_admin() -> Optional[int]:
    """Создаёт администратора из ADMIN_USERNAME и ADMIN_PASSWORD. Через регистрацию админом стать нельзя."""
    username = os.getenv("ADMIN_USERNAME")
    password = os.getenv("ADMIN_PASSWORD")
    if not username or not password:
        log.warning("ADMIN_USERNAME/ADMIN_PASSWORD не заданы: администратор не создан")
        return None
    with get_conn() as conn:
        user = repo.get_user_by_username(conn, username)
        if user is None:
            return repo.create_user(conn, username, hash_password(password), "admin")["id"]
        if user["role"] != "admin" or not verify_password(user["password_hash"], password):
            repo.set_user_credentials(conn, user["id"], hash_password(password), "admin")
        return user["id"]
