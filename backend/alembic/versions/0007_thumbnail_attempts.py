"""Track bounded thumbnail-only retries."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0007_thumbnail_attempts"
down_revision = "0006_drive_resumable_upload"
branch_labels = None
depends_on = None

def upgrade():
    existing = {column["name"] for column in inspect(op.get_bind()).get_columns("video_segments")}
    if "thumbnail_attempts" not in existing:
        op.add_column("video_segments", sa.Column("thumbnail_attempts", sa.Integer(), nullable=False, server_default="0"))

def downgrade():
    op.drop_column("video_segments", "thumbnail_attempts")
