"""Пароли, JWT, разбор Basic и лимит попыток входа. Без привязки к FastAPI."""
import base64
import binascii
import hmac
import logging
import math
import os
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")
log = logging.getLogger("api")

# ------------------------------------------------------------------ пароли (argon2)

_hasher = PasswordHasher()
_dummy_hash: Optional[str] = None


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(stored_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(stored_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def dummy_hash() -> str:
    """Хэш для проверки при несуществующем логине: время ответа не выдаёт, есть ли такой пользователь."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password("dummy-password-for-timing")
    return _dummy_hash


# ------------------------------------------------------------------ JWT

JWT_SECRET = os.getenv("JWT_SECRET")
if not JWT_SECRET:
    JWT_SECRET = secrets.token_urlsafe(32)
    log.warning("JWT_SECRET не задан: сгенерирован временный секрет, токены перестанут работать после перезапуска")
JWT_EXPIRE_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", "30"))
JWT_ALGORITHM = "HS256"


class InvalidToken(Exception):
    """Токен подделан, просрочен или имеет неверный формат."""


def create_token(user_id: int, expires_minutes: Optional[float] = None) -> str:
    now = datetime.now(timezone.utc)
    minutes = JWT_EXPIRE_MINUTES if expires_minutes is None else expires_minutes
    payload = {"sub": str(user_id), "iat": now, "exp": now + timedelta(minutes=minutes)}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> int:
    try:
        payload = jwt.decode(
            token,
            JWT_SECRET,
            algorithms=[JWT_ALGORITHM],  # фиксируем алгоритм, "none" не пройдёт
            options={"require": ["exp", "sub"]},
        )
        return int(payload["sub"])
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise InvalidToken(str(exc)) from exc


# ------------------------------------------------------------------ Basic

def parse_basic(value: str) -> Optional[tuple[str, str]]:
    """'dXNlcjpwYXNz' -> ('user', 'pass'). Пароль может содержать двоеточия."""
    try:
        raw = base64.b64decode(value, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    username, sep, password = raw.partition(":")
    if not sep or not username:
        return None
    return username, password


# ------------------------------------------------------------------ лимит попыток входа

class LoginLimiter:
    """Не больше max_attempts неудачных входов на логин за window секунд."""

    def __init__(self, max_attempts: int = 5, window: float = 60.0, clock=time.monotonic):
        self.max_attempts = max_attempts
        self.window = window
        self._clock = clock
        self._fails: dict[str, deque] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> Optional[deque]:
        q = self._fails.get(key)
        if q is None:
            return None
        while q and now - q[0] >= self.window:
            q.popleft()
        if not q:
            del self._fails[key]
            return None
        return q

    def retry_after(self, key: str) -> int:
        """0, если вход разрешён; иначе через сколько секунд можно пробовать снова."""
        with self._lock:
            now = self._clock()
            q = self._prune(key, now)
            if q is None or len(q) < self.max_attempts:
                return 0
            return max(1, math.ceil(self.window - (now - q[0])))

    def fail(self, key: str) -> None:
        with self._lock:
            now = self._clock()
            if len(self._fails) > 10_000:  # защита от разрастания памяти
                for k in list(self._fails):
                    self._prune(k, now)
            self._fails.setdefault(key, deque()).append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._fails.pop(key, None)


limiter = LoginLimiter()


# ------------------------------------------------------------------ cookie-сессия и CSRF

SESSION_COOKIE = "session"
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").strip().lower() in ("1", "true", "yes")

# Сайты, которым разрешён доступ к API из браузера (CORS) и запросы с cookie (проверка Origin)
CORS_ORIGINS = [
    o.strip().rstrip("/")
    for o in os.getenv(
        "CORS_ORIGINS", "http://localhost:5173,http://localhost:8000,http://127.0.0.1:8000"
    ).split(",")
    if o.strip()
]


def csrf_token_for(session_token: str) -> str:
    """CSRF-токен без хранения на сервере: HMAC от значения сессионной cookie.
    Чужой сайт не может ни прочитать, ни подобрать его."""
    return hmac.new(JWT_SECRET.encode(), session_token.encode(), "sha256").hexdigest()


def verify_csrf(session_token: str, given: str) -> bool:
    return bool(given) and hmac.compare_digest(csrf_token_for(session_token), given)
