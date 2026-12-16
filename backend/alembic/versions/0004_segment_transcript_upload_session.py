"""Persist segment transcripts and resumable YouTube upload sessions."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0004_segment_transcript_upload_session"
down_revision = "0003_original_drive_archive"
branch_labels = None
depends_on = None

def upgrade():
    inspector = inspect(op.get_bind())
    existing = {column["name"] for column in inspector.get_columns("video_segments")}
    if "progress" not in existing:
        op.add_column("video_segments", sa.Column("progress", sa.Integer(), nullable=False, server_default="0"))
    if "processing_method" not in existing:
        op.add_column("video_segments", sa.Column("processing_method", sa.String(30), nullable=True))
    if "thumbnail_text" not in existing:
        op.add_column("video_segments", sa.Column("thumbnail_text", sa.String(120), nullable=True))
    if "transcript_text" not in existing:
        op.add_column("video_segments", sa.Column("transcript_text", sa.Text(), nullable=True))
    if "youtube_resumable_progress" not in existing:
        op.add_column("video_segments", sa.Column("youtube_resumable_progress", sa.BigInteger(), nullable=False, server_default="0"))
    if "youtube_resumable_uri" not in existing:
        op.add_column("video_segments", sa.Column("youtube_resumable_uri", sa.Text(), nullable=True))

def downgrade():
    # Retain recovery metadata on rollback; destructive downgrade is intentionally avoided.
    pass
