from pathlib import Path


ROOT = Path(__file__).parents[1]


def test_original_source_is_not_uploaded_to_google_drive_by_default():
    tasks = (ROOT / "app" / "tasks.py").read_text()
    assert 'drive_upload_file(token, job.media_path' not in tasks
    assert "drive_original_verified" not in tasks
    assert 'drive_upload_file(token, segment.file_path' in tasks


def test_individual_segment_rejection_route_exists():
    main = (ROOT / "app" / "main.py").read_text()
    assert '"/api/videos/{jid}/segments/{sid}/reject"' in main
    assert 'segment.processing_status = "rejected"' in main


def test_cleanup_waits_for_segment_archive_and_terminal_workflow():
    tasks = (ROOT / "app" / "tasks.py").read_text()
    assert 's.drive_verified and s.drive_file_id and s.metadata_drive_file_id' in tasks
    assert 'settings.original_retention_hours' in tasks
    assert 'db.delete(job)' in tasks
    assert 'completed_job_purged' in tasks


def test_drive_artifact_uploads_use_idempotency_keys():
    google = (ROOT / "app" / "services" / "google.py").read_text()
    assert "appProperties" in google
    assert "idempotency_key" in google
    tasks = (ROOT / "app" / "tasks.py").read_text()
    assert 'f"segment:{segment.id}:video"' in tasks
    assert 'f"segment:{segment.id}:thumbnail"' in tasks
    assert 'f"segment:{segment.id}:metadata"' in tasks


def test_automatic_dispatch_blocks_later_parts_until_earlier_parts_finish():
    tasks = (ROOT / "app" / "tasks.py").read_text()
    assert "earlier_pending" in tasks
    assert 'notin_(["published", "rejected"])' in tasks


def test_segment_retry_reuses_validated_artifacts_and_existing_source():
    tasks = (ROOT / "app" / "tasks.py").read_text()
    main = (ROOT / "app" / "main.py").read_text()
    assert "artifact_valid" in tasks
    assert '"reuses_validated_segments":True' in main


def test_youtube_upload_session_uri_and_byte_progress_are_persisted():
    google = (ROOT / "app" / "services" / "google.py").read_text()
    tasks = (ROOT / "app" / "tasks.py").read_text()
    models = (ROOT / "app" / "models.py").read_text()
    assert "req.resumable_uri = resumable_uri" in google
    assert "req.resumable_progress = int(resumable_progress or 0)" in google
    assert "req._in_error_state = True" in google
    assert "youtube_resumable_progress" in tasks and "youtube_resumable_progress" in models
    assert "encrypt(uri)" in tasks and "decrypt(segment.youtube_resumable_uri)" in tasks
    assert "@segment_execution_lock" in tasks


def test_disabling_clipping_pauses_before_any_download_or_archive():
    tasks = (ROOT / "app" / "tasks.py").read_text()
    main = (ROOT / "app" / "main.py").read_text()
    assert 'job.status = Status.paused' in tasks
    assert '"/api/videos/{jid}/clipping"' in main
    assert 'process_job.delay(job.id)' in main


def test_thumbnail_retry_never_reuploads_an_existing_youtube_video():
    main = (ROOT / "app" / "main.py").read_text()
    tasks = (ROOT / "app" / "tasks.py").read_text()
    assert 'segment.processing_status=="thumbnail_retry" and segment.youtube_video_id' in main
    assert 'verify_segment_processing_task.delay(segment.id)' in main
    assert 'if segment.youtube_video_id:' in tasks
    assert 'segment.processing_status = "youtube_processing"' in tasks


def test_individual_approval_uses_ordered_dispatch_and_failed_parts_can_be_skipped():
    tasks = (ROOT / "app" / "tasks.py").read_text()
    main = (ROOT / "app" / "main.py").read_text()
    assert "dispatch_scheduled.delay()" in tasks
    assert '"upload_retry", "thumbnail_retry", "processing_failed"' in main
    assert "@segment_execution_lock" in tasks


def test_worker_locks_renew_and_expire_for_fast_redelivery_recovery():
    tasks = (ROOT / "app" / "tasks.py").read_text()
    assert "timeout=120" in tasks
    assert "lock.extend(120, replace_ttl=True)" in tasks
    assert "raise task.retry(countdown=60)" in tasks
    assert "mediaflow:job:" in tasks and "mediaflow:segment:" in tasks


def test_publish_interval_is_measured_from_previous_successful_publish():
    tasks = (ROOT / "app" / "tasks.py").read_text()
    assert "previous_publish" in tasks
    assert "earliest_allowed = previous_publish + timedelta(minutes=FORCED_PUBLISH_INTERVAL_MINUTES)" in tasks


def test_login_has_shared_redis_rate_limit_and_health_checks_dependencies():
    main = (ROOT / "app" / "main.py").read_text()
    assert "mediaflow:login:" in main
    assert "s.login_rate_limit_attempts" in main
    assert 'raise HTTPException(429' in main
    assert 'db.execute(text("SELECT 1"))' in main
    assert 'client.ping()' in main


def test_event_stream_batches_segments_and_checks_client_disconnect():
    main = (ROOT / "app" / "main.py").read_text()
    assert "await request.is_disconnected()" in main
    assert "VideoSegment.job_id.in_(ids)" in main
    assert "s.events_poll_seconds" in main


def test_job_level_legacy_metadata_and_schedule_routes_are_removed():
    main = (ROOT / "app" / "main.py").read_text()
    assert '"/api/videos/{jid}/metadata"' not in main
    assert '"/api/videos/{jid}/schedule"' not in main


def test_download_size_limit_is_enforced_during_transfer():
    downloader = (ROOT / "app" / "services" / "downloader.py").read_text()
    assert '"progress_hooks":[enforce_download_limit]' in downloader
    assert 'downloaded_bytes' in downloader
    assert 'MAX_DOWNLOAD_BYTES' in downloader


def test_drive_folder_query_escapes_backslashes_before_quotes():
    google = (ROOT / "app" / "services" / "google.py").read_text()
    line = next(line for line in google.splitlines() if "safe_name=name.replace" in line)
    assert line.count(".replace(") == 2
    assert line.index("name.replace") < line.index(".replace", line.index("name.replace") + 1)


def test_youtube_upload_quota_is_reserved_globally_and_waits_for_reset():
    tasks = (ROOT / "app" / "tasks.py").read_text()
    assert "reserve_youtube_upload_quota" in tasks
    assert "mediaflow:youtube-quota:" in tasks
    assert 'segment.processing_status = "quota_wait"' in tasks
    assert 'VideoSegment.processing_status.in_(["quota_wait", "reconnect_wait", "upload_retry"])' in tasks
    assert 'segment.processing_status in {"scheduled", "quota_wait", "reconnect_wait", "upload_retry"}' in tasks


def test_youtube_effective_visibility_is_checked_after_insert():
    google = (ROOT / "app" / "services" / "google.py").read_text()
    tasks = (ROOT / "app" / "tasks.py").read_text()
    assert "effective_visibility" in google
    assert "effective_visibility != job.visibility" in tasks


def test_download_limit_sums_parallel_audio_and_video_formats():
    downloader = (ROOT / "app" / "services" / "downloader.py").read_text()
    assert "in_flight_bytes" in downloader
    assert "sum(in_flight_bytes.values())" in downloader

def test_redis_lease_heartbeat_retries_transient_errors_before_declaring_loss():
    tasks = (ROOT / "app" / "tasks.py").read_text()
    assert "last_successful_renewal" in tasks
    assert "time.monotonic() - last_successful_renewal >= 90" in tasks


def test_youtube_quota_window_uses_pacific_midnight_and_dst():
    from datetime import datetime, timezone
    from app.youtube_quota import youtube_quota_window

    # Pacific quota-day safety reset is 00:05; spring DST day is 23h05m.
    spring_midnight = datetime(2026, 3, 8, 8, 0, tzinfo=timezone.utc)
    date_key, seconds = youtube_quota_window(spring_midnight)
    assert date_key == "2026-03-08"
    assert 23 * 3600 + 4 * 60 < seconds < 23 * 3600 + 6 * 60

    # Autumn DST day is 25h05m.
    fall_midnight = datetime(2026, 11, 1, 7, 0, tzinfo=timezone.utc)
    date_key, seconds = youtube_quota_window(fall_midnight)
    assert date_key == "2026-11-01"
    assert 25 * 3600 + 4 * 60 < seconds < 25 * 3600 + 6 * 60


def test_railway_healthcheck_is_not_shared_by_worker_and_scheduler():
    railway = (ROOT.parent / "railway.toml").read_text()
    services = (ROOT.parent / "deploy" / "railway-services.md").read_text()
    assert "healthcheckPath" not in railway
    assert "API service only" in services
    assert "Do not configure an HTTP healthcheck for Worker or Scheduler" in services


def test_api_uses_named_edge_ip_header_and_google_callback_redirects_to_frontend():
    main = (ROOT / "app" / "main.py").read_text()
    dockerfile = (ROOT / "Dockerfile.railway").read_text()
    assert "RedirectResponse(url=s.frontend_origin" in main
    assert "s.client_ip_header" in main
    assert "--proxy-headers" not in dockerfile
    assert "--forwarded-allow-ips" not in dockerfile
    assert 'ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]' in dockerfile


def test_deepseek_vision_failure_retries_transcript_only(monkeypatch):
    import json
    import httpx
    from app.services import deepseek

    class Settings:
        deepseek_api_key = "test-key"
        deepseek_model = "deepseek-flash"
        deepseek_base_url = "https://api.deepseek.com"

    monkeypatch.setattr(deepseek, "get_settings", lambda: Settings())
    calls = []

    class Response:
        def __init__(self, payload): self.payload = payload
        def raise_for_status(self): return None
        def json(self): return {"choices": [{"message": {"content": json.dumps(self.payload)}}]}

    def fake_post(url, **kwargs):
        content = kwargs["json"]["messages"][1]["content"]
        calls.append(content)
        if isinstance(content, list):
            raise httpx.HTTPStatusError("vision unsupported", request=None, response=None)
        return Response({"title": "Transcript title", "description": "Based on transcript", "hashtags": [], "tags": []})

    monkeypatch.setattr(deepseek.httpx, "post", fake_post)
    result = deepseek.generate_segment("https://facebook.com/video", 1, 1, 0, 1200,
        transcript_text="A speaker describes a cooking lesson.", preview_images=[b"jpeg"])
    assert len(calls) == 2
    assert isinstance(calls[0], list)
    assert isinstance(calls[1], str)
    assert "No sampled visual frames are attached" in calls[1]
    assert result["title"] == "Transcript title"
