from pathlib import Path

import pytest
from pydantic import ValidationError

from app.schemas import JobOut, WorkflowDefaults

ROOT = Path(__file__).parents[1]
MAIN = (ROOT / "app" / "main.py").read_text()


def test_workflow_defaults_match_supported_workflow_options():
    defaults = WorkflowDefaults()
    assert defaults.model_dump() == {
        "publishing_mode": "manual",
        "visibility": "public",
        "clipping_enabled": True,
        "parts": 2,
        "publish_interval_minutes": 360,
    }
    customized = WorkflowDefaults(
        publishing_mode="automatic",
        visibility="unlisted",
        clipping_enabled=False,
        parts=50,
        publish_interval_minutes=360,
    )
    assert customized.parts == 50
    assert customized.visibility == "unlisted"


def test_workflow_defaults_reject_unsupported_visibility_clip_count_and_cadence():
    with pytest.raises(ValidationError):
        WorkflowDefaults(visibility="friends")
    with pytest.raises(ValidationError):
        WorkflowDefaults(parts=51)
    with pytest.raises(ValidationError):
        WorkflowDefaults(publish_interval_minutes=30)


def test_authenticated_defaults_routes_use_existing_persistent_app_settings():
    assert '@app.get("/api/settings/workflow-defaults"' in MAIN
    assert '@app.put("/api/settings/workflow-defaults"' in MAIN
    assert 'db.get(AppSetting,"workflow_defaults")' in MAIN
    assert "Depends(current_user)" in MAIN[MAIN.index('@app.get("/api/settings/workflow-defaults"'):MAIN.index('@app.post("/api/videos"')]


def test_video_job_api_exposes_visibility_and_clipping_configuration():
    assert {"visibility", "publishing_mode", "clipping_enabled", "clip_parts"}.issubset(JobOut.model_fields)
    assert '@app.patch("/api/videos/{jid}/clipping"' in MAIN
    assert "job.clipping_enabled=p.enabled" in MAIN
    assert "job.clip_parts=p.parts" in MAIN
