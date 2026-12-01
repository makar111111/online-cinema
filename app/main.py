from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, status

from app.database import database_is_ready, engine


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        yield
    finally:
        await engine.dispose()


app = FastAPI(title="Online Cinema", version="0.1.0", lifespan=lifespan)


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get(
    "/ready",
    tags=["health"],
    responses={503: {"description": "PostgreSQL is unavailable"}},
)
async def readiness() -> dict[str, str]:
    if not await database_is_ready():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PostgreSQL is unavailable",
        )
    return {"status": "ready"}
