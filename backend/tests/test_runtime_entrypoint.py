from pathlib import Path


BACKEND = Path(__file__).resolve().parents[1]


def test_railway_image_installs_combined_runtime_supervisor():
    dockerfile = (BACKEND / "Dockerfile.railway").read_text()
    supervisor = (BACKEND / "app-entrypoint.sh").read_text()

    assert "COPY backend/app-entrypoint.sh /usr/local/bin/app-entrypoint.sh" in dockerfile
    assert "RUN chmod +x" in dockerfile and "/usr/local/bin/app-entrypoint.sh" in dockerfile
    assert "exec /usr/local/bin/app-entrypoint.sh" in dockerfile
    assert "--queues=media" in supervisor
    assert "--queues=publish" in supervisor
    assert "uvicorn app.main:app" in supervisor
    assert "wait -n" in supervisor
    assert 'trap cleanup EXIT' in supervisor


def test_railway_startup_runs_api_and_both_worker_queues_together():
    supervisor = (BACKEND / "app-entrypoint.sh").read_text()

    assert "celery -A app.celery_app.celery worker" in supervisor
    assert "MEDIA_CONCURRENCY" in supervisor
    assert "PUBLISH_CONCURRENCY" in supervisor
    assert 'PIDS+=("$!")' in supervisor



def test_health_endpoint_requires_both_celery_queue_consumers():
    main_source = (BACKEND / "app" / "main.py").read_text()

    assert "celery.control.inspect(timeout=2).active_queues()" in main_source
    assert 'missing_queues={"media","publish"}-worker_queues' in main_source
    assert '"workers":{"media":"ok","publish":"ok"}' in main_source



def test_runtime_supervisor_drops_root_before_starting_workers():
    supervisor = (BACKEND / "app-entrypoint.sh").read_text()

    assert 'if [ "$(id -u)" -eq 0 ]; then' in supervisor
    assert 'exec gosu 10001:10001 "$0" "$@"' in supervisor
    assert "mkdir -p /data/media" in supervisor


def test_missing_deepseek_key_uses_manual_review_fallback_instead_of_blocking_download():
    tasks = (BACKEND / "app" / "tasks.py").read_text()
    start = tasks.index("def process_job")
    end = tasks.index("except GoogleReconnectRequired", start)
    process_job = tasks[start:end]

    assert 'DEEPSEEK_API_KEY must be configured before processing a video' not in process_job
    assert 'if settings.deepseek_enabled and settings.deepseek_api_key:' in process_job
    assert '"_manual_review_required": True' in process_job
