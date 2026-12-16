"""Persist Google Drive resumable upload sessions and metadata review state."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0006_drive_resumable_upload"
down_revision = "0005_publish_safety"
branch_labels = None
depends_on = None

def upgrade():
    existing = {column["name"] for column in inspect(op.get_bind()).get_columns("video_segments")}
    additions = [
        sa.Column("metadata_review_required", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("drive_resumable_uri", sa.Text(), nullable=True),
        sa.Column("drive_resumable_progress", sa.BigInteger(), nullable=False, server_default="0"),
    ]
    for column in additions:
        if column.name not in existing:
            op.add_column("video_segments", column)

def downgrade():
    # Keep resumable-session evidence and manual-review flags on rollback.
    pass
