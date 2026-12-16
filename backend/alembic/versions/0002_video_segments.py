"""Add segment publishing and archive tracking."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0002_video_segments"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)
    existing = {column["name"] for column in inspector.get_columns("video_jobs")}
    additions = [
        sa.Column("clipping_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("clip_target_minutes", sa.Integer(), nullable=False, server_default="20"),
        sa.Column("publish_interval_minutes", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("drive_folder_id", sa.String(200), nullable=True),
        sa.Column("drive_videos_folder_id", sa.String(200), nullable=True),
        sa.Column("drive_thumbnails_folder_id", sa.String(200), nullable=True),
        sa.Column("drive_metadata_folder_id", sa.String(200), nullable=True),
        sa.Column("archived", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("original_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
    ]
    for column in additions:
        if column.name not in existing:
            op.add_column("video_jobs", column)

    inspector = inspect(bind)
    if not inspector.has_table("video_segments"):
        # Keep this migration immutable: do not import the live ORM model here.
        op.create_table(
            "video_segments",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("job_id", sa.String(36), sa.ForeignKey("video_jobs.id", ondelete="CASCADE"), nullable=False),
            sa.Column("segment_number", sa.Integer(), nullable=False),
            sa.Column("total_segments", sa.Integer(), nullable=False),
            sa.Column("start_seconds", sa.Float(), nullable=False),
            sa.Column("end_seconds", sa.Float(), nullable=False),
            sa.Column("duration", sa.Float(), nullable=False),
            sa.Column("file_path", sa.Text(), nullable=True),
            sa.Column("file_size", sa.BigInteger(), nullable=True),
            sa.Column("width", sa.Integer(), nullable=True),
            sa.Column("height", sa.Integer(), nullable=True),
            sa.Column("codec", sa.String(40), nullable=True),
            sa.Column("checksum", sa.String(64), nullable=True),
            sa.Column("processing_status", sa.String(40), nullable=False),
            sa.Column("drive_file_id", sa.String(200), nullable=True),
            sa.Column("drive_verified", sa.Boolean(), nullable=False),
            sa.Column("thumbnail_drive_file_id", sa.String(200), nullable=True),
            sa.Column("metadata_drive_file_id", sa.String(200), nullable=True),
            sa.Column("youtube_video_id", sa.String(40), nullable=True, unique=True),
            sa.Column("youtube_url", sa.Text(), nullable=True),
            sa.Column("title", sa.String(100), nullable=True),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("hashtags", sa.JSON(), nullable=True),
            sa.Column("tags", sa.JSON(), nullable=True),
            sa.Column("category_id", sa.String(20), nullable=True),
            sa.Column("thumbnail_path", sa.Text(), nullable=True),
            sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("job_id", "segment_number", name="uq_video_segments_job_segment"),
        )
        op.create_index("ix_video_segments_job_id", "video_segments", ["job_id"])
        op.create_index("ix_video_segments_processing_status", "video_segments", ["processing_status"])
        op.create_index("ix_video_segments_scheduled_at", "video_segments", ["scheduled_at"])
    else:
        cols = {column["name"] for column in inspect(bind).get_columns("video_segments")}
        if "thumbnail_drive_file_id" not in cols:
            op.add_column("video_segments", sa.Column("thumbnail_drive_file_id", sa.String(200), nullable=True))
        if "metadata_drive_file_id" not in cols:
            op.add_column("video_segments", sa.Column("metadata_drive_file_id", sa.String(200), nullable=True))


def downgrade():
    # Data-bearing segment state is intentionally retained; destructive rollback is unsafe.
    pass
