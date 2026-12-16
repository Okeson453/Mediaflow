"""Small Prometheus and JSON-logging surface for worker and API operations."""
import json
import logging
from datetime import datetime, timezone
from prometheus_client import Counter, generate_latest, CONTENT_TYPE_LATEST

job_state_transitions = Counter("mediaflow_job_state_transitions_total", "Persisted job state transitions", ["from_state", "to_state"])
upload_resume_count = Counter("mediaflow_upload_resume_total", "Resumable upload progress callbacks", ["provider"])
youtube_quota_reservations = Counter("mediaflow_youtube_quota_reservations_total", "YouTube upload quota reservations", ["result"])
drive_verification_failures = Counter("mediaflow_drive_verification_failures_total", "Drive verification failures")
lease_loss_retries = Counter("mediaflow_lease_loss_retries_total", "Retries after a worker execution lease was lost")
alert_events = Counter("mediaflow_alert_events_total", "Operational alert-worthy events", ["event"])

class JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {"timestamp": datetime.now(timezone.utc).isoformat(), "level": record.levelname,
                   "logger": record.name, "message": record.getMessage()}
        for key in ("event", "job_id", "segment_id", "provider", "status", "attempt"):
            value = getattr(record, key, None)
            if value is not None: payload[key] = value
        return json.dumps(payload, separators=(",", ":"), default=str)


def configure_json_logging():
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    if not any(isinstance(h, logging.StreamHandler) and getattr(getattr(h, "formatter", None), "__class__", None) is JsonFormatter for h in root.handlers):
        root.addHandler(handler)
    root.setLevel(logging.INFO)


def log_event(event, *, job_id=None, segment_id=None, level=logging.INFO, **fields):
    logging.getLogger("mediaflow").log(level, event, extra={"event": event, "job_id": job_id,
        "segment_id": segment_id, **fields})


def metrics_payload():
    return generate_latest(), CONTENT_TYPE_LATEST


_job_listener_installed = False

def install_job_transition_metrics():
    global _job_listener_installed
    if _job_listener_installed:
        return
    # Installed lazily to avoid coupling the metrics module to ORM import order.
    from sqlalchemy import event
    from sqlalchemy.orm.attributes import NO_VALUE
    from .models import VideoJob
    def on_status_change(target, value, oldvalue, initiator):
        if oldvalue is not NO_VALUE and oldvalue is not None and str(oldvalue) != str(value):
            before = getattr(oldvalue, "value", str(oldvalue))
            after = getattr(value, "value", str(value))
            job_state_transitions.labels(from_state=before, to_state=after).inc()
            log_event("job_state_transition", job_id=getattr(target, "id", None), status=after)
    event.listen(VideoJob.status, "set", on_status_change, retval=False, propagate=True)
    _job_listener_installed = True
