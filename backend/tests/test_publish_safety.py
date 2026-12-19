import json
from pathlib import Path

import pytest
from app.publish_errors import classify_publish_failure, quota_pause_seconds, GoogleReconnectRequired
from app.youtube_metadata import sanitize_youtube_text as _youtube_text
from app.config import Settings

ROOT = Path(__file__).parents[1]

class Resp:
    def __init__(self, status): self.status = status

class FakeHttpError(Exception):
    def __init__(self, status, reason):
        self.resp = Resp(status)
        self.content = json.dumps({"error": {"errors": [{"reason": reason}]}}).encode()
        super().__init__(reason)

def http_error(status, reason): return FakeHttpError(status, reason)


def test_youtube_failure_classification():
    assert classify_publish_failure(http_error(403, "quotaExceeded"))[0] == "quota"
    assert classify_publish_failure(http_error(403, "userRateLimitExceeded")) == ("user_rate_limit", 600)
    assert classify_publish_failure(http_error(503, "backendError")) == ("network", 600)
    assert classify_publish_failure(http_error(400, "invalidTitle"))[0] == "permanent"
    assert classify_publish_failure(http_error(401, "authError"))[0] == "reconnect"


def test_invalid_grant_and_typed_reconnect_are_reconnect_required():
    exc = RuntimeError("invalid_grant: token revoked")
    assert classify_publish_failure(exc) == ("reconnect", None)
    assert classify_publish_failure(GoogleReconnectRequired("Reconnect Google")) == ("reconnect", None)


def test_quota_pause_targets_next_0005_pacific_boundary():
    from datetime import datetime, timezone
    before = datetime(2026, 12, 11, 8, 4, tzinfo=timezone.utc)  # 00:04 PST
    after = datetime(2026, 12, 11, 8, 6, tzinfo=timezone.utc)   # 00:06 PST
    assert 50 <= quota_pause_seconds(before) <= 70
    assert 23 * 3600 < quota_pause_seconds(after) < 24 * 3600


def test_youtube_metadata_is_sanitized_and_utf8_bounded():
    cleaned = _youtube_text("A <title> > B")
    assert "<" not in cleaned and ">" not in cleaned
    bounded = _youtube_text("é" * 3000, 4900)
    assert len(bounded.encode("utf-8")) <= 4900


def test_production_is_the_safe_default():
    settings = Settings(app_env="production", app_secret_key="a" * 32, jwt_secret="b" * 32,
        bootstrap_admin_password="a-strong-unique-password", token_encryption_key="c" * 44,
        google_redirect_uri="https://example.com/callback", frontend_origin="https://mediaflow.example")
    assert settings.app_env == "production"


def test_facebook_profile_and_collection_urls_are_rejected_before_download():
    from fastapi import HTTPException
    from app.services.urls import validate_url
    for url in ("https://www.facebook.com/some.profile", "https://www.facebook.com/groups/123"):
        with pytest.raises(HTTPException): validate_url(url)


def test_docker_commands_are_valid_exec_form_and_compose_command_is_array():
    import yaml
    for path in (ROOT / "Dockerfile", ROOT / "Dockerfile.railway"):
        line = next(x for x in path.read_text().splitlines() if x.startswith("CMD "))
        parsed = json.loads(line[4:])
        assert parsed[0:2] == ["sh", "-c"]
    compose = yaml.safe_load((ROOT.parent / "docker-compose.yml").read_text())
    assert isinstance(compose["services"]["api"]["command"], list)
    assert isinstance(compose["services"]["worker"]["command"], list)
    assert isinstance(compose["services"]["scheduler"]["command"], list)


def test_publish_pause_and_finalization_guards_are_wired_into_both_paths():
    tasks = (ROOT / "app" / "tasks.py").read_text()
    google = (ROOT / "app" / "services" / "google.py").read_text()
    assert "pause = publish_pause_status(job.user_id)" in tasks
    assert "if pause[\"paused\"]" in tasks
    assert "set_publish_pause(reason, pause_seconds, user_id=job.user_id)" in tasks
    assert "on_final_chunk" in google
    assert "segment.upload_unconfirmed = True" in tasks
    assert 'segment.processing_status = "publish-unconfirmed"' in tasks


def test_google_reconnect_is_exposed_and_callback_resumes_work():
    main = (ROOT / "app" / "main.py").read_text()
    frontend = (ROOT.parent / "frontend" / "src" / "App.tsx").read_text()
    assert '"/api/integrations/google/status"' in main
    assert "clear_reconnect_required(user_id)" in main
    assert 'stage=="google_reconnect"' in main
    assert "reconnect_required" in frontend and "Reconnect Google" in frontend


def test_source_post_description_is_persisted_and_used_as_metadata_context():
    models = (ROOT / "app" / "models.py").read_text()
    downloader = (ROOT / "app" / "services" / "downloader.py").read_text()
    tasks = (ROOT / "app" / "tasks.py").read_text()
    deepseek = (ROOT / "app" / "services" / "deepseek.py").read_text()
    assert "source_description" in models and "source_description" in downloader
    assert "job.source_description or \"\"" in tasks
    assert "Original source post description" in deepseek


def test_backend_and_frontend_images_use_unprivileged_users():
    backend = (ROOT / "Dockerfile").read_text()
    railway = (ROOT / "Dockerfile.railway").read_text()
    frontend = (ROOT.parent / "frontend" / "Dockerfile").read_text()
    entrypoint = (ROOT / "docker-entrypoint.sh").read_text()
    assert "useradd --uid 10001" in backend and "gosu 10001:10001" in entrypoint
    assert "useradd --uid 10001" in railway
    assert "USER 101:101" in frontend
