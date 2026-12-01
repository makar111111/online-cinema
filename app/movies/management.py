from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.accounts.models import Role, User, UserGroup
from app.accounts.sessions import AuthenticatedUser
from app.movies.models import Movie
from app.movies.routes import Session
from app.movies.schemas import MovieInput, MovieResponse

router = APIRouter(prefix="/api/v1/movies", tags=["movie management"])


async def moderator(user: AuthenticatedUser, session: Session) -> User:
    group = await session.get(UserGroup, user.group_id)
    if group is None or group.name not in (Role.MODERATOR.value, Role.ADMIN.value):
        raise HTTPException(status_code=403, detail="Moderator access required")
    return user


Moderator = Annotated[User, Depends(moderator)]
errors = {403: {"description": "Moderator or administrator access required"},
          409: {"description": "A film with this name, year and duration already exists"}}


async def save_movie(session: Session, movie: Movie) -> MovieResponse:
    name, year, duration, movie_id = movie.name, movie.year, movie.time, movie.id
    try:
        await session.flush()
        result = MovieResponse.model_validate(movie)
        await session.commit()
        return result
    except IntegrityError as exc:
        await session.rollback()
        duplicate = await session.scalar(
            select(Movie.id).where(
                Movie.name == name, Movie.year == year, Movie.time == duration, Movie.id != movie_id
            )
        )
        if duplicate is None:
            raise
        raise HTTPException(status_code=409, detail="Film already exists") from exc


@router.post("", status_code=status.HTTP_201_CREATED, responses=errors)
async def create_movie(payload: MovieInput, _user: Moderator, session: Session) -> MovieResponse:
    """Create a film as a moderator or administrator."""
    movie = Movie(**payload.model_dump())
    session.add(movie)
    return await save_movie(session, movie)


@router.put("/{movie_id}", responses={**errors, 404: {"description": "Film not found"}})
async def update_movie(
    movie_id: int, payload: MovieInput, _user: Moderator, session: Session
) -> MovieResponse:
    """Replace a film's editable fields."""
    movie = await session.get(Movie, movie_id)
    if movie is None:
        raise HTTPException(status_code=404, detail="Film not found")
    for name, value in payload.model_dump().items():
        setattr(movie, name, value)
    return await save_movie(session, movie)


@router.delete(
    "/{movie_id}", status_code=status.HTTP_204_NO_CONTENT,
    responses={403: {"description": "Moderator access required"}, 404: {"description": "Film not found"}},
)
async def delete_movie(movie_id: int, _user: Moderator, session: Session) -> Response:
    """Delete a film as a moderator or administrator."""
    movie = await session.get(Movie, movie_id)
    if movie is None:
        raise HTTPException(status_code=404, detail="Film not found")
    await session.delete(movie)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
