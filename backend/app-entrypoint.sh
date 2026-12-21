#!/usr/bin/env bash
set -Eeuo pipefail

# Run the API and both Celery queues in one container so workers and the API
# share the same /data/media filesystem.
MEDIA_CONCURRENCY="${MEDIA_CONCURRENCY:-1}"
PUBLISH_CONCURRENCY="${PUBLISH_CONCURRENCY:-2}"
MAX_TASKS_PER_CHILD="${CELERY_MAX_TASKS_PER_CHILD:-10}"
MAX_MEMORY_PER_CHILD="${CELERY_MAX_MEMORY_PER_CHILD:-0}"
PORT="${PORT:-8000}"

COMMON_ARGS=(--loglevel=INFO --max-tasks-per-child="$MAX_TASKS_PER_CHILD" --max-memory-per-child="$MAX_MEMORY_PER_CHILD")
PIDS=()

cleanup() {
  local status=$?
  trap - EXIT INT TERM
  for pid in "${PIDS[@]}"; do
    kill -TERM "$pid" 2>/dev/null || true
  done
  for pid in "${PIDS[@]}"; do
    wait "$pid" 2>/dev/null || true
  done
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "Starting MediaFlow media worker (concurrency=$MEDIA_CONCURRENCY)"
celery -A app.celery_app.celery worker "${COMMON_ARGS[@]}" --queues=media --concurrency="$MEDIA_CONCURRENCY" --hostname=media@%h &
PIDS+=("$!")

echo "Starting MediaFlow publishing worker (concurrency=$PUBLISH_CONCURRENCY)"
celery -A app.celery_app.celery worker "${COMMON_ARGS[@]}" --queues=publish --concurrency="$PUBLISH_CONCURRENCY" --hostname=publish@%h &
PIDS+=("$!")

echo "Starting MediaFlow API on port $PORT"
uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --no-access-log &
PIDS+=("$!")

# Any critical process exiting should terminate the container. Railway will
# restart the replica, rather than leaving a healthy API with dead workers.
set +e
wait -n "${PIDS[@]}"
status=$?
set -e
exit "$status"
