"""YouTube Data API quota-day calculations."""
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo


def youtube_quota_window(now=None):
    """Return Pacific quota-day key date and seconds until the 00:05 safety reset."""
    pacific = ZoneInfo("America/Los_Angeles")
    now = (now or datetime.now(timezone.utc)).astimezone(pacific)
    next_reset = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=pacific).replace(minute=5)
    seconds = max(1, int(next_reset.timestamp() - now.timestamp()))
    return now.strftime("%Y-%m-%d"), seconds
