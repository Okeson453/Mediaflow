from pathlib import Path


def test_original_archive_migration_is_additive():
    migration = Path(__file__).parents[1] / "alembic" / "versions" / "0003_original_drive_archive.py"
    source = migration.read_text()
    assert 'revision = "0003_original_drive_archive"' in source
    assert 'down_revision = "0002_video_segments"' in source
    assert 'drive_original_file_id' in source
    assert 'drive_original_verified' in source


def test_thumbnail_attempts_migration_is_additive_and_idempotent():
    migration = Path(__file__).parents[1] / "alembic" / "versions" / "0007_thumbnail_attempts.py"
    source = migration.read_text()
    assert 'revision = "0007_thumbnail_attempts"' in source
    assert 'down_revision = "0006_drive_resumable_upload"' in source
    assert 'if "thumbnail_attempts" not in existing' in source
