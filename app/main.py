from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.accounts.admin import router as admin_router
from app.accounts.password_reset import router as password_reset_router
from app.accounts.profiles import router as profiles_router
from app.accounts.routes import router as accounts_router
from app.accounts.sessions import router as sessions_router
from app.database import database_is_ready, engine
from app.docs import router as docs_router
from app.commerce.payments import admin_router as admin_payments_router
from app.commerce.payments import router as payments_router
from app.commerce.routes import admin_router as commerce_admin_router
from app.commerce.routes import cart_router, order_router
from app.movies.routes import router as movies_router
from app.movies.favorites import router as favorites_router
from app.movies.ratings import router as ratings_router
from app.movies.management import router as management_router
from app.movies.catalog import router as catalog_router
from app.movies.social import router as social_router


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        yield
    finally:
        await engine.dispose()


app = FastAPI(title="Online Cinema", version="0.1.0", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(docs_router)
app.include_router(accounts_router)
app.include_router(sessions_router)
app.include_router(password_reset_router)
app.include_router(profiles_router)
app.include_router(admin_router)
app.include_router(movies_router)
app.include_router(favorites_router)
app.include_router(ratings_router)
app.include_router(management_router)
app.include_router(catalog_router)
app.include_router(social_router)
app.include_router(cart_router)
app.include_router(order_router)
app.include_router(payments_router)
app.include_router(commerce_admin_router)
app.include_router(admin_payments_router)


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, error: RequestValidationError) -> JSONResponse:
    details = [{key: item[key] for key in ("loc", "msg", "type")} for item in error.errors()]
    return JSONResponse(status_code=422, content={"detail": details})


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
