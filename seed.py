"""Сиды: заполняет пустую базу тестовыми данными.

    python seed.py            # заполнить, если база пустая
    python seed.py --reset    # очистить автомобили и ремонты и заполнить заново

Администратор создаётся из ADMIN_USERNAME / ADMIN_PASSWORD (.env), а демо-автомобили
получают его как автора (owner_id).
"""
import sys

from auth import ensure_admin
from db import get_conn, migrate

CARS = [
    ("Toyota", "A123BC777", "Иванов", 2018),
    ("Lada", "B456CD099", "Петров", 2012),
    ("BMW", "C789EF152", "Сидоров", 2020),
    ("Skoda", "E321KH077", "Иванов", 2016),
]

# (индекс машины в CARS, описание, стоимость, статус, дата завершения)
REPAIRS = [
    (0, "Замена масла", 3500, "done", "2026-08-12T10:00:00"),
    (0, "Замена тормозных колодок", 6500, "done", "2026-09-10T14:30:00"),
    (1, "Ремонт подвески", 12000, "done", "2026-09-22T12:00:00"),
    (1, "Замена ремня ГРМ", 9000, "done", "2026-10-05T09:15:00"),
    (2, "Диагностика двигателя", 1500, "in_progress", None),
    (3, "Покраска бампера", 8000, "accepted", None),
]


def main() -> None:
    migrate()
    admin_id = ensure_admin()  # None, если ADMIN_* не заданы
    with get_conn() as conn:
        if "--reset" in sys.argv:
            conn.execute("DELETE FROM repairs")
            conn.execute("DELETE FROM cars")
        if conn.execute("SELECT COUNT(*) FROM cars").fetchone()[0] > 0:
            print("База не пустая, сиды не применены (используйте --reset)")
            return
        car_ids = []
        for brand, plate, owner, year in CARS:
            cur = conn.execute(
                "INSERT INTO cars (brand, plate, owner, year, owner_id) VALUES (?, ?, ?, ?, ?)",
                (brand, plate, owner, year, admin_id),
            )
            car_ids.append(cur.lastrowid)
        for idx, description, cost, status, completed_at in REPAIRS:
            conn.execute(
                "INSERT INTO repairs (car_id, description, cost, status, created_at, completed_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (car_ids[idx], description, cost, status, "2026-08-01T09:00:00", completed_at),
            )
    print(f"Добавлено: автомобилей {len(CARS)}, ремонтов {len(REPAIRS)}, администратор id={admin_id}")


if __name__ == "__main__":
    main()
