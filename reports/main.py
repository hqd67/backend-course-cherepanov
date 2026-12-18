"""Сервис отчётов (второй сервис): оформляет наряд-заказы для ремонтов.

Основной бэкенд обращается к нему по HTTP по имени сервиса: http://reports:8001
"""
import logging
import sys
import time
import uuid

from fastapi import FastAPI, Request
from pydantic import BaseModel, Field

log = logging.getLogger("reports")
log.setLevel(logging.INFO)
_handler = logging.StreamHandler(sys.stdout)
_handler.setFormatter(logging.Formatter("%(message)s"))
log.addHandler(_handler)
log.propagate = False

VAT_RATE = 0.20  # НДС

app = FastAPI(title="Сервис отчётов")


@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    ms = (time.perf_counter() - start) * 1000
    log.info("%s %s %d %.1fms", request.method, request.url.path, response.status_code, ms)
    return response


class WorkOrderIn(BaseModel):
    car_id: int
    description: str = Field(min_length=1, max_length=1000)
    cost: float = Field(ge=0)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/work-orders", status_code=201)
def create_work_order(data: WorkOrderIn):
    """Выдаёт номер наряд-заказа и считает сумму с НДС."""
    return {
        "number": "WO-" + uuid.uuid4().hex[:8].upper(),
        "car_id": data.car_id,
        "cost": data.cost,
        "vat": round(data.cost * VAT_RATE, 2),
        "total": round(data.cost * (1 + VAT_RATE), 2),
    }
