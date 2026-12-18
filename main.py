"""Автосервис, Лаба 5: Docker, второй сервис (reports), кэш и события в Redis.

Запуск:
    cp .env.example .env     # и задайте JWT_SECRET, ADMIN_PASSWORD
    pip install -r requirements.txt
    uvicorn main:app --port 8000
Схема базы создаётся миграциями Alembic при старте (или вручную: alembic upgrade head).
Страница:    http://localhost:8000/
Swagger UI:  http://localhost:8000/docs
"""
import logging
import sys
import time
from pathlib import Path
from contextlib import asynccontextmanager
from datetime import datetime
from enum import Enum
from typing import Annotated, Optional

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints, field_validator
from starlette.exceptions import HTTPException as StarletteHTTPException

import integrations
import repository as repo
from auth import check_credentials, ensure_admin, ensure_can_modify, require_user
from db import get_conn, migrate
from security import (
    COOKIE_SECURE,
    CORS_ORIGINS,
    JWT_EXPIRE_MINUTES,
    SESSION_COOKIE,
    create_token,
    csrf_token_for,
    hash_password,
)

# ---------------------------------------------------------------- логи

log = logging.getLogger("api")
log.setLevel(logging.INFO)
_handler = logging.StreamHandler(sys.stdout)  # логи в stdout: их видно в docker compose logs
_handler.setFormatter(logging.Formatter("%(message)s"))
log.addHandler(_handler)
log.propagate = False

# ---------------------------------------------------------------- модели

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Plate = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=20),
]
Year = Annotated[int, Field(strict=True, ge=1900, le=2100)]
Description = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
]
Cost = Annotated[float, Field(strict=True, ge=0, le=10_000_000, allow_inf_nan=False)]


class RepairStatus(str, Enum):
    ACCEPTED = "accepted"        # принят
    IN_PROGRESS = "in_progress"  # в работе
    DONE = "done"                # готов


class CarIn(BaseModel):
    """Тело для POST и PUT: все поля обязательны."""
    brand: Text
    plate: Plate
    owner: Text
    year: Year


class CarPatch(BaseModel):
    """Тело для PATCH: любые поля, но если поле передано, оно не может быть null."""
    brand: Optional[Text] = None
    plate: Optional[Plate] = None
    owner: Optional[Text] = None
    year: Optional[Year] = None

    @field_validator("*", mode="before")
    @classmethod
    def not_null(cls, v):
        if v is None:
            raise ValueError("значение не может быть null")
        return v


class Car(CarIn):
    id: int
    owner_id: Optional[int] = None  # автор записи, ставит сервер


Username = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=50)]
Password = Annotated[str, StringConstraints(min_length=6, max_length=128)]


class RegisterIn(BaseModel):
    """Роль в теле игнорируется: обычная регистрация всегда создаёт роль user."""
    username: Username
    password: Password


class LoginIn(BaseModel):
    username: Username
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    id: int
    username: str
    role: str
    created_at: datetime


class RepairIn(BaseModel):
    description: Description
    cost: Cost
    # Новый ремонт всегда начинается со статуса accepted. Другой статус даёт 409.
    status: Optional[RepairStatus] = None


class StatusIn(BaseModel):
    status: RepairStatus


class Repair(BaseModel):
    id: int
    car_id: int
    description: str
    cost: float
    status: RepairStatus
    created_at: datetime
    completed_at: Optional[datetime] = None


class MonthRevenue(BaseModel):
    month: str  # YYYY-MM
    repairs_count: int
    revenue: float
    avg_cost: float


# ---------------------------------------------------------------- приложение


@asynccontextmanager
async def lifespan(app: FastAPI):
    migrate()       # схема создаётся из репозитория: alembic upgrade head
    ensure_admin()  # администратор создаётся из ADMIN_USERNAME / ADMIN_PASSWORD
    yield


app = FastAPI(title="Автосервис: автомобили и ремонты (Лаба 5)", lifespan=lifespan)


# CORS: только перечисленные сайты (не "*", иначе нельзя разрешить cookie)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
    expose_headers=["X-Total-Count", "Retry-After", "Location", "X-Cache", "X-Work-Order"],
)

FRONTEND_DIR = Path(__file__).resolve().parent / "frontend"

# Политика для страницы: скрипты и стили только с нашего сайта, без 'unsafe-inline'
PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; object-src 'none'; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"  # на всех ответах, включая ошибки
    return response


@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    ms = (time.perf_counter() - start) * 1000
    log.info("%s %s %d %.1fms", request.method, request.url.path, response.status_code, ms)
    return response


# --- единый формат ошибок

@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    err = exc.errors()[0]
    field = next(
        (p for p in err["loc"] if isinstance(p, str) and p not in ("body", "query", "path")),
        "body",
    )
    kind = err["type"]
    if kind == "json_invalid":
        text = "Некорректный JSON"
    elif kind == "missing":
        text = f"Поле {field} обязательно"
    else:
        text = f"Поле {field}: {err['msg']}"
    return JSONResponse({"error": text, "field": field}, status_code=400)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    return JSONResponse(
        {"error": str(exc.detail)},
        status_code=exc.status_code,
        headers=getattr(exc, "headers", None),  # WWW-Authenticate, Retry-After
    )


@app.exception_handler(repo.NotFound)
async def not_found(request: Request, exc: repo.NotFound):
    return JSONResponse({"error": str(exc)}, status_code=404)


@app.exception_handler(repo.Conflict)
async def conflict(request: Request, exc: repo.Conflict):
    return JSONResponse({"error": str(exc)}, status_code=409)


def parse_id(raw: str) -> int:
    """Нечисловой или нереальный id считается несуществующим (404)."""
    if not (raw.isascii() and raw.isdigit()) or len(raw) > 18:
        raise repo.NotFound("Запись не найдена")
    return int(raw)


# ---------------------------------------------------------------- /health

@app.get("/health")
def health():
    return {"status": "ok"}


# ---------------------------------------------------------------- пользователи и вход

@app.post("/auth/register", response_model=UserOut, status_code=201)
def register(data: RegisterIn):
    """Регистрация. Повтор логина (без учёта регистра) даёт 409."""
    password_hash = hash_password(data.password)  # в базе только хэш argon2
    with get_conn() as conn:
        return repo.create_user(conn, data.username, password_hash, "user")


@app.post("/auth/login")
def login(data: LoginIn):
    """Вход по логину и паролю, возвращает JWT для заголовка Authorization: Bearer."""
    user = check_credentials(data.username, data.password)
    return {
        "access_token": create_token(user["id"]),
        "token_type": "bearer",
        "expires_in": JWT_EXPIRE_MINUTES * 60,
    }


@app.get("/auth/me", response_model=UserOut)
def me(user: dict = Depends(require_user)):
    """Текущий пользователь (Basic или Bearer), без пароля и хэша."""
    return user


@app.post("/auth/session")
def create_session(data: LoginIn, response: Response):
    """Вход через cookie: токен кладётся в HttpOnly-cookie, JavaScript его не видит.
    В ответе csrf_token, его страница шлёт в заголовке X-CSRF-Token при изменениях."""
    user = check_credentials(data.username, data.password)
    token = create_token(user["id"])
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=JWT_EXPIRE_MINUTES * 60,
        httponly=True,
        samesite="strict",
        secure=COOKIE_SECURE,
        path="/",
    )
    public = {k: v for k, v in user.items() if k != "password_hash"}
    return {"user": public, "csrf_token": csrf_token_for(token)}


@app.get("/auth/session")
def get_session(request: Request, user: dict = Depends(require_user)):
    """Текущая сессия (для страницы после перезагрузки): пользователь и CSRF-токен."""
    token = request.cookies.get(SESSION_COOKIE)
    return {"user": user, "csrf_token": csrf_token_for(token) if token else None}


@app.delete("/auth/session", status_code=204)
def delete_session(user: dict = Depends(require_user)):
    """Выход: удаляет cookie."""
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


# ---------------------------------------------------------------- статистика
# Объявлена до /api/cars/{car_id}, иначе "stats" попадёт в {car_id}.

@app.get("/api/cars/stats", response_model=list[MonthRevenue])
def revenue_stats(response: Response, year: Optional[int] = Query(None, ge=1970, le=2100)):
    """Выручка по месяцам: сумма стоимости ремонтов в статусе 'готов'.
    Тяжёлый агрегатный запрос кэшируется в Redis; заголовок X-Cache: HIT или MISS."""
    key = f"stats:{year or 'all'}"
    cached = integrations.cache_get(key)
    if cached is not None:
        response.headers["X-Cache"] = "HIT"
        return cached
    with get_conn() as conn:
        data = repo.revenue_by_month(conn, year)
    integrations.cache_set(key, data)
    response.headers["X-Cache"] = "MISS"
    return data


# ---------------------------------------------------------------- автомобили

@app.post("/api/cars", response_model=Car, status_code=201)
def create_car(data: CarIn, response: Response, user: dict = Depends(require_user)):
    with get_conn() as conn:
        car = repo.create_car(conn, data.model_dump(), user["id"])
    integrations.cache_invalidate("stats:")
    response.headers["Location"] = f"/api/cars/{car['id']}"
    return car


@app.get("/api/cars", response_model=list[Car])
def list_cars(
    response: Response,
    limit: int = Query(10, ge=1, le=100),
    offset: int = Query(0, ge=0),
    brand: Optional[str] = None,
    plate: Optional[str] = None,
    owner: Optional[str] = None,
    year: Optional[int] = None,
    q: Optional[str] = Query(None, description="Поиск по марке без учёта регистра"),
):
    with get_conn() as conn:
        items, total = repo.list_cars(conn, limit, offset, brand, plate, owner, year, q)
    response.headers["X-Total-Count"] = str(total)
    return items


@app.get("/api/cars/{car_id}", response_model=Car)
def get_car(car_id: str):
    with get_conn() as conn:
        return repo.get_car(conn, parse_id(car_id))


@app.put("/api/cars/{car_id}", response_model=Car)
def replace_car(car_id: str, data: CarIn, user: dict = Depends(require_user)):
    cid = parse_id(car_id)
    with get_conn() as conn:
        ensure_can_modify(user, repo.get_car(conn, cid))
        car = repo.update_car(conn, cid, data.model_dump())
    integrations.cache_invalidate("stats:")
    return car


@app.patch("/api/cars/{car_id}", response_model=Car)
def patch_car(car_id: str, data: CarPatch, user: dict = Depends(require_user)):
    cid = parse_id(car_id)
    with get_conn() as conn:
        ensure_can_modify(user, repo.get_car(conn, cid))
        car = repo.update_car(conn, cid, data.model_dump(exclude_unset=True))
    integrations.cache_invalidate("stats:")
    return car


@app.delete("/api/cars/{car_id}", status_code=204)
def delete_car(car_id: str, user: dict = Depends(require_user)):
    cid = parse_id(car_id)
    with get_conn() as conn:
        ensure_can_modify(user, repo.get_car(conn, cid))
        repo.delete_car(conn, cid)
    integrations.cache_invalidate("stats:")
    return Response(status_code=204)


# ---------------------------------------------------------------- ремонты (1:N)

@app.post("/api/cars/{car_id}/repairs", response_model=Repair, status_code=201)
def create_repair(
    car_id: str, data: RepairIn, response: Response, user: dict = Depends(require_user)
):
    cid = parse_id(car_id)
    status = data.status.value if data.status else None
    with get_conn() as conn:
        ensure_can_modify(user, repo.get_car(conn, cid))  # ремонты добавляет владелец авто или админ
        repair = repo.create_repair(conn, cid, data.description, data.cost, status)
        # Наряд-заказ оформляет второй сервис. Если он недоступен, исключение 503 откатывает
        # транзакцию, и ремонт без наряд-заказа не сохраняется.
        order = integrations.register_work_order(cid, data.description, data.cost)
    integrations.cache_invalidate("stats:")
    integrations.publish_event(
        "repair.created",
        car_id=cid,
        repair_id=repair["id"],
        description=repair["description"],
        cost=repair["cost"],
    )
    if order:
        response.headers["X-Work-Order"] = str(order.get("number", ""))
    response.headers["Location"] = f"/api/cars/{cid}/repairs/{repair['id']}"
    return repair


@app.get("/api/cars/{car_id}/repairs", response_model=list[Repair])
def list_repairs(
    car_id: str,
    limit: int = Query(10, ge=1, le=100),
    offset: int = Query(0, ge=0),
    status: Optional[RepairStatus] = None,
):
    with get_conn() as conn:
        return repo.list_repairs(
            conn, parse_id(car_id), limit, offset, status.value if status else None
        )


@app.get("/api/cars/{car_id}/repairs/{repair_id}", response_model=Repair)
def get_repair(car_id: str, repair_id: str):
    with get_conn() as conn:
        return repo.get_repair(conn, parse_id(car_id), parse_id(repair_id))


@app.patch("/api/cars/{car_id}/repairs/{repair_id}/status", response_model=Repair)
def change_repair_status(
    car_id: str, repair_id: str, data: StatusIn, user: dict = Depends(require_user)
):
    """accepted -> in_progress -> done, без пропуска шагов (иначе 409).
    Проверка и запись выполняются в одной транзакции."""
    cid = parse_id(car_id)
    with get_conn() as conn:
        ensure_can_modify(user, repo.get_car(conn, cid))
        repair = repo.change_status(conn, cid, parse_id(repair_id), data.status.value)
    integrations.cache_invalidate("stats:")
    integrations.publish_event(
        "repair.status_changed", car_id=cid, repair_id=repair["id"], status=repair["status"]
    )
    return repair


# ---------------------------------------------------------------- веб-страница
# Страницу отдаёт сам бэкенд, поэтому страница и API на одном origin.

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(FRONTEND_DIR / "index.html", headers=PAGE_HEADERS)


app.mount("/static", StaticFiles(directory=FRONTEND_DIR / "static"), name="static")
