from celery import Celery
from kombu import Queue
from .config import get_settings

s = get_settings()
celery = Celery("mediaflow", broker=s.redis_url, backend=s.redis_url, include=["app.tasks"])
celery.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    broker_connection_max_retries=None,
    broker_pool_limit=10,
    worker_max_tasks_per_child=10,
    worker_max_memory_per_child=0,
    worker_cancel_long_running_tasks_on_connection_loss=True,
    task_publish_retry=True,
    task_publish_retry_policy={"max_retries": None, "interval_start": 1, "interval_step": 2, "interval_max": 30},
    broker_transport_options={"visibility_timeout": s.celery_visibility_timeout_seconds},
    result_backend_transport_options={"visibility_timeout": s.celery_visibility_timeout_seconds},
    task_default_queue="media",
    task_queues=(Queue("media"), Queue("publish")),
    task_routes={
        "app.tasks.process_job": {"queue": "media"},
        "app.tasks.cleanup_completed_sources": {"queue": "media"},
        "app.tasks.cleanup_expired_records": {"queue": "media"},
        "app.tasks.publish_segment_task": {"queue": "publish"},
        "app.tasks.verify_segment_processing_task": {"queue": "publish"},
        "app.tasks.approve_segment": {"queue": "publish"},
        "app.tasks.approve_job": {"queue": "publish"},
        "app.tasks.dispatch_scheduled": {"queue": "publish"},
    },
    task_annotations={
        "app.tasks.process_job": {"soft_time_limit": s.media_task_soft_limit_seconds, "time_limit": s.media_task_hard_limit_seconds},
        "app.tasks.cleanup_completed_sources": {"soft_time_limit": 900, "time_limit": 1200},
        "app.tasks.publish_segment_task": {"soft_time_limit": s.publish_task_soft_limit_seconds, "time_limit": s.publish_task_hard_limit_seconds},
        "app.tasks.verify_segment_processing_task": {"soft_time_limit": s.publish_task_soft_limit_seconds, "time_limit": s.publish_task_hard_limit_seconds},
        "app.tasks.approve_segment": {"soft_time_limit": 300, "time_limit": 360},
        "app.tasks.approve_job": {"soft_time_limit": 600, "time_limit": 660},
        "app.tasks.dispatch_scheduled": {"soft_time_limit": 90, "time_limit": 120},
    },
    beat_schedule={
        "scheduled-publisher": {"task": "app.tasks.dispatch_scheduled", "schedule": 30.0, "options": {"expires": 25}},
        "original-source-cleanup": {"task": "app.tasks.cleanup_completed_sources", "schedule": 3600.0, "options": {"expires": 3500}},
        "expired-oauth-and-log-cleanup": {"task": "app.tasks.cleanup_expired_records", "schedule": 3600.0, "options": {"expires": 3500}},
    },
)
