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
