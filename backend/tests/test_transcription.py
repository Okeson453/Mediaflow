import json
from pathlib import Path
from app.services.transcription import transcribe_source, transcript_for_range


def test_transcript_for_range_uses_only_overlapping_timestamps():
    rows = [
        {"start": 0.0, "end": 5.0, "text": "opening"},
        {"start": 9.0, "end": 12.0, "text": "part two discussion"},
        {"start": 20.0, "end": 25.0, "text": "closing"},
    ]
    result = transcript_for_range(rows, 10.0, 18.0)
    assert "part two discussion" in result
    assert "opening" not in result and "closing" not in result
    assert "[10.0s]" in result


def test_transcript_cache_is_reused_without_loading_whisper(tmp_path: Path):
    cache = tmp_path / "transcript.json"
    expected = [{"start": 1.0, "end": 2.0, "text": "cached words"}]
    cache.write_text(json.dumps({"language": "en", "segments": expected}))
    assert transcribe_source(tmp_path / "source.mp4", cache) == expected


def test_deepseek_metadata_prompt_uses_segment_transcript_and_enforces_title_suffix(monkeypatch):
    import json
    from app.config import get_settings
    from app.services import deepseek

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("APP_SECRET_KEY", "012345678901234567890123456789")
    monkeypatch.setenv("JWT_SECRET", "abcdefghijklmnopqrstuvwxyz123456")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setenv("VISUAL_METADATA_ENABLED", "true")
    get_settings.cache_clear()
    captured = {}

    class Response:
        def raise_for_status(self):
            return None
        def json(self):
            return {"choices": [{"message": {"content": json.dumps({
                "title": "A very long topic title without part numbering " + ("x" * 120),
                "description": "Transcript-grounded description",
                "hashtags": ["media"], "tags": ["topic"], "category_id": "22",
                "thumbnail_text": "The key moment"
            })}}]}

    def fake_post(url, **kwargs):
        captured["payload"] = kwargs["json"]
        return Response()

    monkeypatch.setattr(deepseek.httpx, "post", fake_post)
    try:
        result = deepseek.generate_segment("https://facebook.com/video/1", 2, 4,
            1200, 2400, "Original", "[1210.0s] Speaker explains the key topic", [b"small-jpeg-frame"])
    finally:
        get_settings.cache_clear()

    assert len(result["title"]) <= 100
    assert result["title"].endswith("| Part 2")
    assert result["thumbnail_text"] == "The key moment"
    assert "#media" not in result["description"]
    assert result["hashtags"] == ["Media"]
    content = captured["payload"]["messages"][1]["content"]
    assert isinstance(content, list)
    prompt = content[0]["text"]
    assert "Speaker explains the key topic" in prompt
    assert any(part.get("type") == "image_url" for part in content[1:])
    assert captured["payload"]["thinking"] == {"type": "disabled"}


def test_deepseek_preserves_original_facebook_description(monkeypatch):
    import json
    from app.config import get_settings
    from app.services import deepseek

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("APP_SECRET_KEY", "012345678901234567890123456789")
    monkeypatch.setenv("JWT_SECRET", "abcdefghijklmnopqrstuvwxyz123456")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    get_settings.cache_clear()

    class Response:
        def raise_for_status(self):
            return None
        def json(self):
            return {"choices": [{"message": {"content": json.dumps({
                "title": "Generated title", "description": "Long AI rewrite that must not replace Facebook text.",
                "hashtags": ["generated"], "tags": ["topic"], "category_id": "22",
                "thumbnail_text": "Key moment"
            })}}]}

    monkeypatch.setattr(deepseek, "reserve_deepseek_budget", lambda settings: None)
    monkeypatch.setattr(deepseek.httpx, "post", lambda *args, **kwargs: Response())
    try:
        result = deepseek.generate_segment("https://facebook.com/video/1", 1, 1,
            0, 120, "Original", "Transcript", source_description="Original Facebook description.")
    finally:
        get_settings.cache_clear()

    assert result["description"] == "Original Facebook description."
    assert result["hashtags"] == []


def test_transcription_runs_locally_and_writes_timestamped_cache(monkeypatch, tmp_path: Path):
    import sys
    from types import SimpleNamespace

    class FakeModel:
        def __init__(self, model_name, device, compute_type, download_root=None):
            assert model_name == "base" and device == "cpu" and compute_type == "int8"
        def transcribe(self, source, **kwargs):
            assert kwargs["vad_filter"] is True
            rows = [SimpleNamespace(start=3.0, end=5.0, text="local speech")]
            return iter(rows), SimpleNamespace(language="en")

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=FakeModel))
    cache = tmp_path / "cached-transcript.json"
    result = transcribe_source(tmp_path / "input.mp4", cache)
    assert result == [{"start": 3.0, "end": 5.0, "text": "local speech"}]
    assert json.loads(cache.read_text())["language"] == "en"
