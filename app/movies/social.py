from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.accounts.sessions import AuthenticatedUser
from app.movies.models import Comment, CommentLike, Movie, MovieReaction, Notification
from app.movies.routes import Session

router = APIRouter(prefix="/api/v1", tags=["social"])


class ReactionInput(BaseModel):
    reaction: Literal["like", "dislike"] = Field(description="Your reaction; PUT replaces an existing reaction")


class Counts(BaseModel):
    likes: int
    dislikes: int


class CommentInput(BaseModel):
    content: Annotated[str, Field(min_length=1, max_length=5000)]
    parent_id: int | None = Field(default=None, gt=0, description="Optional comment being replied to")


class CommentOutput(BaseModel):
    id: int
    movie_id: int
    author_id: int
    parent_id: int | None
    content: str
    created_at: datetime
    likes: int


class NotificationOutput(BaseModel):
    id: int
    actor_id: int
    comment_id: int
    kind: str
    is_read: bool
    created_at: datetime


async def ensure_movie(session: Session, movie_id: int) -> None:
    if await session.get(Movie, movie_id) is None:
        raise HTTPException(status_code=404, detail="Film not found")


async def comment_output(session: Session, comment: Comment) -> CommentOutput:
    likes = await session.scalar(
        select(func.count()).select_from(CommentLike).where(CommentLike.comment_id == comment.id)
    )
    return CommentOutput(id=comment.id, movie_id=comment.movie_id, author_id=comment.author_id,
                         parent_id=comment.parent_id, content=comment.content,
                         created_at=comment.created_at, likes=likes or 0)


@router.put("/movies/{movie_id}/reaction", response_model=Counts,
            responses={404: {"description": "Film not found"}})
async def set_movie_reaction(movie_id: int, body: ReactionInput, user: AuthenticatedUser,
                             session: Session) -> Counts:
    """Set one like or dislike for this user and film; a new value replaces the previous one."""
    await ensure_movie(session, movie_id)
    value = 1 if body.reaction == "like" else -1
    dialect = session.get_bind().dialect.name
    insert = pg_insert if dialect == "postgresql" else sqlite_insert
    statement = insert(MovieReaction).values(user_id=user.id, movie_id=movie_id, reaction=value)
    statement = statement.on_conflict_do_update(
        index_elements=[MovieReaction.user_id, MovieReaction.movie_id],
        set_={"reaction": value},
    )
    await session.execute(statement)
    await session.commit()
    return await movie_counts(session, movie_id)


@router.delete("/movies/{movie_id}/reaction", status_code=204,
               responses={404: {"description": "Film or current user's reaction not found"}})
async def remove_movie_reaction(movie_id: int, user: AuthenticatedUser, session: Session) -> Response:
    """Remove the current user's reaction, if present."""
    reaction = await session.get(MovieReaction, (user.id, movie_id))
    if reaction is None:
        raise HTTPException(status_code=404, detail="Reaction not found")
    await session.delete(reaction)
    await session.commit()
    return Response(status_code=204)


async def movie_counts(session: Session, movie_id: int) -> Counts:
    values = await session.execute(select(
        func.count().filter(MovieReaction.reaction == 1),
        func.count().filter(MovieReaction.reaction == -1),
    ).where(MovieReaction.movie_id == movie_id))
    likes, dislikes = values.one()
    return Counts(likes=likes, dislikes=dislikes)


@router.get("/movies/{movie_id}/reactions", response_model=Counts,
            responses={404: {"description": "Film not found"}})
async def get_movie_reactions(movie_id: int, session: Session) -> Counts:
    """Return total likes and dislikes for a film."""
    await ensure_movie(session, movie_id)
    return await movie_counts(session, movie_id)


@router.post("/movies/{movie_id}/comments", response_model=CommentOutput, status_code=201,
             responses={404: {"description": "Film or parent comment not found"},
                        422: {"description": "Parent belongs to another film"}})
async def create_comment(movie_id: int, body: CommentInput, user: AuthenticatedUser,
                         session: Session) -> CommentOutput:
    """Post a comment or reply; replying notifies the parent comment's author."""
    await ensure_movie(session, movie_id)
    parent = None
    if body.parent_id is not None:
        parent = await session.get(Comment, body.parent_id)
        if parent is None:
            raise HTTPException(status_code=404, detail="Parent comment not found")
        if parent.movie_id != movie_id:
            raise HTTPException(status_code=422, detail="Parent comment belongs to another film")
    content = body.content.strip()
    if not content:
        raise HTTPException(status_code=422, detail="Comment cannot be blank")
    comment = Comment(movie_id=movie_id, author_id=user.id, parent_id=body.parent_id, content=content)
    session.add(comment)
    await session.flush()
    if parent and parent.author_id != user.id:
        session.add(Notification(recipient_id=parent.author_id, actor_id=user.id, comment_id=comment.id, kind="reply"))
    await session.commit()
    await session.refresh(comment)
    return await comment_output(session, comment)


@router.get("/movies/{movie_id}/comments", response_model=list[CommentOutput],
            responses={404: {"description": "Film not found"}})
async def list_comments(movie_id: int, session: Session,
                        limit: Annotated[int, Query(ge=1, le=100)] = 50,
                        offset: Annotated[int, Query(ge=0)] = 0) -> list[CommentOutput]:
    """List comments and replies in creation order with bounded pagination."""
    await ensure_movie(session, movie_id)
    comments = await session.scalars(select(Comment).where(Comment.movie_id == movie_id)
                                     .order_by(Comment.id).offset(offset).limit(limit))
    return [await comment_output(session, c) for c in comments]


@router.post("/comments/{comment_id}/likes", status_code=204,
             responses={404: {"description": "Comment not found"}})
async def like_comment(comment_id: int, user: AuthenticatedUser, session: Session) -> Response:
    """Like a comment; the author receives one private notification, except for self-likes."""
    comment = await session.get(Comment, comment_id)
    if comment is None:
        raise HTTPException(status_code=404, detail="Comment not found")
    if await session.get(CommentLike, (user.id, comment_id)) is not None:
        return Response(status_code=204)
    session.add(CommentLike(user_id=user.id, comment_id=comment_id))
    if comment.author_id != user.id:
        session.add(Notification(recipient_id=comment.author_id, actor_id=user.id,
                                 comment_id=comment_id, kind="like"))
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
    return Response(status_code=204)


@router.get("/inbox", response_model=list[NotificationOutput])
async def list_inbox(user: AuthenticatedUser, session: Session,
                     unread_only: bool = False, limit: Annotated[int, Query(ge=1, le=100)] = 50,
                     offset: Annotated[int, Query(ge=0)] = 0) -> list[NotificationOutput]:
    """List only the authenticated user's notifications, newest first."""
    query = select(Notification).where(Notification.recipient_id == user.id)
    if unread_only:
        query = query.where(Notification.is_read.is_(False))
    rows = await session.scalars(query.order_by(Notification.id.desc()).offset(offset).limit(limit))
    return [NotificationOutput(id=n.id, actor_id=n.actor_id, comment_id=n.comment_id,
                               kind=n.kind, is_read=n.is_read, created_at=n.created_at) for n in rows]


@router.post("/inbox/{notification_id}/read", status_code=204,
             responses={404: {"description": "Notification not found in current user's inbox"}})
async def mark_read(notification_id: int, user: AuthenticatedUser, session: Session) -> Response:
    """Mark one notification as read; notifications belonging to other users are hidden."""
    notification = await session.get(Notification, notification_id)
    if notification is None or notification.recipient_id != user.id:
        raise HTTPException(status_code=404, detail="Notification not found")
    notification.is_read = True
    await session.commit()
    return Response(status_code=204)
