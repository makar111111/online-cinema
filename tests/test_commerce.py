import asyncio
import hashlib
import hmac
import json
import os
import time
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
import stripe
from fastapi import Depends
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.accounts.models import Role, User, UserGroup
from app.accounts.sessions import current_user
from app.commerce.models import Order, Payment, PurchasedMovie
from app.database import Base, get_session
from app.main import app
from app.movies.models import Certification, Genre, Movie


def stripe_event_headers(payload: str) -> dict[str, str]:
    timestamp = int(time.time())
    digest = hmac.new(b"whsec_local", f"{timestamp}.{payload}".encode(), hashlib.sha256).hexdigest()
    return {"stripe-signature": f"t={timestamp},v1={digest}", "content-type": "application/json"}


@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
def test_cart_order_checkout_and_webhook_are_private_and_idempotent(monkeypatch, backend: str) -> None:
    postgres_url = os.getenv("TEST_POSTGRES_URL") if backend == "postgres" else None
    if backend == "postgres" and postgres_url is None:
        pytest.skip("Set TEST_POSTGRES_URL for PostgreSQL integration")

    async def scenario() -> None:
        schema = f"test_commerce_{uuid4().hex}"
        admin_engine = create_async_engine(postgres_url) if postgres_url else None
        engine = (
            create_async_engine(postgres_url, connect_args={"server_settings": {"search_path": schema}})
            if postgres_url else create_async_engine("sqlite+aiosqlite:///:memory:")
        )
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        current_id = 1

        async def test_session():
            async with sessions() as session:
                yield session

        async def test_user(session: AsyncSession = Depends(get_session)):
            return await session.get(User, current_id)

        monkeypatch.setitem(app.dependency_overrides, get_session, test_session)
        monkeypatch.setitem(app.dependency_overrides, current_user, test_user)
        monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_local")
        monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_local")

        class CheckoutSession:
            id = "cs_test_order"
            url = "https://checkout.stripe.test/session"

        def create_checkout(**kwargs):
            assert kwargs["mode"] == "payment"
            assert kwargs["payment_method_types"] == ["card"]
            assert kwargs["line_items"][0]["price_data"]["currency"] == "usd"
            assert kwargs["line_items"][0]["price_data"]["unit_amount"] == 450
            return CheckoutSession()

        monkeypatch.setattr(stripe.checkout.Session, "create", create_checkout)
        try:
            if admin_engine is not None:
                async with admin_engine.begin() as connection:
                    await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with sessions.begin() as session:
                user_group = UserGroup(name=Role.USER.value)
                admin_group = UserGroup(name=Role.ADMIN.value)
                session.add_all([user_group, admin_group, Certification(id=1, name="Unspecified")])
                await session.flush()
                drama = Genre(name="Drama")
                movie = Movie(
                    name="Film", year=2020, time=100, description="A film",
                    price=Decimal("4.50"), imdb=7.5, votes=20, genres=[drama],
                )
                session.add_all([
                    User(email="one@example.com", hashed_password="hash", is_active=True, group_id=user_group.id),
                    User(email="two@example.com", hashed_password="hash", is_active=True, group_id=user_group.id),
                    User(email="admin@example.com", hashed_password="hash", is_active=True, group_id=admin_group.id),
                    movie,
                ])

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                added = await client.post("/api/v1/cart/1")
                assert added.status_code == 201, added.text
                assert added.json()["movie"] == {
                    "id": 1, "name": "Film", "price": "4.50", "year": 2020,
                    "genres": [{"id": 1, "name": "Drama"}],
                }
                assert (await client.post("/api/v1/cart/1")).status_code == 409
                current_id = 2
                assert (await client.get("/api/v1/cart")).json() == []
                current_id = 1

                if postgres_url:
                    orders = await asyncio.gather(client.post("/api/v1/orders"), client.post("/api/v1/orders"))
                    assert sorted(response.status_code for response in orders) == [201, 409]
                    order_response = next(response for response in orders if response.status_code == 201)
                else:
                    order_response = await client.post("/api/v1/orders")
                assert order_response.status_code == 201, order_response.text
                order = order_response.json()
                assert order["status"] == "pending"
                assert order["total"] == "4.50"
                assert order["items"][0]["price"] == "4.50"
                assert (await client.post("/api/v1/orders")).status_code == 409

                current_id = 2
                assert (await client.get(f"/api/v1/orders/{order['id']}")).status_code == 404
                current_id = 1
                checkout = await client.post(f"/api/v1/payments/checkout/{order['id']}")
                assert checkout.status_code == 201, checkout.text
                assert checkout.json()["checkout_url"].startswith("https://checkout.stripe.test/")

                payload = json.dumps({
                    "id": "evt_test_paid",
                    "type": "checkout.session.completed",
                    "data": {"object": {
                        "id": "cs_test_order", "payment_status": "paid",
                        "amount_total": 450, "currency": "usd",
                        "metadata": {"order_id": str(order["id"]), "user_id": "1"},
                    }},
                }, separators=(",", ":"))
                invalid_signature = await client.post(
                    "/api/v1/payments/webhook", content=payload, headers={"stripe-signature": "invalid"}
                )
                assert invalid_signature.status_code == 400

                async def deliver_webhook():
                    return await client.post(
                        "/api/v1/payments/webhook", content=payload,
                        headers=stripe_event_headers(payload),
                    )

                deliveries = (
                    await asyncio.gather(deliver_webhook(), deliver_webhook())
                    if postgres_url else [await deliver_webhook(), await deliver_webhook()]
                )
                assert all(response.status_code == 200 for response in deliveries), [r.text for r in deliveries]
                assert sorted(response.json()["duplicate"] for response in deliveries) == [False, True]

                assert (await client.post("/api/v1/cart/1")).status_code == 409
                assert (await client.get(f"/api/v1/orders/{order['id']}")).json()["status"] == "paid"
                history = await client.get("/api/v1/payments")
                assert len(history.json()) == 1
                purchased = await client.get("/api/v1/orders/purchased")
                assert purchased.status_code == 200, purchased.text
                assert [movie["id"] for movie in purchased.json()] == [1]
                current_id = 2
                assert (await client.get("/api/v1/orders/purchased")).json() == []

                current_id = 3
                blocked = await client.delete("/api/v1/movies/1")
                assert blocked.status_code == 409
                assert "purchased" in blocked.json()["detail"].lower()
                carts = await client.get("/api/v1/admin/carts")
                assert carts.status_code == 200

            async with sessions() as session:
                assert await session.scalar(select(PurchasedMovie)) is not None
                assert len(list(await session.scalars(select(Payment)))) == 1
                assert (await session.scalar(select(Order))).status.value == "paid"
        finally:
            app.dependency_overrides.clear()
            await engine.dispose()
            if admin_engine is not None:
                async with admin_engine.begin() as connection:
                    await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
                await admin_engine.dispose()

    asyncio.run(scenario())


def test_cancel_unpaid_order_and_missing_stripe_config(monkeypatch) -> None:
    async def scenario() -> None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def test_session():
            async with sessions() as session:
                yield session

        current_id = 1

        async def test_user(session: AsyncSession = Depends(get_session)):
            return await session.get(User, current_id)

        monkeypatch.setitem(app.dependency_overrides, get_session, test_session)
        monkeypatch.setitem(app.dependency_overrides, current_user, test_user)
        monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with sessions.begin() as session:
                group = UserGroup(name=Role.USER.value)
                admin_group = UserGroup(name=Role.ADMIN.value)
                session.add_all([group, admin_group])
                await session.flush()
                session.add_all([
                    User(email="one@example.com", hashed_password="hash", is_active=True, group_id=group.id),
                    User(email="admin@example.com", hashed_password="hash", is_active=True, group_id=admin_group.id),
                    Movie(name="Film", year=2020, time=100, description="A film",
                          price=Decimal("4.50"), imdb=7.5, votes=20),
                ])
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                await client.post("/api/v1/cart/1")
                current_id = 2
                warning = await client.delete("/api/v1/movies/1")
                assert warning.status_code == 409
                assert "cart" in warning.json()["detail"].lower()
                current_id = 1
                order = (await client.post("/api/v1/orders")).json()
                assert (await client.post(f"/api/v1/payments/checkout/{order['id']}")).status_code == 503
                canceled = await client.post(f"/api/v1/orders/{order['id']}/cancel")
                assert canceled.status_code == 200
                assert canceled.json()["status"] == "canceled"
                assert (await client.post(f"/api/v1/orders/{order['id']}/cancel")).status_code == 409
                retry = (await client.post("/api/v1/orders")).json()
                monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_local")
                monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_local")

                class CheckoutSession:
                    id = "cs_test_expired"
                    url = "https://checkout.stripe.test/expired"

                monkeypatch.setattr(stripe.checkout.Session, "create", lambda **kwargs: CheckoutSession())
                checkout = await client.post(f"/api/v1/payments/checkout/{retry['id']}")
                assert checkout.status_code == 201, checkout.text
                expired = json.dumps({
                    "id": "evt_expired",
                    "type": "checkout.session.expired",
                    "data": {"object": {"id": "cs_test_expired", "metadata": {
                        "order_id": str(retry["id"]), "user_id": "1",
                    }}},
                })
                delivery = await client.post(
                    "/api/v1/payments/webhook", content=expired, headers=stripe_event_headers(expired)
                )
                assert delivery.status_code == 200, delivery.text
                assert (await client.get(f"/api/v1/orders/{retry['id']}")).json()["status"] == "canceled"
                assert (await client.delete("/api/v1/cart")).status_code == 204
                current_id = 2
                assert (await client.delete("/api/v1/movies/1")).status_code == 204
                current_id = 1
                history = (await client.get(f"/api/v1/orders/{order['id']}")).json()
                assert history["items"][0]["movie_id"] is None
                assert history["items"][0]["movie_title"] == "Film"
        finally:
            app.dependency_overrides.clear()
            await engine.dispose()

    asyncio.run(scenario())
