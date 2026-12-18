"""Проверка доступа в одном месте: зависимости FastAPI require_user и ensure_can_modify."""
import logging
import os
from typing import Optional

from fastapi import HTTPException, Request, Security
from fastapi.security import APIKeyHeader

import repository as repo
from db import get_conn
from security import (
    CORS_ORIGINS,
    SESSION_COOKIE,
    InvalidToken,
    decode_token,
    dummy_hash,
    hash_password,
    limiter,
    parse_basic,
    verify_csrf,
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


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _user_from_token(token: str) -> dict:
    try:
        user_id = decode_token(token)
    except InvalidToken:
        raise _unauthorized("Недействительный или просроченный токен")
    with get_conn() as conn:
        user = repo.get_user_by_id(conn, user_id)
    if user is None:
        raise _unauthorized("Недействительный или просроченный токен")
    return user


def _check_csrf(request: Request, session_token: str) -> None:
    """Запросы, меняющие данные и аутентифицированные cookie, требуют CSRF-токен.
    Браузер сам подставляет cookie в запрос с чужого сайта, а заголовок X-CSRF-Token чужой сайт добавить не может."""
    origin = request.headers.get("origin")
    if origin is not None:
        own = f"{request.url.scheme}://{request.headers.get('host', '')}"
        if origin.rstrip("/") not in {*CORS_ORIGINS, own}:
            raise HTTPException(403, "Запрос с чужого сайта отклонён")
    if not verify_csrf(session_token, request.headers.get("x-csrf-token", "")):
        raise HTTPException(403, "Неверный или отсутствующий CSRF-токен")


def require_user(
    request: Request, authorization: Optional[str] = Security(_authorization_header)
) -> dict:
    """Единая точка аутентификации: Basic, Bearer (JWT) или cookie-сессия.
    Возвращает пользователя без хэша пароля."""
    if authorization:
        scheme, _, value = authorization.partition(" ")
        scheme, value = scheme.lower(), value.strip()
        if scheme == "basic":
            credentials = parse_basic(value)
            if credentials is None:
                raise _unauthorized("Неверный логин или пароль")
            user = check_credentials(*credentials)
        elif scheme == "bearer":
            user = _user_from_token(value)
        else:
            raise _unauthorized()
    else:
        session = request.cookies.get(SESSION_COOKIE)
        if not session:
            raise _unauthorized()
        user = _user_from_token(session)
        if request.method not in SAFE_METHODS:
            _check_csrf(request, session)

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
