# Автосервис

Тема №20: **Автосервис**. Сервис учёта автомобилей клиентов и их ремонта для администраторов и мастеров автосервиса.

|                          |                                                                                         |
| ------------------------ | --------------------------------------------------------------------------------------- |
| Главная сущность         | Автомобиль                                                                              |
| Связанная сущность (1:N) | Ремонт                                                                                  |
| Фишка                    | Статус ремонта меняется строго по порядку (принят, в работе, готов), выручка по месяцам |
| Стек                     | Python 3.10+, FastAPI, SQLite, Alembic                                                  |

## Как запустить

```
git clone https://github.com/hqd67/backend-course-cherepanov.git
cd backend-course-cherepanov
python3 -m venv .venv

# macOS / Linux:
source .venv/bin/activate
# Windows (PowerShell):
.venv\Scripts\Activate.ps1

pip install -r requirements.txt
cp .env.example .env
uvicorn main:app --port 8000
```

Сервис работает на `http://localhost:8000`. При старте он сам применяет миграции (`alembic upgrade head`), поэтому таблицы создаются из репозитория, а не руками. Запросы для проверки лежат в `requests.http`, Swagger UI доступен по адресу `http://localhost:8000/docs`.

Данные хранятся в файле `autoservice.db` и переживают перезапуск сервиса.

### Переменные окружения

| Переменная     | Значение по умолчанию           | Описание                    |
| -------------- | ------------------------------- | --------------------------- |
| `DATABASE_URL` | `sqlite:///./autoservice.db`    | строка подключения к базе   |

Образец лежит в `.env.example`, настоящий `.env` в git не попадает (он указан в `.gitignore`).

### Миграции и сиды

```
alembic upgrade head       # применить миграции (то же делает сервис при старте)
alembic downgrade base     # откатить все миграции
python seed.py             # заполнить пустую базу тестовыми данными
python seed.py --reset     # очистить таблицы и заполнить заново
```

Миграции лежат в `migrations/versions/`: `0001` создаёт таблицы `cars` и `repairs`, `0002` создаёт индекс.

## Эндпоинты

| Метод  | Путь                                  | Что делает                                                           | Ответ                    |
| ------ | ------------------------------------- | -------------------------------------------------------------------- | ------------------------ |
| GET    | `/health`                             | Проверка, что сервис жив                                             | 200 `{"status":"ok"}`    |
| POST   | `/api/cars`                           | Создать автомобиль                                                   | 201; 400                 |
| GET    | `/api/cars`                           | Список: `limit`, `offset`, фильтры `brand`, `plate`, `owner`, `year`, поиск `q` | 200; 400      |
| GET    | `/api/cars/{id}`                      | Получить автомобиль                                                  | 200; 404                 |
| PUT    | `/api/cars/{id}`                      | Заменить автомобиль целиком                                          | 200; 400; 404            |
| PATCH  | `/api/cars/{id}`                      | Изменить отдельные поля                                              | 200; 400; 404            |
| DELETE | `/api/cars/{id}`                      | Удалить автомобиль и его ремонты                                     | 204; 404                 |
| POST   | `/api/cars/{id}/repairs`              | Добавить ремонт автомобилю                                           | 201; 400; 404; 409       |
| GET    | `/api/cars/{id}/repairs`              | Список ремонтов автомобиля (`limit`, `offset`, `status`)             | 200; 404                 |
| GET    | `/api/cars/{id}/repairs/{rid}`        | Получить один ремонт                                                 | 200; 404                 |
| PATCH  | `/api/cars/{id}/repairs/{rid}/status` | Сменить статус ремонта по порядку                                    | 200; 400; 404; 409       |
| GET    | `/api/cars/stats`                     | Выручка по месяцам (`?year=2026`)                                    | 200                      |

Ошибки валидации приходят в формате `{"error": "текст", "field": "имя поля"}` с кодом 400. Остальные ошибки приходят как `{"error": "текст"}`.

## ER-диаграмма

```mermaid
erDiagram
    cars ||--o{ repairs : "ремонтируется"
    cars {
        integer id PK
        varchar brand
        varchar plate
        varchar owner
        integer year
    }
    repairs {
        integer id PK
        integer car_id FK
        varchar description
        numeric cost
        varchar status
        datetime created_at
        datetime completed_at
    }
```

Один автомобиль имеет много ремонтов. Внешний ключ `repairs.car_id` ссылается на `cars.id` с каскадным удалением (`ON DELETE CASCADE`).

## Защита от SQL-инъекций

Все значения передаются в SQL параметрами (`?`), а не склеиваются со строкой запроса. Строка `'); DROP TABLE cars;--` сохраняется как обычный текст (пример в `requests.http`). Имена колонок в динамических `UPDATE` берутся из белого списка в `repository.py`.

## Правило темы (409)

Статус ремонта меняется только по порядку: `accepted` → `in_progress` → `done`.

- `PATCH /api/cars/{id}/repairs/{rid}/status` допускает только следующий по порядку статус. Пропуск шага (`accepted` → `done`), откат, повтор и любой переход после `done` дают 409 с объяснением причины.
- Новый ремонт всегда создаётся в статусе `accepted`. Попытка создать сразу `in_progress` или `done` через `POST /api/cars/{id}/repairs` даёт 409.
- Проверка и запись выполняются в одной транзакции. Сам `UPDATE` содержит условие `AND status = <текущий>`, поэтому при гонке двух запросов второй получит 0 изменённых строк и ответ 409.

## Статистика

`GET /api/cars/stats` возвращает выручку по месяцам завершения ремонта (учитываются только ремонты в статусе `done`). Считает база одним запросом:

```sql
SELECT strftime('%Y-%m', completed_at) AS month,
       COUNT(*)  AS repairs_count,
       SUM(cost) AS revenue,
       AVG(cost) AS avg_cost
FROM repairs
WHERE status = 'done'
GROUP BY month
ORDER BY month;
```

Пример ответа:

```json
[{"month": "2026-09", "repairs_count": 2, "revenue": 18500.0, "avg_cost": 9250.0}]
```

## Поиск

`GET /api/cars?q=toyo` ищет подстроку в марке автомобиля без учёта регистра (в том числе для кириллицы). Поиск выполняет база: `py_lower(brand) LIKE ? ESCAPE '\'`, символы `%` и `_` в запросе экранируются.

## Индекс и EXPLAIN

Самый частый запрос: список ремонтов одного автомобиля (`GET /api/cars/{id}/repairs`). Индекс `ix_repairs_car_id` на `repairs(car_id)` создаётся миграцией `0002`.

Запрос:

```sql
EXPLAIN QUERY PLAN
SELECT id, car_id, description, cost, status, created_at, completed_at
FROM repairs WHERE car_id = 1 ORDER BY id LIMIT 10 OFFSET 0;
```

Без индекса (полный просмотр таблицы):

```
SCAN repairs
```

С индексом (база использует индекс):

```
SEARCH repairs USING INDEX ix_repairs_car_id (car_id=?)
```

Повторить проверку:

```
sqlite3 autoservice.db "EXPLAIN QUERY PLAN SELECT id, car_id, description, cost, status, created_at, completed_at FROM repairs WHERE car_id = 1 ORDER BY id LIMIT 10 OFFSET 0;"
```

Вывод получен в SQLite 3.45 на таблице из 2000 ремонтов, в другой версии формат строки может немного отличаться.

## Интерфейс

Документация API: `http://localhost:8000/docs` (Swagger UI).
