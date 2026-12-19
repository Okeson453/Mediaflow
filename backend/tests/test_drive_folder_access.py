from app.models import VideoJob
from app.schemas import JobOut


def job_with_folder(**values):
    defaults = dict(
        id="job-1",
        user_id="user-1",
        source_url="https://www.facebook.com/watch/?v=1",
        source_key="source-hash",
        status="awaiting_approval",
        progress=85,
        stage="segments_ready",
        drive_verified=True,
        visibility="private",
        publishing_mode="manual",
        clipping_enabled=True,
        clip_target_minutes=20,
        publish_interval_minutes=360,
        archived=False,
        created_at="2026-01-01T00:00:00Z",
    )
    defaults.update(values)
    return VideoJob(**defaults)


def test_job_api_links_directly_to_clip_folder_when_available():
    job = job_with_folder(drive_folder_id="source-folder", drive_videos_folder_id="clips-folder")
    response = JobOut.model_validate(job)
    assert response.drive_folder_url == "https://drive.google.com/drive/folders/clips-folder"
    assert "drive_folder_url" in response.model_dump()


def test_job_api_falls_back_to_source_folder_until_clips_subfolder_exists():
    job = job_with_folder(drive_folder_id="source-folder")
    response = JobOut.model_validate(job)
    assert response.drive_folder_url == "https://drive.google.com/drive/folders/source-folder"


def test_job_without_a_drive_folder_has_no_drive_link():
    response = JobOut.model_validate(job_with_folder())
    assert response.drive_folder_url is None
