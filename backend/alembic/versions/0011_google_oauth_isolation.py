"""Split legacy combined Google OAuth grants into service-specific credentials."""
from alembic import op
import sqlalchemy as sa

revision = "0011_google_oauth_isolation"
down_revision = "0010_clip_parts"
branch_labels = None
depends_on = None

def upgrade():
    bind = op.get_bind()
    # Keep the existing combined token as Drive; YouTube must be authorized separately.
    bind.execute(sa.text("UPDATE oauth_connections SET provider='google:drive' WHERE provider='google'"))
    rows = bind.execute(sa.text("SELECT user_id FROM oauth_connections WHERE provider='google:drive'")).fetchall()
    for row in rows:
        key = "google_disabled:" + row[0] + ":youtube"
        exists = bind.execute(sa.text("SELECT key FROM app_settings WHERE key=:key"), {"key": key}).first()
        if exists:
            bind.execute(sa.text("UPDATE app_settings SET value='true' WHERE key=:key"), {"key": key})
        else:
            bind.execute(sa.text("INSERT INTO app_settings (key,value) VALUES (:key,'true')"), {"key": key})

def downgrade():
    # Never merge independent OAuth credentials automatically on rollback.
    pass
