from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from app.commerce.models import OrderStatus, PaymentStatus
from app.movies.schemas import NamedItem


class CartMovie(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    price: Decimal
    year: int
    genres: list[NamedItem]


class CartItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    movie: CartMovie
    created_at: datetime


class AdminCartItem(CartItemResponse):
    user_id: int


class OrderItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    movie_id: int | None
    price: Decimal
    movie_title: str
    movie_year: int
    genre_names: list[str]


class OrderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    status: OrderStatus
    total: Decimal
    created_at: datetime
    items: list[OrderItemResponse]


class CheckoutResponse(BaseModel):
    checkout_url: str
    session_id: str


class PaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    order_id: int
    user_id: int
    status: PaymentStatus
    amount: Decimal
    currency: str
    stripe_session_id: str | None
    created_at: datetime
