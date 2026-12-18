from sqlalchemy import text


def prepare_alembic_version_table(connection) -> None:
    """Ensure a wide Alembic version column and close its SQLAlchemy 2.x transaction.

    SQLAlchemy 2.x autobegins a transaction for the DDL below. Alembic then
    sees that transaction as already open and its migration transaction does
    not commit it. Commit this setup transaction before Alembic starts applying
    revisions, or the schema and alembic_version stamp can be rolled back when
    the connection closes.
    """
    connection.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS alembic_version (
                version_num VARCHAR(255) NOT NULL PRIMARY KEY
            )
            """
        )
    )
    if connection.dialect.name == "postgresql":
        connection.execute(
            text(
                "ALTER TABLE alembic_version "
                "ALTER COLUMN version_num TYPE VARCHAR(255)"
            )
        )
    connection.commit()
