from alembic import context
from sqlalchemy import engine_from_config,pool,text
from app.db import Base
from app import models
from app.config import get_settings,sqlalchemy_database_url
config=context.config
target_metadata=Base.metadata


def ensure_version_table_capacity(connection):
    """Prevent old VARCHAR(32) Alembic tables from blocking long revisions."""
    connection.execute(text("""
        CREATE TABLE IF NOT EXISTS alembic_version (
            version_num VARCHAR(255) NOT NULL PRIMARY KEY
        )
    """))
    if connection.dialect.name == "postgresql":
        connection.execute(text(
            "ALTER TABLE alembic_version ALTER COLUMN version_num TYPE VARCHAR(255)"
        ))


def run_migrations_offline():
 context.configure(url=sqlalchemy_database_url(get_settings().database_url),target_metadata=target_metadata,literal_binds=True,compare_type=True)
 with context.begin_transaction(): context.run_migrations()
def run_migrations_online():
 connectable=engine_from_config({"sqlalchemy.url":sqlalchemy_database_url(get_settings().database_url)},prefix="sqlalchemy.",poolclass=pool.NullPool)
 with connectable.connect() as c:
  ensure_version_table_capacity(c)
  context.configure(connection=c,target_metadata=target_metadata,compare_type=True)
  with context.begin_transaction(): context.run_migrations()
run_migrations_offline() if context.is_offline_mode() else run_migrations_online()
