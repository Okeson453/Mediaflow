from pathlib import Path
from datetime import datetime, timezone

from app.schemas import CalendarItemOut


ROOT = Path(__file__).parents[1]
MAIN = (ROOT / "app" / "main.py").read_text()


def test_calendar_response_shape_accepts_timezone_aware_item():
    item = CalendarItemOut(
        segment_id="segment-1", job_id="job-1", segment_number=1, total_segments=2,
        title="Launch clip", source_title="Source", source_url="https://example.com/video",
        processing_status="scheduled", scheduled_at=datetime(2026, 12, 20, 12, tzinfo=timezone.utc),
        duration=45.5, drive_verified=True,
    )
    assert item.scheduled_at.tzinfo is not None
    assert item.model_dump()["segment_id"] == "segment-1"


def test_calendar_route_filters_by_owner_window_and_scheduled_states():
    assert '@app.get("/api/calendar"' in MAIN
    assert "VideoJob.user_id==u.id" in MAIN
    assert "VideoSegment.scheduled_at>=window_start" in MAIN
    assert "VideoSegment.scheduled_at<=window_end" in MAIN
    assert 'VideoSegment.processing_status.in_(["scheduled"' in MAIN


def test_calendar_normalizes_timezone_and_exposes_mutations():
    assert "window_start.astimezone(timezone.utc)" in MAIN
    assert "window_end.astimezone(timezone.utc)" in MAIN
    assert '@app.patch("/api/calendar/{sid}")' in MAIN
    assert '@app.delete("/api/calendar/{sid}")' in MAIN
    assert "VideoJob.user_id==u.id" in MAIN[MAIN.index('@app.patch("/api/calendar/{sid}")'):]
