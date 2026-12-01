"""Add movie categories and people, preserving existing films.

Revision ID: 4b2c8fa67d11
Revises: 22f2a208c59b
"""

from alembic import op
import sqlalchemy as sa

revision = "4b2c8fa67d11"
down_revision = "22f2a208c59b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table, length in (("genres", 255), ("stars", 255), ("directors", 255), ("certifications", 50)):
        op.create_table(
            table,
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("name", sa.String(length), nullable=False, unique=True),
        )
    op.execute("INSERT INTO certifications (id, name) VALUES (1, 'Unspecified')")
    op.execute("SELECT setval(pg_get_serial_sequence('certifications', 'id'), 1, true)")
    op.add_column("movies", sa.Column("certification_id", sa.Integer(), server_default="1", nullable=False))
    op.create_foreign_key("fk_movies_certification", "movies", "certifications", ["certification_id"], ["id"])
    for table, target, key in (
        ("movie_genres", "genres", "genre_id"),
        ("movie_stars", "stars", "star_id"),
        ("movie_directors", "directors", "director_id"),
    ):
        op.create_table(
            table,
            sa.Column("movie_id", sa.Integer(), sa.ForeignKey("movies.id", ondelete="CASCADE"), primary_key=True),
            sa.Column(key, sa.Integer(), sa.ForeignKey(f"{target}.id", ondelete="CASCADE"), primary_key=True),
        )


def downgrade() -> None:
    for table in ("movie_directors", "movie_stars", "movie_genres"):
        op.drop_table(table)
    op.drop_constraint("fk_movies_certification", "movies", type_="foreignkey")
    op.drop_column("movies", "certification_id")
    for table in ("directors", "stars", "genres", "certifications"):
        op.drop_table(table)
