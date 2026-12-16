"""Preserve original URL and backfill canonical Facebook video keys."""
import hashlib
import re
from urllib.parse import urlparse,parse_qs
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
revision="0009_source_url_retention"
down_revision="0008_publish_attempts"
branch_labels=None
depends_on=None
def _canonical(raw):
    p=urlparse(raw or ""); host=(p.hostname or "").lower(); path=p.path.rstrip("/") or "/"
    video_id=None
    if host.endswith("facebook.com"):
        if path.lower()=="/watch":
            values=parse_qs(p.query).get("v",[]); video_id=values[0] if values else None
        else:
            parts=[x for x in path.split("/") if x]
            for marker in ("videos","video","reel"):
                lowered=[x.lower() for x in parts]
                if marker in lowered:
                    idx=lowered.index(marker)
                    if idx+1<len(parts) and re.fullmatch(r"[A-Za-z0-9]+",parts[idx+1]): video_id=parts[idx+1]
                    break
    if video_id: return f"https://www.facebook.com/watch/?v={video_id}"
    if host=="fb.watch": return f"https://fb.watch/{path.strip('/').split('/')[0]}/"
    return raw
def upgrade():
    bind=op.get_bind(); cols={c["name"] for c in inspect(bind).get_columns("video_jobs")}
    if "submitted_source_url" not in cols: op.add_column("video_jobs",sa.Column("submitted_source_url",sa.Text(),nullable=True))
    rows=bind.execute(sa.text("SELECT id, source_url, submitted_source_url FROM video_jobs")).mappings().all()
    for row in rows:
        original=row["submitted_source_url"] or row["source_url"]
        canonical=_canonical(row["source_url"])
        bind.execute(sa.text("UPDATE video_jobs SET submitted_source_url=:original, source_url=:canonical, source_key=:key WHERE id=:id"),
            {"original":original,"canonical":canonical,"key":hashlib.sha256(canonical.encode()).hexdigest(),"id":row["id"]})
def downgrade():
    op.drop_column("video_jobs","submitted_source_url")
