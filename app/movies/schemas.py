from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class NamedItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str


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
    certification: NamedItem | None
    genres: list[NamedItem]
    stars: list[NamedItem]
    directors: list[NamedItem]


class MoviePage(BaseModel):
    items: list[MovieResponse]
    page: int
    per_page: int
    total: int


class MovieInput(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    year: Annotated[int, Field(ge=1888, le=2100)]
    time: Annotated[int, Field(gt=0)]
    description: Annotated[str, Field(min_length=1)]
    price: Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=2)]
    imdb: Annotated[float, Field(ge=0, le=10)]
    votes: Annotated[int, Field(ge=0)] = 0
    meta_score: Annotated[float | None, Field(ge=0, le=100)] = None
    gross: Annotated[Decimal | None, Field(ge=0, max_digits=14, decimal_places=2)] = None
    certification_id: Annotated[int, Field(gt=0)] = 1
    genre_ids: list[int] = Field(default_factory=list)
    star_ids: list[int] = Field(default_factory=list)
    director_ids: list[int] = Field(default_factory=list)
