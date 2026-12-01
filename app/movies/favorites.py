from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.accounts.sessions import AuthenticatedUser
from app.movies.models import Favorite, Movie
from app.movies.routes import Session
from app.movies.schemas import MovieResponse

router = APIRouter(prefix="/api/v1/favorites", tags=["favorites"])


@router.get("", response_model=list[MovieResponse])
async def list_favorites(user: AuthenticatedUser, session: Session) -> list[MovieResponse]:
    """List the current user's favorite films."""
    movies = await session.scalars(
        select(Movie).join(Favorite).where(Favorite.user_id == user.id).order_by(Movie.id)
    )
    return [MovieResponse.model_validate(movie) for movie in movies]


@router.post(
    "/{movie_id}",
    status_code=status.HTTP_201_CREATED,
    responses={404: {"description": "Film not found"}, 409: {"description": "Already in favorites"}},
)
async def add_favorite(movie_id: int, user: AuthenticatedUser, session: Session) -> Response:
    """Save a film in the authenticated user's favorites."""
    user_id = user.id
    if await session.get(Movie, movie_id) is None:
        raise HTTPException(status_code=404, detail="Film not found")
    session.add(Favorite(user_id=user_id, movie_id=movie_id))
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        if await session.get(Favorite, (user_id, movie_id)) is None:
            raise
        raise HTTPException(status_code=409, detail="Film is already in favorites") from exc
    return Response(status_code=status.HTTP_201_CREATED)


@router.delete(
    "/{movie_id}", status_code=status.HTTP_204_NO_CONTENT,
    responses={404: {"description": "Film is not in favorites"}},
)
async def remove_favorite(movie_id: int, user: AuthenticatedUser, session: Session) -> Response:
    """Remove a film from the authenticated user's favorites."""
    removed = await session.scalar(
        delete(Favorite).where(Favorite.user_id == user.id, Favorite.movie_id == movie_id)
        .returning(Favorite.movie_id)
    )
    if removed is None:
        raise HTTPException(status_code=404, detail="Film is not in favorites")
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
