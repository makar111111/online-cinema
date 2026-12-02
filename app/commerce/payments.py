import asyncio
import os
from datetime import datetime
from typing import Annotated, Any

import stripe
from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Query, Request, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.accounts.admin import Administrator
from app.accounts.email import send_payment_success_email
from app.accounts.models import User
from app.accounts.sessions import AuthenticatedUser
from app.commerce.models import (
    CartItem, Order, OrderStatus, Payment, PaymentStatus, ProcessedStripeEvent, PurchasedMovie,
)
from app.commerce.schemas import CheckoutResponse, PaymentResponse
from app.movies.routes import Session

router = APIRouter(prefix="/api/v1/payments", tags=["payments"])
admin_router = APIRouter(prefix="/api/v1/admin/payments", tags=["commerce administration"])


def stripe_secret(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise HTTPException(status_code=503, detail=f"{name} is not configured")
    return value


@router.post("/checkout/{order_id}", response_model=CheckoutResponse, status_code=status.HTTP_201_CREATED)
async def create_checkout(order_id: int, user: AuthenticatedUser, session: Session) -> CheckoutResponse:
    secret = stripe_secret("STRIPE_SECRET_KEY")
    order = await session.scalar(
        select(Order).where(Order.id == order_id, Order.user_id == user.id).with_for_update()
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status != OrderStatus.PENDING:
        raise HTTPException(status_code=409, detail="Only a pending order can be paid")
    if not order.items:
        raise HTTPException(status_code=409, detail="Order has no items")
    if any(item.movie is None for item in order.items):
        raise HTTPException(status_code=409, detail="An ordered film is unavailable")
    current_total = sum((item.movie.price for item in order.items), start=0)
    if current_total != order.total or any(item.movie.price != item.price for item in order.items):
        raise HTTPException(status_code=409, detail="A film price changed; recreate the order")

    stripe.api_key = secret
    public_url = os.getenv("PUBLIC_API_URL", "http://127.0.0.1:8000").rstrip("/")
    checkout = await asyncio.to_thread(
        stripe.checkout.Session.create,
        mode="payment",
        payment_method_types=["card"],
        line_items=[{
            "price_data": {
                "currency": "usd",
                "unit_amount": int(item.price * 100),
                "product_data": {"name": item.movie.name},
            },
            "quantity": 1,
        } for item in order.items],
        metadata={"order_id": str(order.id), "user_id": str(user.id)},
        success_url=f"{public_url}/api/v1/payments/checkout/success?session_id={{CHECKOUT_SESSION_ID}}",
        cancel_url=f"{public_url}/api/v1/payments/checkout/cancel",
        idempotency_key=f"online-cinema-order-{order.id}",
    )
    if checkout.url is None:
        raise HTTPException(status_code=502, detail="Stripe did not return a Checkout URL")
    payment = await session.scalar(select(Payment).where(Payment.order_id == order.id))
    if payment is None:
        payment = Payment(
            order_id=order.id, user_id=user.id, amount=order.total, currency="usd",
            stripe_session_id=checkout.id,
        )
        session.add(payment)
    else:
        payment.amount = order.total
        payment.currency = "usd"
        payment.stripe_session_id = checkout.id
    await session.commit()
    return CheckoutResponse(checkout_url=checkout.url, session_id=checkout.id)


@router.get("/checkout/success")
async def checkout_return(session_id: Annotated[str, Query(min_length=1, max_length=255)]) -> dict[str, str]:
    """Browser return page; the signed webhook, not this route, grants access."""
    return {
        "status": "processing",
        "session_id": session_id,
        "detail": "Payment is confirmed asynchronously by Stripe webhook.",
    }


@router.get("/checkout/cancel")
async def checkout_cancel_return() -> dict[str, str]:
    """Browser return page after the customer leaves Checkout without paying."""
    return {"status": "canceled", "detail": "Checkout was canceled; the order remains pending."}


@router.post("/webhook")
async def stripe_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    session: Session,
    stripe_signature: Annotated[str | None, Header(alias="Stripe-Signature")] = None,
) -> dict[str, bool]:
    if stripe_signature is None:
        raise HTTPException(status_code=400, detail="Missing Stripe-Signature header")
    payload = await request.body()
    try:
        event = stripe.Webhook.construct_event(
            payload, stripe_signature, stripe_secret("STRIPE_WEBHOOK_SECRET")
        )
    except (ValueError, stripe.SignatureVerificationError) as exc:
        raise HTTPException(status_code=400, detail="Invalid Stripe webhook signature") from exc

    marker = ProcessedStripeEvent(event_id=event["id"])
    session.add(marker)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        return {"received": True, "duplicate": True}

    event_type = event["type"]
    if event_type not in ("checkout.session.completed", "checkout.session.expired"):
        await session.commit()
        return {"received": True, "duplicate": False}
    checkout: Any = event["data"]["object"]
    metadata = checkout.get("metadata", {})
    try:
        metadata_order_id = int(metadata.get("order_id", ""))
        metadata_user_id = int(metadata.get("user_id", ""))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Stripe metadata is invalid") from exc
    # Every writer locks Order before Payment to avoid a PostgreSQL deadlock.
    order = await session.scalar(select(Order).where(Order.id == metadata_order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=400, detail="Payment order is missing")
    payment = await session.scalar(
        select(Payment).where(Payment.stripe_session_id == checkout["id"]).with_for_update()
    )
    if payment is None or payment.order_id != order.id or metadata_user_id != order.user_id:
        raise HTTPException(status_code=400, detail="Unknown Stripe Checkout Session")
    if event_type == "checkout.session.expired":
        if order.status == OrderStatus.PENDING and payment.status == PaymentStatus.PENDING:
            order.status = OrderStatus.CANCELED
            payment.status = PaymentStatus.FAILED
        await session.commit()
        return {"received": True, "duplicate": False}
    expected_cents = int(payment.amount * 100)
    valid = (
        checkout.get("payment_status") == "paid"
        and checkout.get("amount_total") == expected_cents
        and checkout.get("currency") == payment.currency
        and metadata_order_id == order.id
        and metadata_user_id == order.user_id
    )
    if not valid:
        raise HTTPException(status_code=400, detail="Stripe payment details do not match the order")
    if order.status == OrderStatus.CANCELED:
        raise HTTPException(status_code=409, detail="Canceled orders cannot be marked paid")
    transitioned = order.status == OrderStatus.PENDING and payment.status == PaymentStatus.PENDING
    if transitioned:
        payment.status = PaymentStatus.PAID
        order.status = OrderStatus.PAID
        for item in order.items:
            if item.movie_id is None:
                raise HTTPException(status_code=409, detail="An ordered film is unavailable")
            session.add(PurchasedMovie(user_id=order.user_id, movie_id=item.movie_id, order_id=order.id))
        await session.execute(delete(CartItem).where(
            CartItem.user_id == order.user_id,
            CartItem.movie_id.in_([item.movie_id for item in order.items if item.movie_id is not None]),
        ))
    await session.commit()
    user = await session.get(User, order.user_id)
    if transitioned and user is not None:
        background_tasks.add_task(send_payment_success_email, user.email, order.id, order.total)
    return {"received": True, "duplicate": False}


@router.get("", response_model=list[PaymentResponse])
async def payment_history(user: AuthenticatedUser, session: Session) -> list[Payment]:
    return list(await session.scalars(
        select(Payment).where(Payment.user_id == user.id).order_by(Payment.created_at.desc(), Payment.id.desc())
    ))


@router.post("/{payment_id}/refund-request", response_model=PaymentResponse)
async def request_refund(payment_id: int, user: AuthenticatedUser, session: Session) -> Payment:
    payment = await session.scalar(
        select(Payment).where(Payment.id == payment_id, Payment.user_id == user.id).with_for_update()
    )
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    if payment.status != PaymentStatus.PAID:
        raise HTTPException(status_code=409, detail="Only a paid payment can have a refund requested")
    payment.status = PaymentStatus.REFUND_REQUESTED
    await session.commit()
    return payment


@admin_router.get("", response_model=list[PaymentResponse])
async def inspect_payments(
    _admin: Administrator,
    session: Session,
    user_id: Annotated[int | None, Query(gt=0)] = None,
    payment_status: Annotated[PaymentStatus | None, Query(alias="status")] = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
) -> list[Payment]:
    query = select(Payment).order_by(Payment.created_at.desc(), Payment.id.desc())
    if user_id is not None:
        query = query.where(Payment.user_id == user_id)
    if payment_status is not None:
        query = query.where(Payment.status == payment_status)
    if created_from is not None:
        query = query.where(Payment.created_at >= created_from)
    if created_to is not None:
        query = query.where(Payment.created_at <= created_to)
    return list(await session.scalars(query))
