"""Classify YouTube API failures and define shared publish-pause windows."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import json

class GoogleReconnectRequired(RuntimeError):
    """Stored Google credentials can no longer be refreshed; user action is required."""

class UploadUnconfirmed(RuntimeError):
    """The final upload response was ambiguous; never create a second insert automatically."""


def _http_status_reason(exc):
    status = getattr(getattr(exc, "resp", None), "status", None)
    reason = ""
    content = getattr(exc, "content", b"")
    try:
        if isinstance(content, bytes): content = content.decode("utf-8", "replace")
        payload = json.loads(content) if content else {}
        errors = payload.get("error", {}).get("errors", [])
        reason = str(errors[0].get("reason", "")) if errors else str(payload.get("error", {}).get("status", ""))
    except Exception:
        reason = str(exc)
    return status, reason.lower(), str(exc).lower()


def quota_pause_seconds(now=None):
    now = now or datetime.now(timezone.utc)
    pacific = now.astimezone(ZoneInfo("America/Los_Angeles"))
    reset = pacific.replace(hour=0, minute=5, second=0, microsecond=0)
    if pacific >= reset:
        reset += timedelta(days=1)
    return max(1, int((reset - pacific).total_seconds()))


def classify_publish_failure(exc):
    """Return (classification, pause_seconds); permanent/reconnect have no TTL."""
    if isinstance(exc, GoogleReconnectRequired):
        return "reconnect", None
    try:
        from google.auth.exceptions import RefreshError
        refresh_error = isinstance(exc, RefreshError)
    except ImportError:
        refresh_error = exc.__class__.__name__ == "RefreshError"
    if refresh_error and "invalid_grant" in str(exc).lower():
        return "reconnect", None
    status, reason, message = _http_status_reason(exc)
    if "invalid_grant" in message or "token has been expired or revoked" in message:
        return "reconnect", None
    if status == 401 or reason in {"autherror", "invalidcredentials", "invalid_grant", "insufficientpermissions"}:
        return "reconnect", None
    if reason in {"quotaexceeded", "dailylimitexceeded", "quota_exceeded"}:
        return "quota", quota_pause_seconds()
    if reason in {"userratelimitexceeded", "ratelimitexceeded", "rate_limit_exceeded"} or status == 429:
        return "user_rate_limit", 600
    if status in {400, 401, 403} and reason not in {"backenderror", "internalerror", "serviceunavailable"}:
        return "permanent", None
    # OSError also represents local filesystem failures (notably ENOSPC). Those
    # must fail the task without globally pausing unrelated publishing.
    if isinstance(exc, OSError):
        import errno
        if exc.errno in {errno.ENOSPC, errno.EDQUOT, errno.EACCES, errno.EPERM, errno.EROFS}:
            return "local", None
        if exc.errno in {errno.ECONNRESET, errno.ECONNREFUSED, errno.ETIMEDOUT, errno.ENETUNREACH, errno.EHOSTUNREACH}:
            return "network", 600
    if status in {500, 502, 503, 504} or isinstance(exc, (TimeoutError, ConnectionError)):
        return "network", 600
    # Google transport exceptions are often wrapped; recognize common network wording.
    error_type = exc.__class__.__name__.lower()
    if error_type in {"servernotfounderror", "socketerror", "sockettimeout", "httplib2error", "timeout", "connectionerror"} or any(x in message for x in ("timed out", "timeout", "connection reset", "connection aborted", "temporarily unavailable", "name resolution", "unable to find the server")):
        return "network", 600
    return "transient", 90
