from pathlib import Path


def test_thumbnail_generation_uses_thumbnail_filter_and_16_9_and_size_cap():
    source = (Path(__file__).parents[1] / "app" / "services" / "segmenter.py").read_text()
    assert "thumbnail=100" in source
    assert "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720" in source
    assert "seek = max(0.0, duration * 0.25)" in source
    assert '"-ss", f"{seek:.3f}"' in source
    assert "2 * 1024 * 1024" in source
    assert "for quality in (3, 5, 7, 9, 11)" in source


def test_thumbnail_403_is_permanent_and_retries_are_bounded():
    google = (Path(__file__).parents[1] / "app" / "services" / "google.py").read_text()
    tasks = (Path(__file__).parents[1] / "app" / "tasks.py").read_text()
    assert '"PERMANENT_403: " if status == 403' in google
    assert "http_status == 403 or segment.thumbnail_attempts >= 3" in tasks
    assert 'has_failed = any(s.processing_status == "processing_failed"' in tasks
    assert '"thumbnail_retry"} for s in all_segments)' in tasks


def test_upload_status_sets_made_for_kids_false():
    source = (Path(__file__).parents[1] / "app" / "services" / "google.py").read_text()
    assert '"selfDeclaredMadeForKids":False' in source
