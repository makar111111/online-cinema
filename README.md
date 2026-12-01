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

## Вход и сессии

- `POST /api/v1/accounts/login` принимает `email` и `password` и возвращает два JWT для активного аккаунта. Токен доступа действует 15 минут, токен обновления — 7 дней.
- `GET /api/v1/accounts/me` возвращает аккаунт и роль. Передай токен доступа как `Authorization: Bearer <access_token>`. В Swagger его можно ввести через **Authorize**.
- `POST /api/v1/accounts/refresh` принимает `refresh_token` и выдаёт новую пару JWT. Предыдущий токен обновления после этого недействителен.
- `POST /api/v1/accounts/logout` принимает текущий `refresh_token` и завершает сессию. Токены этой сессии перестают работать.

Для сохранения сессий после перезапуска задай собственный `JWT_SECRET` длиной
от 32 байт через переменные окружения или локальный `.env` для Docker Compose.
Без него локальный процесс создаёт временный ключ при каждом запуске.

## Восстановление пароля

- `POST /api/v1/accounts/password/reset/request` принимает `email` и возвращает `202`. Если аккаунт активен, ссылка на восстановление приходит в тестовый почтовый ящик и действует один час.
- Перейди по ссылке и введи новый пароль. Через API отправь `token` и `new_password` в `POST /api/v1/accounts/password/reset`. При успехе ответ — `204`. Ошибка `400` означает недействительный, просроченный или использованный токен.
- После смены пароля все прежние сессии аккаунта завершаются. В следующий раз войди с новым паролем.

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
