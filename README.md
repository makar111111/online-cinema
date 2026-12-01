# Online Cinema

Учебный API онлайн-кинотеатра на FastAPI и PostgreSQL.

## Запуск через Docker Compose

```powershell
docker compose up --build --wait
```

API доступен на порту 8000, PostgreSQL — на порту 15432. Оба порта
опубликованы на локальном интерфейсе. При запуске API применяет миграции Alembic.

- `GET /health` проверяет, отвечает ли FastAPI.
- `GET /ready` выполняет пробный запрос к PostgreSQL и возвращает 503, если база недоступна.

## FastAPI в Python, PostgreSQL в Docker

```powershell
docker compose up -d --wait db
uvx --python 3.10 poetry install
uvx --python 3.10 poetry run alembic upgrade head
uvx --python 3.10 poetry run uvicorn app.main:app --reload
```

Если Poetry установлен как отдельная команда, используй `poetry` вместо
`uvx --python 3.10 poetry`. Для локального запуска используй настройки
PostgreSQL по умолчанию из Compose.

## Тесты

```powershell
uvx --python 3.10 poetry run python -m pytest
```
