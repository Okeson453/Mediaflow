from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).parents[1]

def test_submit_is_sync_and_dns_precedes_user_row_lock():
    source = (ROOT / "app" / "main.py").read_text()
    block = source[source.index("def submit(p:Submit"):source.index('@app.get("/api/videos",')]
    assert "def submit(" in block and "async def submit" not in block
    assert "_resolve_host_bounded(host)" in block
    assert "resolve_host_bounded(host, s.dns_timeout_seconds, _DNS_EXECUTOR)" in source
    assert "_resolve_host_bounded(host)" in block
    assert "_DNS_EXECUTOR = ThreadPoolExecutor(max_workers=8" in source

def test_postgres_sessions_have_bounded_lock_and_statement_timeouts():
    source = (ROOT / "app" / "db.py").read_text()
    assert "lock_timeout=5000" in source and "statement_timeout=60000" in source

def test_environment_template_restores_readme_setup_file():
    assert (ROOT.parent / ".env.example").is_file()
    readme = (ROOT.parent / "README.md").read_text()
    assert ".env.example" in readme

def test_publish_attempts_are_persisted_and_network_retries_stop_after_eight():
    model = (ROOT / "app" / "models.py").read_text()
    task = (ROOT / "app" / "tasks.py").read_text()
    migration = (ROOT / "alembic" / "versions" / "0008_publish_attempts.py").read_text()
    assert "publish_attempts" in model and "publish_attempts" in migration
    assert "int(segment.publish_attempts or 0) >= 8" in task and "segment.scheduled_at = None" in task

def test_thumbnail_seeks_to_quarter_duration_and_pads_to_16_9():
    source = (ROOT / "app" / "services" / "segmenter.py").read_text()
    assert "seek = max(0.0, duration * 0.25)" in source
    assert '"-ss", f"{seek:.3f}"' in source
    assert "force_original_aspect_ratio=decrease,pad=1280:720" in source

def test_publish_limits_fit_under_visibility_timeout():
    from app.config import Settings
    settings = Settings(app_env="development", app_secret_key="a"*32, jwt_secret="b"*32,
        bootstrap_admin_password="dev-password", token_encryption_key="c"*44)
    assert settings.publish_task_soft_limit_seconds == 3600
    assert settings.publish_task_hard_limit_seconds == 3900
    assert settings.publish_task_hard_limit_seconds < settings.celery_visibility_timeout_seconds

def test_hashtag_normalization_preserves_ranked_number_and_title_cases_words():
    from app.youtube_metadata import normalize_youtube_metadata
    result = normalize_youtube_metadata({"title":"Talk", "description":"Ranked #1 sermon and #BibleStudy",
        "hashtags":["Bible study"]}, append_hashtags=True)
    assert "Ranked #1 sermon" in result["description"]
    assert result["hashtags"] == ["BibleStudy"]
    assert result["description"].endswith("#BibleStudy")

def test_drive_final_chunk_expiry_clears_persisted_stale_session():
    source = (ROOT / "app" / "services" / "google.py").read_text()
    assert "on_resumable_progress(None, 0)" in source
    assert "DriveUploadSessionExpired" in source

def test_deepseek_terminal_failure_is_logged():
    source = (ROOT / "app" / "services" / "deepseek.py").read_text()
    assert "logger.error(\"DeepSeek metadata request failed" in source
    assert "logger.error(\"DeepSeek transcript-only metadata retry failed" in source



def test_dns_resolver_enforces_timeout_and_cancels_pending_lookup():
    from concurrent.futures import TimeoutError
    from fastapi import HTTPException
    from app.services.urls import resolve_host_bounded
    class PendingFuture:
        cancelled = False
        def result(self, timeout=None):
            assert timeout == 0.01
            raise TimeoutError()
        def cancel(self):
            self.cancelled = True
    class FakeExecutor:
        future = PendingFuture()
        def submit(self, fn, host):
            assert host == "www.facebook.com"
            return self.future
    executor = FakeExecutor()
    try:
        resolve_host_bounded("www.facebook.com", 0.01, executor)
        assert False, "Expected timeout"
    except HTTPException as exc:
        assert exc.status_code == 504
        assert executor.future.cancelled
