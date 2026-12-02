from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.accounts.models import Role, User, UserGroup
from app.accounts.sessions import AuthenticatedUser
from app.movies.models import Certification, Director, Genre, Movie, Star
from app.movies.routes import Session
from app.movies.schemas import MovieInput, MovieResponse

router = APIRouter(prefix="/api/v1/movies", tags=["movie management"])


async def moderator(user: AuthenticatedUser, session: Session) -> User:
    group = await session.get(UserGroup, user.group_id)
    if group is None or group.name not in (Role.MODERATOR.value, Role.ADMIN.value):
        raise HTTPException(status_code=403, detail="Moderator access required")
    return user


Moderator = Annotated[User, Depends(moderator)]
errors: dict[int | str, dict[str, Any]] = {
    403: {"description": "Moderator or administrator access required"},
    409: {"description": "A film with this name, year and duration already exists"},
}


async def save_movie(session: Session, movie: Movie) -> MovieResponse:
    name, year, duration, movie_id = movie.name, movie.year, movie.time, movie.id
    try:
        await session.flush()
        await session.refresh(movie, attribute_names=["certification", "genres", "stars", "directors"])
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


async def set_movie_metadata(session: Session, movie: Movie, payload: MovieInput) -> None:
    if await session.get(Certification, payload.certification_id) is None:
        raise HTTPException(status_code=422, detail="Unknown certification")
    for attribute, model, identifiers in (
        ("genres", Genre, payload.genre_ids),
        ("stars", Star, payload.star_ids),
        ("directors", Director, payload.director_ids),
    ):
        unique_ids = set(identifiers)
        items = list(await session.scalars(select(model).where(model.id.in_(unique_ids))))
        if len(items) != len(unique_ids):
            raise HTTPException(status_code=422, detail=f"Unknown {attribute}")
        setattr(movie, attribute, items)


@router.post("", status_code=status.HTTP_201_CREATED, responses=errors)
async def create_movie(payload: MovieInput, _user: Moderator, session: Session) -> MovieResponse:
    """Create a film as a moderator or administrator."""
    movie = Movie(**payload.model_dump(exclude={"genre_ids", "star_ids", "director_ids"}))
    await set_movie_metadata(session, movie, payload)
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
    for name, value in payload.model_dump(exclude={"genre_ids", "star_ids", "director_ids"}).items():
        setattr(movie, name, value)
    with session.no_autoflush:
        await set_movie_metadata(session, movie, payload)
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
    # Imports stay local so the movie catalog can still be used independently
    # while Alembic imports every model for metadata discovery.
    from app.commerce.models import CartItem, Order, OrderItem, OrderStatus, PurchasedMovie

    if await session.scalar(select(PurchasedMovie.user_id).where(PurchasedMovie.movie_id == movie_id)) is not None:
        raise HTTPException(status_code=409, detail="Purchased films cannot be deleted")
    if await session.scalar(select(CartItem.user_id).where(CartItem.movie_id == movie_id)) is not None:
        raise HTTPException(status_code=409, detail="Film is still present in one or more carts")
    pending_order = await session.scalar(
        select(OrderItem.id).join(Order).where(
            OrderItem.movie_id == movie_id, Order.status == OrderStatus.PENDING
        )
    )
    if pending_order is not None:
        raise HTTPException(status_code=409, detail="Film belongs to a pending order")
    # Keep canceled order history through its title/year/genre snapshots. The
    # explicit update also makes SQLite tests match PostgreSQL's ON DELETE SET NULL.
    await session.execute(
        update(OrderItem)
        .where(OrderItem.movie_id == movie_id)
        .values(movie_id=None)
    )
    await session.delete(movie)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="Film was added to a cart, pending order, or purchase while deletion was in progress",
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
