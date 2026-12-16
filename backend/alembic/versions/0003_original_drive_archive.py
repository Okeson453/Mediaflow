"""Track the verified original source archive in Google Drive."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0003_original_drive_archive"
down_revision = "0002_video_segments"
branch_labels = None
depends_on = None

def upgrade():
    inspector = inspect(op.get_bind())
    existing = {column["name"] for column in inspector.get_columns("video_jobs")}
    if "drive_original_file_id" not in existing:
        op.add_column("video_jobs", sa.Column("drive_original_file_id", sa.String(200), nullable=True))
    if "drive_original_verified" not in existing:
        op.add_column("video_jobs", sa.Column("drive_original_verified", sa.Boolean(), nullable=False, server_default=sa.false()))

def downgrade():
    # Keep archive evidence during rollback; removing it could cause duplicate uploads.
    pass
