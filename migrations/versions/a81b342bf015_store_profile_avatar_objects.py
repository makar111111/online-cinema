"""store private profile avatar object keys

Revision ID: a81b342bf015
Revises: 22f2a208c59b
Create Date: 2026-12-02
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "a81b342bf015"
down_revision: str | Sequence[str] | None = "22f2a208c59b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("user_profiles", sa.Column("avatar_object_key", sa.String(length=200)))


def downgrade() -> None:
    op.drop_column("user_profiles", "avatar_object_key")
