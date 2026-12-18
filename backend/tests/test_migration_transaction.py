from types import SimpleNamespace

from app.migration_utils import prepare_alembic_version_table


class RecordingConnection:
    def __init__(self):
        self.dialect = SimpleNamespace(name="sqlite")
        self.statements = []
        self.committed = False

    def execute(self, statement):
        self.statements.append(str(statement))

    def commit(self):
        self.committed = True


def test_alembic_version_table_preflight_commits_implicit_transaction():
    connection = RecordingConnection()

    prepare_alembic_version_table(connection)

    assert len(connection.statements) == 1
    assert "CREATE TABLE IF NOT EXISTS alembic_version" in connection.statements[0]
    assert connection.committed
