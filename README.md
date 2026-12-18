# Автосервис

Тема №20: **Автосервис**. Сервис учёта автомобилей клиентов и их ремонта для администраторов и мастеров автосервиса. Есть веб-страница, которая работает с API.

|                          |                                                                                         |
| ------------------------ | --------------------------------------------------------------------------------------- |
| Главная сущность         | Автомобиль                                                                              |
| Связанная сущность (1:N) | Ремонт                                                                                  |
| Фишка                    | Статус ремонта меняется строго по порядку (принят, в работе, готов), выручка по месяцам |
| Стек                     | Python 3.10+, FastAPI, SQLite, Alembic, argon2, JWT; страница на чистом HTML, CSS и JavaScript; Docker Compose, nginx, Redis |

## Запуск в Docker (основной способ)

Нужен Docker с Compose (Docker Desktop на Mac и Windows).

```
git clone https://github.com/hqd67/backend-course-cherepanov.git
cd backend-course-cherepanov
cp .env.example .env          # необязательно: без .env работают значения по умолчанию
docker compose up --build
```

После запуска:

| Адрес                          | Что там                                              |
| ------------------------------ | ---------------------------------------------------- |
| `http://localhost:8080`        | единая точка входа (nginx): на `/` страница, на `/api` бэкенд |
| `http://localhost:8000`        | бэкенд напрямую (страница, API, `/docs`)             |

Администратор создаётся при старте из `ADMIN_USERNAME` и `ADMIN_PASSWORD`. Тестовые данные: `docker compose exec backend python seed.py`.

### Сервисы

```mermaid
flowchart LR
    Browser[Браузер] -->|8080| web[web: nginx]
    Browser -->|8000| backend
    web -->|"/api, /auth"| backend
    backend -->|"HTTP /work-orders"| reports
    backend -->|кэш и события| redis[(redis)]
    redis --> notifier
    backend --- data[("volume app_data: SQLite")]
```

| Сервис     | Назначение                                                                            |
| ---------- | ------------------------------------------------------------------------------------- |
| `backend`  | основной сервис (свой `Dockerfile`), база SQLite лежит в именованном volume `app_data` |
| `reports`  | второй сервис в отдельном контейнере: оформляет наряд-заказ для ремонта               |
| `redis`    | кэш статистики и очередь событий (Redis Stream)                                       |
| `notifier` | отдельный сервис-получатель: читает события из Redis и пишет их в лог                 |
| `web`      | nginx: отдаёт страницу и проксирует `/api`, `/auth`, `/health`, `/docs` на бэкенд      |

База данных: SQLite-файл `/data/autoservice.db` в volume `app_data`, поэтому отдельный контейнер с СУБД не нужен.

### Команды

```
docker compose up --build        # собрать и запустить
docker compose logs -f backend   # логи бэкенда: по строке на каждый запрос, например "GET /api/cars 200 1.3ms"
docker compose ps                # состояние сервисов
docker compose down              # остановить; данные базы остаются в volume
docker compose down -v           # остановить и удалить volume (данные пропадут)
```

**Данные переживают перезапуск.** Создайте автомобиль, выполните `docker compose down` и снова `docker compose up`: запись на месте, потому что файл базы лежит в volume `app_data`.

### Второй сервис и ответ 503

При создании ремонта (`POST /api/cars/{id}/repairs`) бэкенд обращается по HTTP к `http://reports:8001/work-orders` (в Compose сервисы видят друг друга по имени) и получает номер наряд-заказа (заголовок `X-Work-Order` в ответе). Если сервис `reports` недоступен, бэкенд отвечает **503** с понятным текстом и заголовком `Retry-After`, а ремонт не сохраняется: транзакция откатывается. Это временная ошибка зависимости, а не поломка самого бэкенда (500).

Проверка:

```
docker compose stop reports      # POST /api/cars/{id}/repairs теперь отвечает 503
docker compose start reports     # снова 201
```

### Кэш в Redis

`GET /api/cars/stats` (агрегатный запрос по ремонтам) кэшируется в Redis на 60 секунд. Заголовок `X-Cache: MISS` означает, что ответ посчитала база, `X-Cache: HIT` значит, что он взят из кэша. Любое изменение автомобилей и ремонтов (создание, правка, удаление, смена статуса) сбрасывает кэш. Если Redis недоступен, запрос просто считается из базы.

```
curl -i http://localhost:8000/api/cars/stats    # X-Cache: MISS
curl -i http://localhost:8000/api/cars/stats    # X-Cache: HIT
```

### События через брокер

После создания ремонта и смены его статуса бэкенд кладёт событие (`repair.created`, `repair.status_changed`) в Redis Stream `repair-events`. Отдельный сервис `notifier` читает поток через группу потребителей (события не теряются, если он был остановлен) и пишет строку в лог:

```
docker compose logs -f notifier
notify type='repair.created' car_id='1' repair_id='5' description='Замена масла' cost='3500.0'
```

Если брокер недоступен, основной запрос всё равно выполняется.

### Прокси

`web` (nginx, конфиг `nginx/default.conf`) отдаёт страницу на `/` вместе с заголовком `Content-Security-Policy` и проксирует `/api`, `/auth`, `/health`, `/docs` на `backend:8000`. Cookie-вход и CSRF-проверка работают и через прокси: nginx передаёт заголовок `Host` без изменений.

### GitHub Actions

- `.github/workflows/ci.yml`: на каждый push и pull request ставит зависимости, запускает автотесты API (`pytest`: создание, 404, 401, а также 403, 400 и правило статусов 409) и собирает Docker-образы (`docker compose build`).
- `.github/workflows/backcheck.yml`: проверка чекером `backcheck` на каждом pull request.

Локально тесты запускаются так: `pip install -r requirements.txt -r requirements-dev.txt && pytest`.

Публичный деплой по `https://` не выполнялся.

## Запуск без Docker (для разработки)

```
git clone https://github.com/hqd67/backend-course-cherepanov.git
cd backend-course-cherepanov
python3 -m venv .venv

# macOS / Linux:
source .venv/bin/activate
# Windows (PowerShell):
.venv\Scripts\Activate.ps1

pip install -r requirements.txt
cp .env.example .env      # затем замените JWT_SECRET на свою случайную строку
uvicorn main:app --port 8000
```

Сервис работает на `http://localhost:8000`. При старте он применяет миграции (`alembic upgrade head`) и создаёт администратора из окружения.

- **Веб-страница:** `http://localhost:8000/` (её отдаёт сам бэкенд).
- **Swagger UI:** `http://localhost:8000/docs` (кнопка **Authorize**: вставьте `Basic <base64>` или `Bearer <токен>`).
- **Запросы для проверки:** `requests.http`.

Чтобы сразу увидеть данные и войти под администратором, выполните `python seed.py` и войдите на странице с логином и паролем из `ADMIN_USERNAME` и `ADMIN_PASSWORD`.

### Переменные окружения

| Переменная           | Описание                                                  |
| -------------------- | --------------------------------------------------------- |
| `DATABASE_URL`       | строка подключения к базе, по умолчанию `sqlite:///./autoservice.db` |
| `JWT_SECRET`         | секрет для подписи токенов                                |
| `JWT_EXPIRE_MINUTES` | время жизни токена в минутах, по умолчанию 30             |
| `ADMIN_USERNAME`     | логин администратора                                      |
| `ADMIN_PASSWORD`     | пароль администратора (в базу попадает только хэш)        |
| `CORS_ORIGINS`       | сайты, которым разрешён доступ к API из браузера, через запятую |
| `COOKIE_SECURE`      | `true` при работе по HTTPS: cookie получает флаг `Secure` |
| `REPORTS_URL`        | адрес второго сервиса (в Compose `http://reports:8001`); пусто: сервис отключён |
| `REDIS_URL`          | адрес Redis (в Compose `redis://redis:6379/0`); пусто: кэш и события отключены |
| `STATS_CACHE_TTL`    | время жизни кэша статистики в секундах, по умолчанию 60   |

Образец лежит в `.env.example`, настоящий `.env` в git не попадает (он указан в `.gitignore`).

### Миграции и сиды

```
alembic upgrade head       # применить миграции (то же делает сервис при старте)
alembic downgrade -1       # откатить последнюю миграцию
python seed.py             # создать админа и заполнить пустую базу тестовыми данными
python seed.py --reset     # очистить автомобили и ремонты и заполнить заново
```

Миграции в `migrations/versions/`: `0001` таблицы `cars` и `repairs`, `0002` индекс, `0003` таблица `users` и колонка `cars.owner_id`.

## Веб-страница

Одна страница на чистом HTML, CSS и JavaScript без сборки и фреймворков. Файлы лежат в `frontend/`: `index.html`, `static/app.js`, `static/style.css`.

![Интерфейс автосервиса](docs/screenshot.png)

Что умеет страница:

- список автомобилей с поиском по марке и постраничной навигацией, данные запрашиваются у `GET /api/cars` (видно во вкладке Network);
- вход, регистрация и выход; без входа список читать можно, а кнопок «Добавить», «Изменить», «Удалить» нет;
- создание, редактирование и удаление автомобиля; кнопки изменения показываются только автору записи и администратору;
- страница автомобиля (`#/cars/<id>`) со списком его ремонтов, формой добавления ремонта и кнопкой перевода в следующий статус;
- блок «Выручка по месяцам» из `GET /api/cars/stats`;
- понятные тексты ошибок: 400 («Проверьте поле «Марка»: не может быть пустым»), 401, 403, 404, 409, 429 и «нет связи с сервером».

## Безопасность в браузере

**XSS.** Весь текст из API выводится через `textContent` и `createTextNode` (функция `h()` в `app.js`), разметка из данных нигде не строится, `innerHTML` в коде нет. Проверка: создайте автомобиль с маркой `<img src=x onerror=alert(1)>`, она отобразится на странице обычным текстом, а `alert` не сработает.

**CORS.** Страницу отдаёт сам бэкенд, поэтому страница и API находятся на одном origin и CORS им не нужен. Для случая, когда страница открыта на другом порту (например, dev-сервер на `:5173`), на бэкенде настроен `CORSMiddleware`: разрешены только сайты из `CORS_ORIGINS` (не `*`), поддерживаются cookie (`allow_credentials`), заголовки `Authorization`, `Content-Type` и `X-CSRF-Token`, наружу отдаются `X-Total-Count`, `Retry-After` и `Location`. Origin — это сочетание схемы, хоста и порта: `http://localhost:8000` и `http://localhost:5173` разные origin.

**Заголовки.**

- Все ответы API содержат `X-Content-Type-Options: nosniff`.
- Страница `/` отдаётся с `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`. В `script-src` нет `'unsafe-inline'`: на странице нет встроенных скриптов, стилей и обработчиков `onclick`, всё подключается из файлов `/static/...`.
- Дополнительно `X-Frame-Options: DENY` и `Referrer-Policy: no-referrer`.

Проверка: `curl -i http://localhost:8000/` и `curl -i http://localhost:8000/api/cars`.

**Вход через cookie и CSRF.**

- `POST /auth/session` (логин и пароль в теле) кладёт токен в cookie `session` с флагами `HttpOnly` и `SameSite=Strict` (`Secure` включается переменной `COOKIE_SECURE`). JavaScript эту cookie не видит, в `localStorage` и `sessionStorage` на странице ничего не хранится.
- В ответе приходит `csrf_token`. Страница держит его только в памяти и отправляет в заголовке `X-CSRF-Token` при каждом `POST`, `PUT`, `PATCH`, `DELETE`. После перезагрузки страницы токен снова выдаёт `GET /auth/session`.
- Токен считается как HMAC от значения сессионной cookie, поэтому на сервере его хранить не нужно, а чужой сайт не может его ни прочитать, ни подобрать.
- Запрос, меняющий данные и пришедший с cookie без верного токена, получает **403**. Дополнительно проверяется заголовок `Origin`: запрос с чужого сайта отклоняется (403), даже если токен подставлен.
- `GET /auth/session` возвращает текущего пользователя и токен, `DELETE /auth/session` завершает сессию. Заголовки `Authorization: Basic` и `Bearer` по-прежнему работают без CSRF-токена: браузер сам их в запрос с чужого сайта не добавит.

## Пользователи и доступ

Читать данные (все `GET`) может кто угодно. Изменять (`POST`, `PUT`, `PATCH`, `DELETE`) может только вошедший пользователь и только свои записи.

- **Регистрация:** `POST /auth/register` с телом `{"username": "...", "password": "..."}`. Повтор логина (без учёта регистра) даёт 409. Роль из тела игнорируется: всегда создаётся `user`.
- **Basic Auth:** заголовок `Authorization: Basic base64(логин:пароль)` работает на любом защищённом эндпоинте.
- **JWT:** `POST /auth/login` возвращает `{"access_token": "...", "token_type": "bearer", "expires_in": 1800}`. Дальше заголовок `Authorization: Bearer <токен>`. Подделанный и просроченный токены дают 401.
- **Текущий пользователь:** `GET /auth/me` возвращает `id`, `username`, `role`, `created_at` без пароля и хэша.
- **Пароли** хранятся только хэшем argon2 (`argon2-cffi`). При неверном пароле и при несуществующем логине ответ одинаковый (401 «Неверный логин или пароль»), без подсказки.
- **Автор записи:** `cars.owner_id` ставит сервер из текущего пользователя, значение из тела запроса игнорируется. Автомобили, созданные до введения пользователей, не имеют автора, их может менять только админ.
- **Где проверяется доступ:** в одном модуле `auth.py`. Зависимость `require_user` определяет пользователя (Basic или Bearer), функция `ensure_can_modify` проверяет, что запись принадлежит ему (иначе 403) или что он админ. Ремонты добавляет и меняет владелец автомобиля или админ.
- **Роли:** `user` (меняет только свои записи) и `admin` (меняет и удаляет любые). Администратор создаётся из `ADMIN_USERNAME` и `ADMIN_PASSWORD` при старте сервиса и командой `python seed.py`, через регистрацию им стать нельзя.
- **Лимит попыток входа:** после 5 неудачных попыток входа с одним логином за минуту сервер отвечает 429 с заголовком `Retry-After`, даже если следующий пароль верный. Счётчик хранится в памяти процесса, успешный вход его обнуляет.

Коды ответов: 401 когда вход не выполнен или данные неверны, 403 когда пользователь известен, но прав на запись нет (или не пройдена проверка CSRF), 409 при повторной регистрации.

Аутентификация принимает три способа: `Authorization: Basic`, `Authorization: Bearer <JWT>` и cookie-сессию из `POST /auth/session`.

## Эндпоинты

| Метод  | Путь                                  | Доступ               | Что делает                                                           | Ответ                    |
| ------ | ------------------------------------- | -------------------- | -------------------------------------------------------------------- | ------------------------ |
| GET    | `/`                                   | все                  | Веб-страница (с заголовком CSP)                                      | 200                      |
| GET    | `/health`                             | все                  | Проверка, что сервис жив                                             | 200                      |
| POST   | `/auth/register`                      | все                  | Регистрация                                                          | 201; 400; 409            |
| POST   | `/auth/login`                         | все                  | Вход, выдача JWT                                                     | 200; 401; 429            |
| GET    | `/auth/me`                            | вошедший             | Текущий пользователь                                                 | 200; 401; 429            |
| POST   | `/auth/session`                       | все                  | Вход через cookie (HttpOnly, SameSite), возвращает `csrf_token`      | 200; 401; 429            |
| GET    | `/auth/session`                       | вошедший             | Текущая сессия и CSRF-токен                                          | 200; 401                 |
| DELETE | `/auth/session`                       | вошедший             | Выход, cookie удаляется                                              | 204; 401; 403            |
| POST   | `/api/cars`                           | вошедший             | Создать автомобиль (автор ставится сервером)                         | 201; 400; 401            |
| GET    | `/api/cars`                           | все                  | Список: `limit`, `offset`, фильтры `brand`, `plate`, `owner`, `year`, поиск `q` | 200; 400      |
| GET    | `/api/cars/{id}`                      | все                  | Получить автомобиль                                                  | 200; 404                 |
| PUT    | `/api/cars/{id}`                      | автор или админ      | Заменить автомобиль целиком                                          | 200; 400; 401; 403; 404  |
| PATCH  | `/api/cars/{id}`                      | автор или админ      | Изменить отдельные поля                                              | 200; 400; 401; 403; 404  |
| DELETE | `/api/cars/{id}`                      | автор или админ      | Удалить автомобиль и его ремонты                                     | 204; 401; 403; 404       |
| POST   | `/api/cars/{id}/repairs`              | автор авто или админ | Добавить ремонт автомобилю (обращается ко второму сервису)           | 201; 400; 401; 403; 404; 409; 503 |
| GET    | `/api/cars/{id}/repairs`              | все                  | Список ремонтов автомобиля (`limit`, `offset`, `status`)             | 200; 404                 |
| GET    | `/api/cars/{id}/repairs/{rid}`        | все                  | Получить один ремонт                                                 | 200; 404                 |
| PATCH  | `/api/cars/{id}/repairs/{rid}/status` | автор авто или админ | Сменить статус ремонта по порядку                                    | 200; 400; 401; 403; 404; 409 |
| GET    | `/api/cars/stats`                     | все                  | Выручка по месяцам (`?year=2026`), кэш в Redis, заголовок `X-Cache`  | 200                      |

Ошибки валидации приходят в формате `{"error": "текст", "field": "имя поля"}` с кодом 400. Остальные ошибки приходят как `{"error": "текст"}`.

## ER-диаграмма

```mermaid
erDiagram
    users ||--o{ cars : "создаёт"
    cars ||--o{ repairs : "ремонтируется"
    users {
        integer id PK
        varchar username "уникальный, без учёта регистра"
        varchar password_hash
        varchar role "user или admin"
        datetime created_at
    }
    cars {
        integer id PK
        varchar brand
        varchar plate
        varchar owner
        integer year
        integer owner_id FK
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

Один пользователь создаёт много автомобилей (`cars.owner_id` ссылается на `users.id`), один автомобиль имеет много ремонтов (`repairs.car_id` ссылается на `cars.id`, при удалении автомобиля ремонты удаляются каскадом).

## Защита от SQL-инъекций

Все значения передаются в SQL параметрами (`?`), а не склеиваются со строкой запроса. Строка `'); DROP TABLE cars;--` сохраняется как обычный текст. Имена колонок в динамических `UPDATE` берутся из белого списка в `repository.py`.

## Правило темы (409)

Статус ремонта меняется только по порядку: `accepted` → `in_progress` → `done`.

- `PATCH /api/cars/{id}/repairs/{rid}/status` допускает только следующий по порядку статус. Пропуск шага, откат, повтор и любой переход после `done` дают 409 с объяснением причины.
- Новый ремонт всегда создаётся в статусе `accepted`. Попытка создать сразу `in_progress` или `done` даёт 409.
- Проверка и запись выполняются в одной транзакции. Сам `UPDATE` содержит условие `AND status = <текущий>`, поэтому при гонке двух запросов второй получит 409.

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

## Поиск

`GET /api/cars?q=toyo` ищет подстроку в марке автомобиля без учёта регистра (в том числе для кириллицы). Поиск выполняет база: `py_lower(brand) LIKE ? ESCAPE '\'`, символы `%` и `_` в запросе экранируются.

## Индекс и EXPLAIN

Самый частый запрос: список ремонтов одного автомобиля (`GET /api/cars/{id}/repairs`). Индекс `ix_repairs_car_id` на `repairs(car_id)` создаётся миграцией `0002`.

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
