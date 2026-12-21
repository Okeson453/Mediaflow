import errno
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from app.config import Settings
from app.publish_errors import classify_publish_failure

ROOT = Path(__file__).parents[1]


def _settings(**overrides):
    values = dict(app_env="development", app_secret_key="a" * 32, jwt_secret="b" * 32,
                  bootstrap_admin_password="dev-password", token_encryption_key="c" * 44)
    values.update(overrides)
    return Settings(**values)


def test_v121_celery_queue_isolation_visibility_and_expiring_beat():
    source = (ROOT / "app" / "celery_app.py").read_text()
    assert '"visibility_timeout": s.celery_visibility_timeout_seconds' in source
    assert '"app.tasks.process_job": {"queue": "media"}' in source
    for name in ("publish_segment_task", "verify_segment_processing_task", "dispatch_scheduled", "approve_job", "approve_segment"):
        assert f'"app.tasks.{name}": {{"queue": "publish"}}' in source
    assert '"options": {"expires": 25}' in source
    assert '"soft_time_limit": s.media_task_soft_limit_seconds' in source
    assert '"soft_time_limit": s.publish_task_soft_limit_seconds' in source


def test_quota_and_youtube_processing_defaults_are_reduced():
    settings = _settings()
    assert settings.youtube_upload_quota_units == 1750
    assert settings.youtube_processing_timeout_seconds == 30
    with pytest.raises(ValidationError):
        _settings(celery_visibility_timeout_seconds=3600)


def test_local_disk_errors_do_not_pause_global_publishing():
    disk_full = OSError(errno.ENOSPC, "No space left on device")
    assert classify_publish_failure(disk_full) == ("local", None)
    assert classify_publish_failure(OSError(errno.EDQUOT, "Disk quota exceeded")) == ("local", None)
    assert classify_publish_failure(OSError(errno.ENETUNREACH, "Network unreachable")) == ("network", 600)


def test_google_finalization_import_uses_correct_parent_package():
    source = (ROOT / "app" / "services" / "google.py").read_text()
    assert "from ..publish_errors import UploadUnconfirmed" in source
    assert "from .publish_errors import UploadUnconfirmed" not in source


def test_google_chunk_requests_enable_internal_retries_and_drive_resume_state():
    source = (ROOT / "app" / "services" / "google.py").read_text()
    assert source.count("next_chunk(num_retries=5)") >= 2
    assert "req.resumable_uri = resumable_uri" in source
    assert "on_resumable_progress(current_uri,current_progress)" in source
    assert "status_code in {404,410}" in source and "restarted_expired_session" in source
    assert "final_chunk_started" in source and "DriveUploadSessionExpired" in source and "on_resumable_progress(None, 0)" in source
    model = (ROOT / "app" / "models.py").read_text()
    migration = (ROOT / "alembic" / "versions" / "0006_drive_resumable_upload.py").read_text()
    assert "drive_resumable_uri" in model and "drive_resumable_progress" in model
    assert "metadata_review_required" in model and "metadata_review_required" in migration
    assert "add_column(\"video_segments\"" in migration


def test_deepseek_retry_fallback_is_deterministic_and_manual_review(monkeypatch):
    from app.services import deepseek
    monkeypatch.setattr(deepseek, "get_settings", lambda: SimpleNamespace(
        deepseek_api_key="test-key", deepseek_model="deepseek-flash", deepseek_base_url="https://example.test"))
    monkeypatch.setattr(deepseek.httpx, "post", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("offline")))
    monkeypatch.setattr(deepseek.time, "sleep", lambda *_: None)
    result = deepseek.generate_segment("https://www.facebook.com/watch?v=123", 2, 4, 1200, 2400,
                                       original_title="A source title", transcript_text="A transcript excerpt")
    assert result["title"].endswith("| Part 2")
    assert "transcript excerpt" in result["description"]
    assert result["_manual_review_required"] is True


def test_downloader_and_ffprobe_have_bounded_retries_timeouts_and_disk_checks():
    downloader = (ROOT / "app" / "services" / "downloader.py").read_text()
    segmenter = (ROOT / "app" / "services" / "segmenter.py").read_text()
    assert '"retries":10' in downloader and '"fragment_retries":10' in downloader
    assert '"socket_timeout":30' in downloader and '"ratelimit"' in downloader
    assert '"retry_sleep_functions"' in downloader and '"file_access_retries":5' in downloader
    assert "check_disk_reserve()" in downloader and "shutil.disk_usage" in downloader
    assert "timeout=45" in downloader and "timeout=45" in segmenter


def test_api_has_job_dns_and_sse_admission_limits():
    main = (ROOT / "app" / "main.py").read_text()
    assert "def submit(p:Submit" in main and "resolve_host_bounded(host, s.dns_timeout_seconds, _DNS_EXECUTOR)" in main and "await " not in main[main.index("def submit(p:Submit"):main.index('@app.get("/api/videos",')]
    assert "s.active_jobs_per_user" in main
    assert "s.sse_connections_per_user" in main
    assert "redis.eval(acquire_script" in main
    assert "cleanup.zrem(connection_key, connection_id)" in main


def test_worker_entrypoint_runs_two_consumers_in_one_shared_container():
    worker = (ROOT / "worker-entrypoint.sh").read_text()
    assert 'MEDIA_CONCURRENCY="${MEDIA_CONCURRENCY:-1}"' in worker
    assert 'PUBLISH_CONCURRENCY="${PUBLISH_CONCURRENCY:-2}"' in worker
    assert "--queues=media --concurrency=\"$MEDIA_CONCURRENCY\"" in worker
    assert "--queues=publish --concurrency=\"$PUBLISH_CONCURRENCY\"" in worker
    assert "--max-tasks-per-child=\"$MAX_TASKS_PER_CHILD\"" in worker
    assert "--max-memory-per-child=\"$MAX_MEMORY_PER_CHILD\"" in worker
    assert "wait -n" in worker and "trap cleanup INT TERM EXIT" in worker


def test_deployment_docs_describe_single_container_shared_volume_requirement():
    docs = (ROOT.parent / "deploy" / "railway-services.md").read_text()
    assert "same worker container" in docs
    assert "exact same shared filesystem" in docs
    assert "1,750-unit" in docs


def test_network_failures_are_counted_before_global_pause(monkeypatch):
    import sys
    import importlib
    class RedisPlaceholder:
        @staticmethod
        def from_url(*args, **kwargs): raise AssertionError("patched Redis client expected")
    monkeypatch.setitem(sys.modules, "redis", SimpleNamespace(Redis=RedisPlaceholder))
    publish_pause = importlib.import_module("app.publish_pause")
    class FakeRedis:
        def __init__(self): self.values = {}; self.closed = False
        def incr(self, key):
            self.values[key] = int(self.values.get(key, 0)) + 1
            return self.values[key]
        def expire(self, key, seconds): self.ttl = seconds
        def delete(self, *keys):
            for key in keys: self.values.pop(key, None)
        def close(self): self.closed = True
    fake = FakeRedis()
    monkeypatch.setattr(publish_pause, "_client", lambda: fake)
    assert publish_pause.record_network_publish_failure("user-a", threshold=3) is False
    assert publish_pause.record_network_publish_failure("user-a", threshold=3) is False
    assert publish_pause.record_network_publish_failure("user-a", threshold=3) is True
    publish_pause.clear_network_publish_failures("user-a")
    assert "mediaflow:youtube:network_failures:user:user-a" not in fake.values


def test_transient_network_failures_do_not_immediately_global_pause():
    tasks = (ROOT / "app" / "tasks.py").read_text()
    assert "sustained = record_network_publish_failure(job.user_id)" in tasks
    assert "Repeated YouTube transport failures" in tasks
    assert '"upload_retry"]' in tasks
    assert 'has_failed = any(s.processing_status == "processing_failed"' in tasks
    assert '"thumbnail_retry"} for s in all_segments)' in tasks


def test_jwt_signing_secret_meets_hs256_minimum():
    with pytest.raises(ValidationError):
        _settings(jwt_secret="b" * 31)
    assert _settings(jwt_secret="b" * 32).jwt_secret == "b" * 32


def test_analytics_websocket_uses_single_use_ticket_not_application_jwt():
    main = (ROOT / "app" / "main.py").read_text()
    frontend = (ROOT.parent / "frontend" / "src" / "App.tsx").read_text()
    assert '@app.post("/api/analytics/ws-ticket")' in main
    assert 'redis.set(key,u.id,nx=True,ex=30)' in main
    assert "redis.call('GET',KEYS[1])" in main and "redis.call('DEL',KEYS[1])" in main
    assert '@app.websocket("/api/analytics/ws")' in main
    assert 'websocket.query_params.get("token")' not in main
    assert "/api/analytics/ws-ticket" in frontend
    assert "/api/analytics/ws?ticket=" in frontend
    assert "/api/analytics/ws?token=" not in frontend


def test_google_oauth_callback_consumes_state_and_handles_denial_without_code():
    main = (ROOT / "app" / "main.py").read_text()
    start = main.index('@app.get("/api/integrations/google/callback")')
    end = main.index('@app.get("/api/videos/{jid}/segments"', start)
    callback = main[start:end]
    assert "code:str|None=None" in callback
    assert "error:str|None=None" in callback
    assert ".with_for_update()" in callback
    assert callback.index("db.delete(record)") < callback.index("flow.fetch_token(code=code)")
    assert 'if error:' in callback
    assert 'logger.warning("Google OAuth token exchange or persistence failed' in callback
    assert "exc_info=True" not in callback
    assert 'if conn and not token_data.get("refresh_token")' in callback


def test_google_status_verification_failure_binds_exception_before_logging():
    main = (ROOT / "app" / "main.py").read_text()
    start = main.index('@app.get("/api/integrations/google/status")')
    end = main.index('@app.get("/api/integrations/google/callback")', start)
    status = main[start:end]
    assert "except Exception as exc:" in status
    assert "type(exc).__name__" in status


def test_railway_api_command_disables_raw_url_access_logging():
    dockerfile = (ROOT / "Dockerfile.railway").read_text()
    docs = (ROOT.parent / "deploy" / "railway-services.md").read_text()
    assert "--no-access-log" in dockerfile
    assert "--no-access-log" in docs


def test_google_refresh_reloads_connection_under_row_lock():
    tasks = (ROOT / "app" / "tasks.py").read_text()
    start = tasks.index("def google_token(")
    end = tasks.index("\n\ndef create_or_get_drive_folder", start)
    refresh = tasks[start:end]
    assert ".with_for_update()" in refresh
    assert ".execution_options(populate_existing=True)" in refresh
    assert "credentials.refresh(google_token_request())" in refresh
    assert "db.rollback()" in refresh


def test_google_oauth_credentials_are_persisted_and_refreshed_per_service():
    main = (ROOT / "app" / "main.py").read_text()
    tasks = (ROOT / "app" / "tasks.py").read_text()
    migration = (ROOT / "alembic" / "versions" / "0011_google_oauth_isolation.py").read_text()
    assert 'OAuthConnection.provider==provider' in main
    assert 'provider="google:"+authorized_service' in main
    assert 'prompt="consent select_account"' in main
    assert 'include_granted_scopes="false"' in main
    assert 'OAuthConnection.provider == "google:"+service' in tasks
    assert "provider='google:drive' WHERE provider='google'" in migration
    assert "google_disabled:" in migration and "youtube" in migration
    assert 'service:str' in main[main.index('@app.get("/api/integrations/google/connect")'):main.index('@app.post("/api/integrations/google/{service}/disconnect")')]
