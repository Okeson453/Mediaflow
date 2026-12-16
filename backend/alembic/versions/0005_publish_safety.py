"""Persist source context and ambiguous final-chunk state."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0005_publish_safety"
down_revision = "0004_segment_transcript_upload_session"
branch_labels = None
depends_on = None

def upgrade():
    inspector = inspect(op.get_bind())
    job_columns = {column["name"] for column in inspector.get_columns("video_jobs")}
    if "source_description" not in job_columns:
        op.add_column("video_jobs", sa.Column("source_description", sa.Text(), nullable=True))
    segment_columns = {column["name"] for column in inspect(op.get_bind()).get_columns("video_segments")}
    if "upload_unconfirmed" not in segment_columns:
        op.add_column("video_segments", sa.Column("upload_unconfirmed", sa.Boolean(), nullable=False, server_default=sa.false()))

def downgrade():
    # Retain recovery evidence during rollback; destructive downgrade is unsafe.
    pass
