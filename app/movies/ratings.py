from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.accounts.sessions import AuthenticatedUser
from app.movies.models import Movie, Rating
from app.movies.routes import Session

router = APIRouter(prefix="/api/v1/movies", tags=["ratings"])


class RatingRequest(BaseModel):
    score: Annotated[int, Field(ge=1, le=10, strict=True)]


class RatingSummary(BaseModel):
    count: int
    average: float | None


@router.get("/{movie_id}/rating", responses={404: {"description": "Film not found"}})
async def rating_summary(movie_id: int, session: Session) -> RatingSummary:
    """Return the number and average of user ratings."""
    if await session.get(Movie, movie_id) is None:
        raise HTTPException(status_code=404, detail="Film not found")
    count, average = (
        await session.execute(
            select(func.count(Rating.score), func.avg(Rating.score)).where(Rating.movie_id == movie_id)
        )
    ).one()
    return RatingSummary(count=count, average=average)


@router.put("/{movie_id}/rating", responses={404: {"description": "Film not found"}})
async def set_rating(
    movie_id: int, payload: RatingRequest, user: AuthenticatedUser, session: Session
) -> RatingSummary:
    """Set or update the current user's rating, using a whole number from 1 to 10."""
    movie = await session.scalar(select(Movie).where(Movie.id == movie_id).with_for_update())
    if movie is None:
        raise HTTPException(status_code=404, detail="Film not found")
    rating = await session.get(Rating, (user.id, movie_id))
    if rating is None:
        session.add(Rating(user_id=user.id, movie_id=movie_id, score=payload.score))
    else:
        rating.score = payload.score
    await session.flush()
    summary = await rating_summary(movie_id, session)
    await session.commit()
    return summary
