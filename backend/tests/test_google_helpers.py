from pathlib import Path


def test_google_upload_contract_is_present():
    source = (Path(__file__).parents[1] / "app" / "services" / "google.py").read_text()
    assert "CHUNK=8*1024*1024" in source
    assert 'visibility not in {"public","unlisted","private"}' in source
    assert 'upload_status == "processed"' in source
    assert 'processing_status in {None,"succeeded"}' in source
    assert 'processing_status="verification_pending"' in source
    assert 'def youtube_processing_status' in source


def test_youtube_insert_uses_canonical_metadata_and_kids_declaration(monkeypatch, tmp_path):
    import sys, types
    discovery = types.ModuleType("googleapiclient.discovery")
    http = types.ModuleType("googleapiclient.http")
    oauth_credentials = types.ModuleType("google.oauth2.credentials")
    discovery.build = lambda *a, **k: None
    http.MediaFileUpload = lambda *a, **k: None
    class FakeCredentials:
        @staticmethod
        def from_authorized_user_info(*a, **k): return object()
    oauth_credentials.Credentials = FakeCredentials
    package = types.ModuleType("googleapiclient"); package.__path__ = []
    google_package = types.ModuleType("google"); google_package.__path__ = []
    oauth_package = types.ModuleType("google.oauth2"); oauth_package.__path__ = []
    monkeypatch.setitem(sys.modules, "googleapiclient", package)
    monkeypatch.setitem(sys.modules, "googleapiclient.discovery", discovery)
    monkeypatch.setitem(sys.modules, "googleapiclient.http", http)
    monkeypatch.setitem(sys.modules, "google", google_package)
    monkeypatch.setitem(sys.modules, "google.oauth2", oauth_package)
    monkeypatch.setitem(sys.modules, "google.oauth2.credentials", oauth_credentials)
    from app.services import google as google_service

    captured = {}

    class Media:
        def size(self): return 1

    class Request:
        resumable_progress = 0
        resumable_chunksize = 8 * 1024 * 1024
        resumable_uri = "session://test"
        resumable = Media()
        def next_chunk(self, num_retries=0):
            assert num_retries == 5
            return None, {"id": "abcdefghijk", "status": {"privacyStatus": "private"}}

    class Videos:
        def insert(self, **kwargs):
            captured.update(kwargs)
            return Request()
        def list(self, **kwargs):
            class ListRequest:
                def execute(self):
                    return {"items": [{"status": {"uploadStatus": "processed"},
                                      "processingDetails": {"processingStatus": "succeeded"}}]}
            return ListRequest()

    class YouTube:
        def videos(self): return Videos()

    monkeypatch.setattr(google_service, "build", lambda *a, **k: YouTube())
    monkeypatch.setattr(google_service, "google_api_http", lambda credentials: object())
    monkeypatch.setattr(google_service, "MediaFileUpload", lambda *a, **k: object())
    class Settings:
        youtube_processing_timeout_seconds = 1
        youtube_processing_poll_seconds = 1
    monkeypatch.setattr("app.config.get_settings", lambda: Settings())

    media = tmp_path / "clip.mp4"
    media.write_bytes(b"x")
    result = google_service.youtube_upload({"token": "x"}, str(media), {
        "title": "Title | Part 9", "description": "Body " + "x" * 6000,
        "hashtags": ["Faith", "Bible study"], "tags": ["Bible study"] * 30,
        "category_id": "Education", "segment_number": 1, "total_segments": 2,
    }, "private")
    body = captured["body"]
    assert body["snippet"]["title"] == "Title | Part 1"
    assert body["snippet"]["categoryId"] == "22"
    assert body["snippet"]["description"].endswith("#Faith #BibleStudy")
    assert body["snippet"]["description"].count("#Faith") == 1
    assert len(body["snippet"]["description"].encode()) <= 4900
    assert body["status"] == {"privacyStatus": "private", "selfDeclaredMadeForKids": False}
    assert result["id"] == "abcdefghijk"


def test_google_connection_verification_checks_drive_and_youtube_independently(monkeypatch):
    from app.services import google as google_service

    class Request:
        def __init__(self, result): self.result = result
        def execute(self): return self.result

    class DriveFiles:
        def list(self, **kwargs):
            assert kwargs == {"pageSize": 1, "fields": "files(id)"}
            return Request({"files": []})

    class Drive:
        def files(self): return DriveFiles()

    class Channels:
        def list(self, **kwargs):
            assert kwargs == {"part": "id", "mine": True, "maxResults": 1}
            return Request({"items": [{"id": "channel-id"}]})

    class YouTube:
        def channels(self): return Channels()

    monkeypatch.setattr(google_service, "_google_service", lambda name, token: Drive() if name == "drive" else YouTube())
    result = google_service.verify_google_services({"access_token": "not-printed"})
    assert result["drive_connected"] is True
    assert result["youtube_connected"] is True
    assert result["drive_error"] is None
    assert result["youtube_error"] is None


def test_google_connection_verification_does_not_claim_youtube_without_channel(monkeypatch):
    from app.services import google as google_service

    class Request:
        def execute(self): return {"items": []}

    class Service:
        def channels(self): return self
        def list(self, **kwargs): return Request()
        def files(self): return self

    monkeypatch.setattr(google_service, "_google_service", lambda name, token: Service())
    result = google_service.verify_google_services({"access_token": "not-printed"})
    assert result["youtube_connected"] is False
    assert result["youtube_error"] == "No YouTube channel is available for this Google account."


def test_google_service_verification_never_touches_unrequested_provider(monkeypatch):
    from app.services import google as google_service
    calls=[]
    class Request:
        def execute(self): return {"items":[{"id":"channel"}]}
    class Service:
        def channels(self): return self
        def list(self, **kwargs): return Request()
    def build(name, token):
        calls.append(name)
        return Service()
    monkeypatch.setattr(google_service, "_google_service", build)
    result=google_service.verify_google_services({"token":"youtube-only"}, services={"youtube"})
    assert calls == ["youtube"]
    assert result["youtube_connected"] is True
    assert result["drive_connected"] is False
