"""Все запросы к базе. Значения всегда передаются параметрами (?),
в текст SQL подставляются только константы из этого файла."""
import sqlite3
from datetime import datetime, timezone
from typing import Optional


class NotFound(Exception):
    """Запись не найдена (404)."""


class Conflict(Exception):
    """Нарушено правило предметной области (409)."""


CAR_COLUMNS = "id, brand, plate, owner, year"
REPAIR_COLUMNS = "id, car_id, description, cost, status, created_at, completed_at"
CAR_FIELDS = ("brand", "plate", "owner", "year")  # белый список для UPDATE

# Статус ремонта меняется только по порядку, без пропуска шагов
NEXT_STATUS = {"accepted": "in_progress", "in_progress": "done", "done": None}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ------------------------------------------------------------------ автомобили

def get_car(conn: sqlite3.Connection, car_id: int) -> dict:
    row = conn.execute(f"SELECT {CAR_COLUMNS} FROM cars WHERE id = ?", (car_id,)).fetchone()
    if row is None:
        raise NotFound("Автомобиль не найден")
    return dict(row)


def create_car(conn, data: dict) -> dict:
    cur = conn.execute(
        "INSERT INTO cars (brand, plate, owner, year) VALUES (?, ?, ?, ?)",
        (data["brand"], data["plate"], data["owner"], data["year"]),
    )
    return get_car(conn, cur.lastrowid)


def list_cars(
    conn,
    limit: int,
    offset: int,
    brand: Optional[str] = None,
    plate: Optional[str] = None,
    owner: Optional[str] = None,
    year: Optional[int] = None,
    q: Optional[str] = None,
) -> tuple[list[dict], int]:
    where: list[str] = []
    params: list = []
    for column, value in (("brand", brand), ("plate", plate), ("owner", owner)):
        if value is not None:
            where.append(f"py_lower({column}) = ?")  # column берётся из кортежа выше
            params.append(value.strip().lower())
    if year is not None:
        where.append("year = ?")
        params.append(year)
    if q is not None and q.strip():
        # поиск по названию (марке) без учёта регистра: ищет база
        where.append("py_lower(brand) LIKE ? ESCAPE '\\'")
        params.append("%" + _escape_like(q.strip().lower()) + "%")

    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute(f"SELECT COUNT(*) FROM cars{where_sql}", params).fetchone()[0]
    rows = conn.execute(
        f"SELECT {CAR_COLUMNS} FROM cars{where_sql} ORDER BY id LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()
    return [dict(r) for r in rows], total


def update_car(conn, car_id: int, fields: dict) -> dict:
    fields = {k: v for k, v in fields.items() if k in CAR_FIELDS}
    if not fields:
        return get_car(conn, car_id)
    assignments = ", ".join(f"{name} = ?" for name in fields)  # имена из белого списка
    cur = conn.execute(
        f"UPDATE cars SET {assignments} WHERE id = ?", [*fields.values(), car_id]
    )
    if cur.rowcount == 0:
        raise NotFound("Автомобиль не найден")
    return get_car(conn, car_id)


def delete_car(conn, car_id: int) -> None:
    cur = conn.execute("DELETE FROM cars WHERE id = ?", (car_id,))
    if cur.rowcount == 0:
        raise NotFound("Автомобиль не найден")


# ------------------------------------------------------------------ ремонты

def get_repair(conn, car_id: int, repair_id: int) -> dict:
    row = conn.execute(
        f"SELECT {REPAIR_COLUMNS} FROM repairs WHERE id = ? AND car_id = ?",
        (repair_id, car_id),
    ).fetchone()
    if row is None:
        raise NotFound("Ремонт не найден")
    return dict(row)


def create_repair(
    conn, car_id: int, description: str, cost: float, status: Optional[str] = None
) -> dict:
    get_car(conn, car_id)  # 404, если автомобиля нет
    if status not in (None, "accepted"):
        raise Conflict(
            f"Новый ремонт создаётся в статусе 'accepted', нельзя сразу '{status}': "
            "статусы меняются только по порядку, без пропуска шагов"
        )
    cur = conn.execute(
        "INSERT INTO repairs (car_id, description, cost, status, created_at) "
        "VALUES (?, ?, ?, 'accepted', ?)",
        (car_id, description, cost, _now()),
    )
    return get_repair(conn, car_id, cur.lastrowid)


def list_repairs(
    conn, car_id: int, limit: int, offset: int, status: Optional[str] = None
) -> list[dict]:
    get_car(conn, car_id)
    where = "car_id = ?"
    params: list = [car_id]
    if status is not None:
        where += " AND status = ?"
        params.append(status)
    rows = conn.execute(
        f"SELECT {REPAIR_COLUMNS} FROM repairs WHERE {where} ORDER BY id LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()
    return [dict(r) for r in rows]


def change_status(conn, car_id: int, repair_id: int, new_status: str) -> dict:
    """Проверка правила и запись в одной транзакции (commit делает get_conn)."""
    repair = get_repair(conn, car_id, repair_id)
    current = repair["status"]
    allowed = NEXT_STATUS[current]
    if new_status != allowed:
        if allowed is None:
            raise Conflict(f"Ремонт уже в статусе '{current}', дальше менять нечего")
        raise Conflict(
            f"Нельзя перейти из '{current}' в '{new_status}': "
            f"следующий допустимый статус '{allowed}'"
        )
    completed_at = _now() if new_status == "done" else None
    # условие AND status = ? защищает от гонки: если статус успели сменить, 0 строк
    cur = conn.execute(
        "UPDATE repairs SET status = ?, completed_at = COALESCE(?, completed_at) "
        "WHERE id = ? AND car_id = ? AND status = ?",
        (new_status, completed_at, repair_id, car_id, current),
    )
    if cur.rowcount == 0:
        raise Conflict("Статус ремонта уже изменили, повторите запрос")
    return get_repair(conn, car_id, repair_id)


# ------------------------------------------------------------------ статистика

def revenue_by_month(conn, year: Optional[int] = None) -> list[dict]:
    """Выручка по месяцам: GROUP BY, COUNT, SUM, AVG считает база."""
    sql = (
        "SELECT strftime('%Y-%m', completed_at) AS month, "
        "COUNT(*) AS repairs_count, SUM(cost) AS revenue, AVG(cost) AS avg_cost "
        "FROM repairs WHERE status = 'done'"
    )
    params: list = []
    if year is not None:
        sql += " AND strftime('%Y', completed_at) = ?"
        params.append(str(year))
    sql += " GROUP BY month ORDER BY month"
    return [
        {
            "month": r["month"],
            "repairs_count": r["repairs_count"],
            "revenue": round(r["revenue"], 2),
            "avg_cost": round(r["avg_cost"], 2),
        }
        for r in conn.execute(sql, params).fetchall()
    ]
