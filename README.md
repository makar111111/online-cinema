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

## Регистрация и активация

- `POST /api/v1/accounts/register` принимает JSON с `email` и `password`. При успехе возвращает `201` и профиль неактивного пользователя. Пароль должен содержать от 8 до 128 символов, включая строчную и заглавную буквы и цифру.
- Собранный в Docker API доставляет письмо в [тестовый почтовый ящик](http://127.0.0.1:8025). Перейди по ссылке в письме и подтверди активацию. Ссылка действует 24 часа.
- `POST /api/v1/accounts/activate` принимает JSON с полем `token`. При успехе возвращает `204`. Просроченный или уже использованный токен возвращает `400`.
- `POST /api/v1/accounts/activation/resend` принимает JSON с `email` и возвращает `202`. Новое письмо отправляется, если у неактивного аккаунта нет действующего токена.

Параметры запросов видны в [Swagger](http://127.0.0.1:8000/docs).

## FastAPI в Python, PostgreSQL в Docker

```powershell
docker compose up -d --wait db mail
uvx --python 3.10 poetry install
uvx --python 3.10 poetry run alembic upgrade head
uvx --python 3.10 poetry run uvicorn app.main:app --reload
```

Если Poetry установлен как отдельная команда, используй `poetry` вместо
`uvx --python 3.10 poetry`. Для локального запуска используй настройки
PostgreSQL по умолчанию из Compose.

## Тесты

```powershell
uvx --python 3.10 poetry run python -m pytest --cov --cov-report=term-missing
```
