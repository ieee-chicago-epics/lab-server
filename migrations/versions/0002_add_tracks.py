"""add tracks

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The three learning tracks (see lab-docs). Stored here because every station needs one.
# "position" sets the order they are shown in, easiest first.
TRACKS = [
    {"id": "mbot", "name": "Maze Robot", "level": "Entry", "position": 1},
    {"id": "arm", "name": "Robotic Arm", "level": "Intermediate", "position": 2},
    {"id": "vehicle", "name": "Self-Driving Vehicle", "level": "Advanced", "position": 3},
]


def upgrade() -> None:
    tracks = op.create_table(
        "tracks",
        sa.Column("id", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("level", sa.String(length=50), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.bulk_insert(tracks, TRACKS)
    with op.batch_alter_table("stations") as batch:
        batch.create_foreign_key("fk_stations_robot_type_tracks", "tracks", ["robot_type"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("stations") as batch:
        batch.drop_constraint("fk_stations_robot_type_tracks", type_="foreignkey")
    op.drop_table("tracks")
