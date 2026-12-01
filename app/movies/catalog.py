from typing import Annotated

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.movies.management import Moderator
from app.movies.models import Certification, Director, Genre, Star, movie_genres
from app.movies.routes import Session
from app.movies.schemas import NamedItem

router = APIRouter(prefix="/api/v1/catalog", tags=["catalog dictionaries"])
models = {"genres": Genre, "stars": Star, "directors": Director, "certifications": Certification}


class NamedInput(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


def catalog_model(kind: str):
    model = models.get(kind)
    if model is None:
        raise HTTPException(status_code=404, detail="Catalog not found")
    return model


def check_name(kind: str, name: str) -> None:
    if kind == "certifications" and len(name) > 50:
        raise HTTPException(status_code=422, detail="Certification name is too long")


@router.get("/{kind}")
async def list_entries(kind: str, session: Session) -> list[dict]:
    """List genres, stars, directors or certifications; genres include movie counts."""
    model = catalog_model(kind)
    if kind == "genres":
        rows = (await session.execute(
            select(Genre, func.count(movie_genres.c.movie_id))
            .outerjoin(movie_genres, Genre.id == movie_genres.c.genre_id)
            .group_by(Genre.id).order_by(Genre.name)
        )).all()
        return [{"id": entry.id, "name": entry.name, "movie_count": count} for entry, count in rows]
    items = await session.scalars(select(model).order_by(model.name))
    return [{"id": item.id, "name": item.name} for item in items]


@router.get("/{kind}/{item_id}", response_model=NamedItem)
async def get_entry(kind: str, item_id: int, session: Session) -> NamedItem:
    """Read one dictionary entry."""
    entry = await session.get(catalog_model(kind), item_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Entry not found")
    return NamedItem.model_validate(entry)


@router.post("/{kind}", status_code=status.HTTP_201_CREATED, response_model=NamedItem)
async def create_entry(kind: str, payload: NamedInput, _user: Moderator, session: Session) -> NamedItem:
    """Create a dictionary entry as a moderator or administrator."""
    model = catalog_model(kind)
    check_name(kind, payload.name)
    entry = model(name=payload.name)
    session.add(entry)
    try:
        await session.flush()
        result = NamedItem.model_validate(entry)
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Entry already exists") from exc
    return result


@router.put("/{kind}/{item_id}", response_model=NamedItem)
async def update_entry(kind: str, item_id: int, payload: NamedInput, _user: Moderator, session: Session) -> NamedItem:
    """Rename a dictionary entry as a moderator or administrator."""
    entry = await session.get(catalog_model(kind), item_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Entry not found")
    check_name(kind, payload.name)
    entry.name = payload.name
    try:
        await session.flush()
        result = NamedItem.model_validate(entry)
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Entry already exists") from exc
    return result


@router.delete("/{kind}/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_entry(kind: str, item_id: int, _user: Moderator, session: Session) -> Response:
    """Delete a dictionary entry unless its certification is in use."""
    entry = await session.get(catalog_model(kind), item_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Entry not found")
    if kind == "certifications" and item_id == 1:
        raise HTTPException(status_code=409, detail="The default certification cannot be deleted")
    try:
        await session.delete(entry)
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Certification is used by a film") from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
