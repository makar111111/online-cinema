from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class MovieResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    uuid: UUID
    name: str
    year: int
    time: int
    description: str
    price: Decimal
    imdb: float
    votes: int
    meta_score: float | None
    gross: Decimal | None


class MoviePage(BaseModel):
    items: list[MovieResponse]
    page: int
    per_page: int
    total: int
