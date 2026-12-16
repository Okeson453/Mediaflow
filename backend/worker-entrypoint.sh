#!/bin/bash
set -euo pipefail
# Both consumers run in this one container and share its /data/media volume.
celery -A app.celery_app.celery worker --loglevel=INFO --queues=media --concurrency=1 --hostname=media@%h &
MEDIA_PID=$!
celery -A app.celery_app.celery worker --loglevel=INFO --queues=publish --concurrency=2 --hostname=publish@%h &
PUBLISH_PID=$!
cleanup() {
  kill -TERM "$MEDIA_PID" "$PUBLISH_PID" 2>/dev/null || true
  wait "$MEDIA_PID" 2>/dev/null || true
  wait "$PUBLISH_PID" 2>/dev/null || true
}
trap cleanup INT TERM EXIT
set +e
wait -n "$MEDIA_PID" "$PUBLISH_PID"
STATUS=$?
set -e
cleanup
trap - INT TERM EXIT
exit "$STATUS"
