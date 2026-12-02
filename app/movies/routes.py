from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.movies.models import Director, Genre, Movie, MovieReaction, Star
from app.movies.schemas import MoviePage, MovieResponse

router = APIRouter(prefix="/api/v1/movies", tags=["movies"])
Session = Annotated[AsyncSession, Depends(get_session)]
SortOrder = Literal[
    "id", "-id", "name", "-name", "year", "-year", "price", "-price", "imdb", "-imdb",
    "popularity", "-popularity",
]


def movie_filters(search: str | None, year: int | None, min_imdb: float | None, genre_id: int | None) -> list:
    filters = []
    if search is not None:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        filters.append(or_(
            Movie.name.ilike(pattern, escape="\\"), Movie.description.ilike(pattern, escape="\\"),
            Movie.stars.any(Star.name.ilike(pattern, escape="\\")),
            Movie.directors.any(Director.name.ilike(pattern, escape="\\")),
        ))
    if year is not None:
        filters.append(Movie.year == year)
    if min_imdb is not None:
        filters.append(Movie.imdb >= min_imdb)
    if genre_id is not None:
        filters.append(Movie.genres.any(Genre.id == genre_id))
    return filters


def movie_ordering(sort: SortOrder):
    if sort.lstrip("-") == "popularity":
        score = select(func.coalesce(func.sum(MovieReaction.reaction), 0)).where(
            MovieReaction.movie_id == Movie.id
        ).scalar_subquery()
        return score.desc() if sort.startswith("-") else score.asc()
    column = {
        "id": Movie.id, "name": Movie.name, "year": Movie.year,
        "price": Movie.price, "imdb": Movie.imdb,
    }[sort.lstrip("-")]
    return column.desc() if sort.startswith("-") else column.asc()


@router.get("", response_model=MoviePage)
async def list_movies(
    session: Session,
    page: Annotated[int, Query(ge=1, description="Page number")] = 1,
    per_page: Annotated[int, Query(ge=1, le=100, description="Movies per page")] = 10,
    search: Annotated[
        str | None, Query(min_length=1, max_length=100, description="Title, description, actor or director")
    ] = None,
    year: Annotated[int | None, Query(ge=1888, le=2100, description="Release year")] = None,
    min_imdb: Annotated[float | None, Query(ge=0, le=10, description="Minimum IMDb score")] = None,
    genre_id: Annotated[int | None, Query(gt=0, description="Genre ID")] = None,
    sort: Annotated[SortOrder, Query(description="Sort field, prefix with - for descending")] = "id",
) -> MoviePage:
    """Search, filter and sort films with page metadata."""
    filters = movie_filters(search, year, min_imdb, genre_id)
    total = await session.scalar(select(func.count()).select_from(Movie).where(*filters))
    ordering = movie_ordering(sort)
    result = await session.scalars(
        select(Movie).where(*filters).order_by(ordering, Movie.id.asc())
        .offset((page - 1) * per_page).limit(per_page)
    )
    return MoviePage(
        items=[MovieResponse.model_validate(movie) for movie in result],
        page=page,
        per_page=per_page,
        total=total or 0,
    )


@router.get(
    "/{movie_id}", response_model=MovieResponse, responses={404: {"description": "Film not found"}}
)
async def get_movie(movie_id: int, session: Session) -> MovieResponse:
    """Return the details of one film by its numeric ID."""
    movie = await session.get(Movie, movie_id)
    if movie is None:
        raise HTTPException(status_code=404, detail="Film not found")
    return MovieResponse.model_validate(movie)
