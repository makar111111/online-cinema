FROM python:3.10-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

FROM base AS dependencies

ENV POETRY_VIRTUALENVS_IN_PROJECT=true
RUN python -m pip install --no-cache-dir poetry==2.5.2
COPY pyproject.toml poetry.lock ./
RUN poetry install --only main --no-root --no-interaction

FROM base AS runtime

ENV PATH="/app/.venv/bin:$PATH"
RUN useradd --system --user-group cinema
COPY --from=dependencies /app/.venv ./.venv
COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations

USER cinema
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
