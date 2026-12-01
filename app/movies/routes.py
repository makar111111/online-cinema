from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.movies.models import Movie
from app.movies.schemas import MoviePage, MovieResponse

router = APIRouter(prefix="/api/v1/movies", tags=["movies"])
Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("", response_model=MoviePage)
async def list_movies(
    session: Session,
    page: Annotated[int, Query(ge=1, description="Page number")] = 1,
    per_page: Annotated[int, Query(ge=1, le=100, description="Movies per page")] = 10,
) -> MoviePage:
    """List films in ascending ID order with page metadata."""
    total = await session.scalar(select(func.count()).select_from(Movie))
    result = await session.scalars(
        select(Movie).order_by(Movie.id).offset((page - 1) * per_page).limit(per_page)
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
