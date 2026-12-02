import asyncio
import os
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
import stripe
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.accounts.admin import Administrator
from app.accounts.models import User
from app.accounts.sessions import AuthenticatedUser
from app.commerce.models import CartItem, Order, OrderItem, OrderStatus, Payment, PaymentStatus, PurchasedMovie
from app.commerce.schemas import AdminCartItem, CartItemResponse, CartMovie, OrderResponse
from app.movies.models import Movie
from app.movies.routes import Session

cart_router = APIRouter(prefix="/api/v1/cart", tags=["cart"])
order_router = APIRouter(prefix="/api/v1/orders", tags=["orders"])
admin_router = APIRouter(prefix="/api/v1/admin", tags=["commerce administration"])


@cart_router.post("/{movie_id}", response_model=CartItemResponse, status_code=status.HTTP_201_CREATED)
async def add_to_cart(movie_id: int, user: AuthenticatedUser, session: Session) -> CartItem:
    movie = await session.get(Movie, movie_id)
    if movie is None:
        raise HTTPException(status_code=404, detail="Film not found or unavailable")
    if await session.get(PurchasedMovie, (user.id, movie_id)) is not None:
        raise HTTPException(status_code=409, detail="Film has already been purchased")
    item = CartItem(user_id=user.id, movie_id=movie_id, movie=movie)
    session.add(item)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Film is already in the cart") from exc
    await session.refresh(item)
    return item


@cart_router.get("", response_model=list[CartItemResponse])
async def list_cart(user: AuthenticatedUser, session: Session) -> list[CartItem]:
    return list(await session.scalars(
        select(CartItem).where(CartItem.user_id == user.id).order_by(CartItem.created_at, CartItem.movie_id)
    ))


@cart_router.delete("/{movie_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_from_cart(movie_id: int, user: AuthenticatedUser, session: Session) -> Response:
    result = await session.execute(
        delete(CartItem).where(CartItem.user_id == user.id, CartItem.movie_id == movie_id)
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        raise HTTPException(status_code=404, detail="Film is not in the cart")
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@cart_router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def clear_cart(user: AuthenticatedUser, session: Session) -> Response:
    await session.execute(delete(CartItem).where(CartItem.user_id == user.id))
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@order_router.post("", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
async def create_order(user: AuthenticatedUser, session: Session) -> Order:
    # Serializes order creation per account on PostgreSQL. Without this lock two
    # requests could both observe "no pending order" and create duplicates.
    await session.scalar(select(User).where(User.id == user.id).with_for_update())
    pending = await session.scalar(
        select(Order.id).where(Order.user_id == user.id, Order.status == OrderStatus.PENDING)
    )
    if pending is not None:
        raise HTTPException(status_code=409, detail="Finish or cancel the pending order first")
    cart = list(await session.scalars(
        select(CartItem).where(CartItem.user_id == user.id).with_for_update()
    ))
    if not cart:
        raise HTTPException(status_code=409, detail="The cart is empty")
    purchased_ids = set(await session.scalars(
        select(PurchasedMovie.movie_id).where(
            PurchasedMovie.user_id == user.id,
            PurchasedMovie.movie_id.in_([item.movie_id for item in cart]),
        )
    ))
    available = [item for item in cart if item.movie_id not in purchased_ids and item.movie is not None]
    if len(available) != len(cart):
        raise HTTPException(
            status_code=409,
            detail="Cart contains purchased or unavailable films; remove them before ordering",
        )
    order = Order(
        user_id=user.id,
        total=sum((item.movie.price for item in available), start=0),
        items=[OrderItem(
            movie_id=item.movie_id,
            price=item.movie.price,
            movie_title=item.movie.name,
            movie_year=item.movie.year,
            genre_names=[genre.name for genre in item.movie.genres],
        ) for item in available],
    )
    session.add(order)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="A conflicting order was created concurrently") from exc
    await session.refresh(order)
    return order


@order_router.get("", response_model=list[OrderResponse])
async def list_orders(user: AuthenticatedUser, session: Session) -> list[Order]:
    return list(await session.scalars(
        select(Order).where(Order.user_id == user.id).order_by(Order.created_at.desc(), Order.id.desc())
    ))


@order_router.get("/purchased", response_model=list[CartMovie])
async def list_purchased_movies(user: AuthenticatedUser, session: Session) -> list[Movie]:
    """List films bought by the authenticated user."""
    return list(await session.scalars(
        select(Movie).join(PurchasedMovie, PurchasedMovie.movie_id == Movie.id)
        .where(PurchasedMovie.user_id == user.id)
        .order_by(PurchasedMovie.purchased_at.desc(), Movie.id)
    ))


@order_router.get("/{order_id}", response_model=OrderResponse)
async def get_order(order_id: int, user: AuthenticatedUser, session: Session) -> Order:
    order = await session.scalar(select(Order).where(Order.id == order_id, Order.user_id == user.id))
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


@order_router.post("/{order_id}/cancel", response_model=OrderResponse)
async def cancel_order(order_id: int, user: AuthenticatedUser, session: Session) -> Order:
    order = await session.scalar(
        select(Order).where(Order.id == order_id, Order.user_id == user.id).with_for_update()
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status != OrderStatus.PENDING:
        raise HTTPException(status_code=409, detail="Only an unpaid order can be canceled")
    payment = await session.scalar(
        select(Payment).where(Payment.order_id == order.id).with_for_update()
    )
    if payment is not None and payment.status == PaymentStatus.PENDING and payment.stripe_session_id:
        secret = os.getenv("STRIPE_SECRET_KEY")
        if not secret:
            raise HTTPException(status_code=503, detail="STRIPE_SECRET_KEY is not configured")
        stripe.api_key = secret
        try:
            await asyncio.to_thread(stripe.checkout.Session.expire, payment.stripe_session_id)
        except stripe.StripeError as exc:
            raise HTTPException(
                status_code=409,
                detail="Checkout Session could not be expired; payment may already be complete",
            ) from exc
    order.status = OrderStatus.CANCELED
    await session.commit()
    await session.refresh(order)
    return order


@admin_router.get("/carts", response_model=list[AdminCartItem])
async def inspect_carts(
    _admin: Administrator,
    session: Session,
    user_id: Annotated[int | None, Query(gt=0)] = None,
) -> list[CartItem]:
    query = select(CartItem).order_by(CartItem.user_id, CartItem.created_at, CartItem.movie_id)
    if user_id is not None:
        query = query.where(CartItem.user_id == user_id)
    return list(await session.scalars(query))


@admin_router.get("/orders", response_model=list[OrderResponse])
async def inspect_orders(
    _admin: Administrator,
    session: Session,
    user_id: Annotated[int | None, Query(gt=0)] = None,
    order_status: Annotated[OrderStatus | None, Query(alias="status")] = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
) -> list[Order]:
    query = select(Order).order_by(Order.created_at.desc(), Order.id.desc())
    if user_id is not None:
        query = query.where(Order.user_id == user_id)
    if order_status is not None:
        query = query.where(Order.status == order_status)
    if created_from is not None:
        query = query.where(Order.created_at >= created_from)
    if created_to is not None:
        query = query.where(Order.created_at <= created_to)
    return list(await session.scalars(query))
