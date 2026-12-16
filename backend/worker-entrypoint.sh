#!/bin/bash
set -euo pipefail
# Both consumers run in this one container and share the /data/media volume.
MEDIA_CONCURRENCY="${MEDIA_CONCURRENCY:-1}"
PUBLISH_CONCURRENCY="${PUBLISH_CONCURRENCY:-2}"
MAX_TASKS_PER_CHILD="${CELERY_MAX_TASKS_PER_CHILD:-10}"
MAX_MEMORY_PER_CHILD="${CELERY_MAX_MEMORY_PER_CHILD:-0}"
COMMON_ARGS=(--loglevel=INFO --max-tasks-per-child="$MAX_TASKS_PER_CHILD" --max-memory-per-child="$MAX_MEMORY_PER_CHILD")
celery -A app.celery_app.celery worker "${COMMON_ARGS[@]}" --queues=media --concurrency="$MEDIA_CONCURRENCY" --hostname=media@%h &
MEDIA_PID=$!
celery -A app.celery_app.celery worker "${COMMON_ARGS[@]}" --queues=publish --concurrency="$PUBLISH_CONCURRENCY" --hostname=publish@%h &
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
