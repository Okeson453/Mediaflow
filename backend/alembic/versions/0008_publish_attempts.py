"""Bound per-segment publishing attempts."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
revision = "0008_publish_attempts"
down_revision = "0007_thumbnail_attempts"
branch_labels = None
depends_on = None
def upgrade():
    if "publish_attempts" not in {c["name"] for c in inspect(op.get_bind()).get_columns("video_segments")}:
        op.add_column("video_segments", sa.Column("publish_attempts", sa.Integer(), nullable=False, server_default="0"))
def downgrade():
    op.drop_column("video_segments", "publish_attempts")
