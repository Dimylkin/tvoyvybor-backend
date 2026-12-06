# ТвойВыбор.exe — Backend

Backend профориентационной игры «ТвойВыбор.exe» предоставляет API для игрового кампуса, профессиональных проб и карьерного профиля. Сервис хранит пользователей, контент, прогресс и впечатления от заданий; рекомендации формируются на основе практики и ответов опроса.

## Технологии и структура

Python 3.12+, FastAPI, Pydantic, SQLAlchemy, PostgreSQL и Alembic. Зависимости зафиксированы в `uv.lock`.

- `src/app/` — приложение FastAPI и подключение маршрутов.
- `src/interfaces/` — HTTP-интерфейсы и схемы.
- `src/logic/` — бизнес-логика игры, опроса и профиля.
- `src/entities/` — модели предметной области и игровые каталоги.
- `src/database/postgres/` — модели, доступ к данным и миграции.
- `scripts/` — наполнение базы и служебные проверки.
- `tests/` — модульные и интеграционные тесты.

## Запуск через Docker Compose

Понадобятся Docker с Compose и соседние каталоги `tvoyvybor-backend` и `tvoyvybor-frontend`. Команды выполняются из корня Backend:

```sh
cp -n .env.compose.example .env.compose
# Задайте собственные POSTGRES_PASSWORD и JWT_SECRET в .env.compose.
docker compose --env-file .env.compose up -d --build --wait
docker compose --env-file .env.compose run --rm backend python -m scripts.seed_stage6
docker compose --env-file .env.compose run --rm backend python -m scripts.seed_minigames
```

Compose поднимает PostgreSQL, API и собранный Frontend. При запуске API миграции применяются автоматически; команды наполнения нужны для новой демонстрационной базы. Скрипты работают с данными выбранной базы — используйте их для локального стенда.

- Приложение: <http://127.0.0.1:5173>
- Swagger UI: <http://127.0.0.1:8000/docs>
- Проверка API и базы: <http://127.0.0.1:8000/health>
- PostgreSQL: `127.0.0.1:5433`

Порты доступны только на локальном интерфейсе и меняются через `FRONTEND_PORT`, `BACKEND_PORT` и `POSTGRES_PORT`. Остановка с сохранением данных:

```sh
docker compose --env-file .env.compose stop
```

Compose по умолчанию использует имя проекта `tvoyvybor-frontend` и постоянный том PostgreSQL. При использовании `-p` указывайте одно и то же имя проекта во всех командах. Изменение `POSTGRES_*` не меняет учётные данные уже созданной базы.

## Локальная разработка API

Установите Python 3.12+ и [uv](https://docs.astral.sh/uv/). Можно использовать существующий PostgreSQL либо запустить только сервис базы из подготовленного `.env.compose`:

```sh
docker compose --env-file .env.compose up -d --wait db
make install
cp -n .env.example .env
```

Настройте `.env`: укажите доступную базу в `DATABASE_URL` и задайте `JWT_SECRET`. Учётные данные должны соответствовать базе; специальные символы пароля в URL необходимо кодировать. Если используется база Compose, её порт по умолчанию — 5433. Затем примените миграции, заполните новую демонстрационную базу и запустите API:

```sh
make dev-migrate
make seed-stage6
make seed-minigames
make dev-start
```

API доступен на <http://127.0.0.1:8000>, документация OpenAPI — на `/docs`. Локальный запуск API сам не применяет миграции. Остановить сервер можно через Ctrl+C. Запуск клиента описан в [репозитории Frontend](https://github.com/Dimylkin/tvoyvybor-frontend#быстрый-запуск).

## Конфигурация

Локальные переменные задаются в `.env` (используется как shell-файл); образец — `.env.example`.

| Переменная | Назначение |
| --- | --- |
| `DATABASE_URL` | URL подключения SQLAlchemy к PostgreSQL. |
| `JWT_SECRET` | Секрет подписи токенов; задайте случайное значение. |
| `CORS_ORIGINS` | Разрешённые источники через запятую. |
| `APP_ENV` | Имя окружения. |

Для Compose используется `.env.compose.example`: вместо `DATABASE_URL` задаются `POSTGRES_DB`, `POSTGRES_USER` и `POSTGRES_PASSWORD`, из которых контейнер формирует URL. `VITE_API_BASE_URL` передаётся при сборке Frontend и по умолчанию равен `/api`. Не публикуйте файлы с секретами.

Миграции находятся в `src/database/postgres/migration/versions/`, конфигурация — в `alembic.ini`. Перед применением убедитесь, что выбрана нужная база. Профиль API доступен по Swagger UI; он включает регистрацию и вход, игровой прогресс, профессиональные пробы, опрос, карьерный профиль и рекомендации, а также административное управление контентом.

## Проверки

После `make install` доступны:

```sh
make lint
make format-check
make unit
make integration
make migration-check
```

`make test` запускает весь набор. PostgreSQL-тесты пропускаются без `TEST_POSTGRES_URL`; для отдельного запуска укажите URL **выделенной тестовой базы** и выполните `make integration-postgres`. Тесты изменяют данные в этой базе.
