"""Автосервис, Лаба 2: данные в SQLite, вторая сущность (ремонты), миграции.

Запуск:
    cp .env.example .env
    pip install -r requirements.txt
    uvicorn main:app --port 8000
Схема базы создаётся миграциями Alembic при старте (или вручную: alembic upgrade head).
Swagger UI: http://localhost:8000/docs
"""
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime
from enum import Enum
from typing import Annotated, Optional

from fastapi import FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints, field_validator
from starlette.exceptions import HTTPException as StarletteHTTPException

import repository as repo
from db import get_conn, migrate

# ---------------------------------------------------------------- логи

log = logging.getLogger("api")
log.setLevel(logging.INFO)
_handler = logging.StreamHandler()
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
    migrate()  # схема создаётся из репозитория: alembic upgrade head
    yield


app = FastAPI(title="Автосервис: автомобили и ремонты (Лаба 2)", lifespan=lifespan)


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
    return JSONResponse({"error": str(exc.detail)}, status_code=exc.status_code)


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


# ---------------------------------------------------------------- статистика
# Объявлена до /api/cars/{car_id}, иначе "stats" попадёт в {car_id}.

@app.get("/api/cars/stats", response_model=list[MonthRevenue])
def revenue_stats(year: Optional[int] = Query(None, ge=1970, le=2100)):
    """Выручка по месяцам: сумма стоимости ремонтов в статусе 'готов'."""
    with get_conn() as conn:
        return repo.revenue_by_month(conn, year)


# ---------------------------------------------------------------- автомобили

@app.post("/api/cars", response_model=Car, status_code=201)
def create_car(data: CarIn, response: Response):
    with get_conn() as conn:
        car = repo.create_car(conn, data.model_dump())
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
def replace_car(car_id: str, data: CarIn):
    with get_conn() as conn:
        return repo.update_car(conn, parse_id(car_id), data.model_dump())


@app.patch("/api/cars/{car_id}", response_model=Car)
def patch_car(car_id: str, data: CarPatch):
    with get_conn() as conn:
        return repo.update_car(conn, parse_id(car_id), data.model_dump(exclude_unset=True))


@app.delete("/api/cars/{car_id}", status_code=204)
def delete_car(car_id: str):
    with get_conn() as conn:
        repo.delete_car(conn, parse_id(car_id))
    return Response(status_code=204)


# ---------------------------------------------------------------- ремонты (1:N)

@app.post("/api/cars/{car_id}/repairs", response_model=Repair, status_code=201)
def create_repair(car_id: str, data: RepairIn, response: Response):
    cid = parse_id(car_id)
    status = data.status.value if data.status else None
    with get_conn() as conn:
        repair = repo.create_repair(conn, cid, data.description, data.cost, status)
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
def change_repair_status(car_id: str, repair_id: str, data: StatusIn):
    """accepted -> in_progress -> done, без пропуска шагов (иначе 409).
    Проверка и запись выполняются в одной транзакции."""
    with get_conn() as conn:
        return repo.change_status(
            conn, parse_id(car_id), parse_id(repair_id), data.status.value
        )
