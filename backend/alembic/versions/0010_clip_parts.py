"""Persist an optional exact clip-part count per video job."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0010_clip_parts"
down_revision = "0009_source_url_retention"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in inspect(op.get_bind()).get_columns("video_jobs")}
    if "clip_parts" not in columns:
        op.add_column("video_jobs", sa.Column("clip_parts", sa.Integer(), nullable=True))


def downgrade():
    columns = {column["name"] for column in inspect(op.get_bind()).get_columns("video_jobs")}
    if "clip_parts" in columns:
        op.drop_column("video_jobs", "clip_parts")
