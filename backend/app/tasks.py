from datetime import datetime, timezone, timedelta
from pathlib import Path
import json
import time
import shutil
from importlib.util import find_spec
from sqlalchemy import select, or_
from .celery_app import celery
from .db import SessionLocal
from .models import VideoJob, VideoSegment, JobLog, Status, OAuthConnection, AppSetting
from .services.downloader import download
from .services.deepseek import generate_segment
from .services.crypto import decrypt, encrypt
from .services.google import drive_get_or_create_folder, drive_upload_file, youtube_upload, youtube_processing_status, youtube_set_thumbnail
from .services.segmenter import probe, plan_segments, plan_segments_by_count, segment_one, checksum, create_thumbnail, extract_preview_frames
from .services.transcription import transcribe_source, transcript_for_range
from .config import get_settings
from .youtube_quota import youtube_quota_window
from .observability import (upload_resume_count, youtube_quota_reservations, drive_verification_failures, alert_events, log_event, lease_loss_retries, install_job_transition_metrics)
install_job_transition_metrics()
from .youtube_metadata import normalize_youtube_metadata
from .publish_errors import classify_publish_failure, GoogleReconnectRequired, UploadUnconfirmed
from .publish_pause import (set_publish_pause, set_reconnect_required, publish_pause_status,
                            record_network_publish_failure, clear_network_publish_failures)
from redis import Redis
from redis.exceptions import LockNotOwnedError
from functools import wraps
from threading import Event, Thread


from .progress import ProgressCommitThrottle

FORCED_PUBLISH_INTERVAL_MINUTES = 360

def _leased_execution_lock(task, key, fn, *args):
    """A renewable Redis lease that expires quickly after a worker is killed."""
    client = Redis.from_url(get_settings().redis_url)
    lock = client.lock(key, timeout=120, blocking=False, thread_local=False)
    if not lock.acquire(blocking=False):
        client.close()
        # Celery redelivery can arrive before the previous worker's lease expires.
        # Retry instead of acknowledging and losing the redelivered task.
        raise task.retry(countdown=60)
    stop = Event()
    lost = Event()
    last_successful_renewal = time.monotonic()

    def renew_lease():
        nonlocal last_successful_renewal
        while not stop.wait(15):
            try:
                lock.extend(120, replace_ttl=True)
                last_successful_renewal = time.monotonic()
            except LockNotOwnedError:
                lost.set()
                return
            except Exception:
                # A brief Redis interruption is not proof that ownership was lost.
                # Retry while there is still a safety margin before the 120s lease expires.
                if time.monotonic() - last_successful_renewal >= 90:
                    lost.set()
                    return

    heartbeat = Thread(target=renew_lease, name="mediaflow-lease-heartbeat", daemon=True)
    heartbeat.start()
    try:
        result = fn(task, *args)
        if lost.is_set():
            lease_loss_retries.inc()
            log_event("worker_lease_lost", job_id=key.split(":")[-1] if key.startswith("mediaflow:job:") else None, segment_id=key.split(":")[-1] if key.startswith("mediaflow:segment:") else None, level=__import__("logging").ERROR)
            raise task.retry(exc=RuntimeError(f"Execution lease was lost for {key}"), countdown=60)
        return result
    finally:
        stop.set()
        heartbeat.join(timeout=3)
        try:
            lock.release()
        except LockNotOwnedError:
            pass
        finally:
            client.close()


def job_execution_lock(fn):
    """Prevent duplicate workers from processing the same source concurrently."""
    @wraps(fn)
    def wrapped(task, job_id):
        return _leased_execution_lock(task, f"mediaflow:job:{job_id}", fn, job_id)
    return wrapped


def segment_execution_lock(fn):
    """Serialize upload and verification attempts for a segment across workers."""
    @wraps(fn)
    def wrapped(task, segment_id):
        return _leased_execution_lock(task, f"mediaflow:segment:{segment_id}", fn, segment_id)
    return wrapped



def reserve_youtube_upload_quota():
    """Reserve one videos.insert charge in the current YouTube Pacific quota day."""
    settings=get_settings()
    quota_date,seconds=youtube_quota_window()
    key=f"mediaflow:youtube-quota:{quota_date}"
    client=Redis.from_url(settings.redis_url)
    try:
        script="""
        local current=tonumber(redis.call('GET', KEYS[1]) or '0')
        local charge=tonumber(ARGV[1])
        local limit=tonumber(ARGV[2])
        if current + charge > limit then return 0 end
        local value=redis.call('INCRBY', KEYS[1], charge)
        redis.call('EXPIRE', KEYS[1], tonumber(ARGV[3]))
        return value
        """
        allowed=client.eval(script,1,key,settings.youtube_upload_quota_units,
                            settings.youtube_daily_quota_units,seconds)
        youtube_quota_reservations.labels(result="reserved" if allowed else "paused").inc()
        if not allowed: alert_events.labels(event="youtube_quota_pause").inc(); log_event("youtube_quota_pause", provider="youtube")
        return bool(allowed),seconds
    finally:
        client.close()

def retry_backoff_seconds(retries, base=30, cap=900):
    return min(cap, base * (2 ** max(0, int(retries or 0))))


def log(db, job, stage, message):
    db.add(JobLog(job_id=job.id, stage=stage, message=message[:4000]))
    job.stage = stage


def google_token(db, user_id, service="drive"):
    """Return a current Google OAuth token for an enabled integration."""
    disabled=db.get(AppSetting,"google_disabled:"+user_id+":"+service)
    if disabled and disabled.value=="true":
        message=f"Google {service.title()} is disconnected from this MediaFlow workspace. Reconnect it in Settings."
        set_reconnect_required(user_id,message)
        raise GoogleReconnectRequired(message)
    conn = db.scalar(select(OAuthConnection).where(
        OAuthConnection.user_id == user_id, OAuthConnection.provider == "google:"+service))
    if not conn:
        message=f"Connect or reconnect Google {service.title()} before continuing."
        set_reconnect_required(user_id,message)
        raise GoogleReconnectRequired(message)
    from google.oauth2.credentials import Credentials
    credentials = Credentials.from_authorized_user_info(json.loads(decrypt(conn.encrypted_token)))
    if credentials.expired:
        # Multiple API/worker processes can observe the same expired access token.
        # Lock and reload the row so only one process refreshes the stored refresh token.
        conn = db.scalar(select(OAuthConnection).where(
            OAuthConnection.user_id == user_id, OAuthConnection.provider == "google:"+service
        ).with_for_update().execution_options(populate_existing=True))
        if not conn:
            db.rollback()
            set_reconnect_required(user_id, "Google authorization was removed; reconnect Google")
            raise GoogleReconnectRequired("Google authorization must be reconnected")
        credentials = Credentials.from_authorized_user_info(json.loads(decrypt(conn.encrypted_token)))
        if credentials.expired:
            if not credentials.refresh_token:
                db.rollback()
                set_reconnect_required(user_id, "Google authorization expired without a refresh token; reconnect Google")
                raise GoogleReconnectRequired("Google authorization expired without a refresh token; reconnect Google")
            try:
                from .services.google_transport import google_token_request
                credentials.refresh(google_token_request())
            except Exception as exc:
                db.rollback()
                if "invalid_grant" in str(exc).lower() or "token has been expired or revoked" in str(exc).lower():
                    set_reconnect_required(user_id, "Google authorization expired or was revoked; reconnect Google to resume publishing")
                    raise GoogleReconnectRequired("Google authorization must be reconnected") from exc
                raise
            conn.encrypted_token = encrypt(credentials.to_json())
        db.commit()
    return json.loads(credentials.to_json())


def create_or_get_drive_folder(token, name, parent_id):
    # Drive folder creation is not idempotent by name. Persist the returned ID immediately.
    return drive_get_or_create_folder(token, name, parent_id)


def write_metadata_file(segment, job):
    path = Path(segment.file_path).with_suffix(".metadata.json")
    payload = {
        "job_id": segment.job_id,
        "segment_id": segment.id,
        "original_title": job.title,
        "segment_number": segment.segment_number,
        "total_segments": segment.total_segments,
        "start_seconds": segment.start_seconds,
        "end_seconds": segment.end_seconds,
        "duration_seconds": segment.duration,
        "file_size_bytes": segment.file_size,
        "resolution": {"width": segment.width, "height": segment.height},
        "video_codec": segment.codec,
        "sha256": segment.checksum,
        "status_at_archive": "awaiting_approval" if job.publishing_mode == "manual" else "scheduled",
        "drive_video_file_id": segment.drive_file_id,
        "drive_thumbnail_file_id": segment.thumbnail_drive_file_id,
        "youtube_video_id": segment.youtube_video_id,
        "youtube_url": segment.youtube_url,
        "scheduled_at": segment.scheduled_at.isoformat() if segment.scheduled_at else None,
        "title": segment.title,
        "description": segment.description,
        "hashtags": segment.hashtags or [],
        "tags": segment.tags or [],
        "category_id": segment.category_id or "22",
        "thumbnail_text": segment.thumbnail_text or f"Part {segment.segment_number}",
        "processing_method": segment.processing_method,
        "transcript_excerpt": (segment.transcript_text or "")[:20000],
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def maybe_cleanup_original(db, job):
    settings = get_settings()
    segments = db.scalars(select(VideoSegment).where(VideoSegment.job_id == job.id)).all()
    if not segments or not all(
        s.drive_verified and s.drive_file_id and s.metadata_drive_file_id
        and (not s.thumbnail_path or s.thumbnail_drive_file_id)
        and s.processing_status in {"published", "rejected"}
        for s in segments
    ):
        return False
    if not job.archived or job.original_deleted:
        return False
    # Retention clock starts only after the full archive + publishing workflow is complete.
    completed = max((s.updated_at for s in segments if s.updated_at), default=datetime.now(timezone.utc))
    if datetime.now(timezone.utc) < completed + timedelta(hours=settings.original_retention_hours):
        return False
    # Delete local working copies only after every segment is durably archived and
    # every non-rejected segment has completed its publishing workflow.
    paths = []
    if job.media_path:
        paths.append(Path(job.media_path))
        paths.append(Path(job.media_path).parent / "source.transcript.json")
    for segment in segments:
        if segment.file_path:
            paths.append(Path(segment.file_path))
            paths.append(Path(segment.file_path).with_suffix(".metadata.json"))
        if segment.thumbnail_path:
            paths.append(Path(segment.thumbnail_path))
    if job.thumbnail_path:
        paths.append(Path(job.thumbnail_path))
    for path in paths:
        try:
            if path.is_file():
                path.unlink()
        except OSError as exc:
            raise RuntimeError(f"Could not clean temporary media file {path.name}: {exc}") from exc
    if job.media_path:
        job_dir = Path(job.media_path).parent
        if job_dir.exists():
            shutil.rmtree(job_dir)
    job.original_deleted = True
    log(db, job, "cleanup", "Local source, segment, thumbnail, transcript, and sidecar files removed after segment archive and publishing workflow completion")
    return True


@celery.task(bind=True, max_retries=3, default_retry_delay=60)
@job_execution_lock
def process_job(self, job_id):
    db = SessionLocal()
    try:
        job = db.get(VideoJob, job_id)
        if not job or (job.status == Status.paused and job.stage != "google_reconnect") or job.status in {Status.rejected, Status.cancelled, Status.published, Status.awaiting_approval, Status.scheduled}:
            return
        settings = get_settings()
        if not settings.clipping_enabled or not job.clipping_enabled:
            job.status = Status.paused
            job.stage = "clipping_disabled"
            job.progress = 0
            log(db, job, "paused", "Automatic clipping is disabled. Enable clipping to begin the segment-only pipeline.")
            db.commit()
            return
        if settings.transcription_enabled and find_spec("faster_whisper") is None:
            raise RuntimeError("faster-whisper is missing; install backend requirements or disable transcription")
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise RuntimeError("FFmpeg and FFprobe must be installed on the worker")
        token = google_token(db, job.user_id)
        if not job.media_path or not Path(job.media_path).is_file():
            job.status = Status.downloading; job.progress = 5
            log(db, job, "download", "Downloading authorized Facebook source")
            db.commit()
            data = download(job.id, job.source_url, job.user_id)
            for key, value in data.items(): setattr(job, key, value)
            db.commit()
        original = probe(job.media_path)
        plan = (plan_segments_by_count(original["duration"], job.clip_parts)
                if job.clip_parts else
                plan_segments(original["duration"], job.clip_target_minutes,
                              settings.clip_min_minutes, settings.clip_max_minutes))
        existing = db.scalars(select(VideoSegment).where(VideoSegment.job_id == job.id).order_by(VideoSegment.segment_number)).all()
        if not existing:
            for number, (start, end) in enumerate(plan, 1):
                db.add(VideoSegment(job_id=job.id, segment_number=number, total_segments=len(plan),
                    start_seconds=start, end_seconds=end, duration=end-start, processing_status="planned"))
            db.commit()
        # Create the per-original-video Drive folder once, then persist its ID before uploads.
        if not job.drive_folder_id:
            root = settings.google_drive_folder_id
            folder = create_or_get_drive_folder(token, f"{Path(job.media_path).stem}_{job.id[:8]}", root)
            job.drive_folder_id = folder["id"]
            db.commit()
        segments = db.scalars(select(VideoSegment).where(VideoSegment.job_id == job.id).order_by(VideoSegment.segment_number)).all()
        total = len(segments)
        transcript_rows = []
        if settings.transcription_enabled and original.get("audio_codec"):
            transcript_path = Path(job.media_path).parent / "source.transcript.json"
            log(db, job, "transcription", "Transcribing source audio locally for segment-specific metadata")
            db.commit()
            transcript_rows = transcribe_source(job.media_path, transcript_path,
                settings.whisper_model, settings.whisper_device, settings.whisper_compute_type, settings.whisper_cache_dir)
        elif settings.transcription_enabled:
            log(db, job, "transcription", "Source has no audio stream; continuing with visual metadata only")
            db.commit()
        for segment in segments:
            if settings.transcription_enabled and not segment.transcript_text:
                segment.transcript_text = transcript_for_range(
                    transcript_rows, segment.start_seconds, segment.end_seconds)
                db.commit()
            if segment.processing_status in {"published", "rejected", "awaiting_approval", "scheduled", "archived"} and segment.file_path and Path(segment.file_path).exists():
                continue
            # Reuse validated artifacts on retry; only a damaged/missing part is rebuilt.
            artifact_valid = False
            if segment.file_path and segment.thumbnail_path and segment.checksum:
                video_path, thumb_path = Path(segment.file_path), Path(segment.thumbnail_path)
                if video_path.is_file():
                    try:
                        info = probe(video_path)
                        video_valid = (checksum(video_path) == segment.checksum and
                            abs((info["video_duration"] or info["duration"]) - (segment.end_seconds - segment.start_seconds)) <= 0.15 and
                            info["width"] == segment.width and info["height"] == segment.height and
                            info["codec"] in {"h264", "hevc"} and
                            (not original.get("audio_codec") or bool(info.get("audio_codec"))) and
                            (not info.get("audio_duration") or abs(info["audio_duration"] - (info["video_duration"] or info["duration"])) <= 0.15))
                        if video_valid and (not thumb_path.is_file() or thumb_path.stat().st_size == 0):
                            create_thumbnail(video_path, thumb_path)
                        artifact_valid = video_valid and thumb_path.is_file() and thumb_path.stat().st_size > 0
                    except Exception:
                        artifact_valid = False
            if artifact_valid:
                segment.processing_status = "validated"
                segment.progress = max(segment.progress, 50)
                db.commit()
                continue
            segment.processing_status = "processing"
            job.status = Status.downloading
            job.stage = f"segment_{segment.segment_number}_of_{total}"
            job.progress = min(70, 10 + int(50 * segment.segment_number / max(total, 1)))
            db.commit()
            result = segment_one(job.media_path, Path(job.media_path).parent, segment.segment_number,
                                 segment.start_seconds, segment.end_seconds, segment.checksum)
            for key, value in result.items():
                if hasattr(segment, key): setattr(segment, key, value)
            segment.processing_status = "validated"
            segment.progress = 50
            db.commit()
        # Verify every segment and the aggregate audio/video timeline before any
        # one of the clips is archived or published.
        generated_video_duration = 0.0
        generated_audio_duration = 0.0
        for segment in segments:
            if not segment.file_path or not Path(segment.file_path).is_file():
                raise RuntimeError(f"Segment {segment.segment_number} failed validation: output missing")
            if checksum(segment.file_path) != segment.checksum:
                raise RuntimeError(f"Segment {segment.segment_number} checksum validation failed")
            info = probe(segment.file_path)
            generated_video_duration += info["video_duration"] or info["duration"]
            generated_audio_duration += info.get("audio_duration") or info["video_duration"] or info["duration"]
            if abs((info["video_duration"] or info["duration"]) - (segment.end_seconds - segment.start_seconds)) > 0.15:
                raise RuntimeError(f"Segment {segment.segment_number} duration validation failed")
            if (info["width"], info["height"]) != (segment.width, segment.height) or info["codec"] not in {"h264", "hevc"}:
                raise RuntimeError(f"Segment {segment.segment_number} media properties validation failed")
            if original.get("audio_codec") and not info.get("audio_codec"):
                raise RuntimeError(f"Segment {segment.segment_number} audio stream is missing")
            if info.get("audio_duration") and abs(info["audio_duration"] - (info["video_duration"] or info["duration"])) > 0.15:
                raise RuntimeError(f"Segment {segment.segment_number} audio/video synchronization validation failed")
        source_video_duration = original.get("video_duration") or original["duration"]
        if abs(generated_video_duration - source_video_duration) > 0.5:
            raise RuntimeError("Generated clip video durations do not cover the complete source timeline")
        if original.get("audio_duration") and abs(generated_audio_duration - original["audio_duration"]) > 0.5:
            raise RuntimeError("Generated clip audio durations do not cover the complete source timeline")
        job.status = Status.drive_uploading
        log(db, job, "drive_uploading", "Archiving verified segments, thumbnails, and metadata to Google Drive")
        db.commit()
        # Create dedicated archive subfolders for videos, thumbnails, and metadata.
        folder_fields = {"videos": "drive_videos_folder_id", "thumbnails": "drive_thumbnails_folder_id",
                         "metadata": "drive_metadata_folder_id"}
        folders = {}
        for label, field in folder_fields.items():
            folder_id = getattr(job, field)
            if not folder_id:
                folder_id = create_or_get_drive_folder(token, label, job.drive_folder_id)["id"]
                setattr(job, field, folder_id); db.commit()
            folders[label] = folder_id
        for segment in segments:
            if not segment.title:
                job.status = Status.metadata
                preview_images = extract_preview_frames(segment.file_path) if settings.visual_metadata_enabled else []
                if settings.deepseek_enabled and settings.deepseek_api_key:
                    meta = generate_segment(job.source_url, segment.segment_number, segment.total_segments,
                        segment.start_seconds, segment.end_seconds, job.title,
                        segment.transcript_text or "", preview_images, job.source_description or "")
                else:
                    meta = {"title": f"{(job.title or 'Video')[:70]} | Part {segment.segment_number}",
                        "description": f"Part {segment.segment_number} of {segment.total_segments}. AI metadata generation is disabled; please review before publishing.",
                        "hashtags": [], "tags": [], "category_id": "22", "thumbnail_text": f"PART {segment.segment_number}",
                        "_manual_review_required": True}
                manual_review_required = bool(meta.pop("_manual_review_required", False))
                for key, value in meta.items():
                    if hasattr(segment, key): setattr(segment, key, value)
                if manual_review_required:
                    segment.processing_status = "awaiting_approval"
                    segment.metadata_review_required = True
                    db.commit()
            if not segment.drive_verified:
                video_throttle = ProgressCommitThrottle(db.commit)
                session_throttle = ProgressCommitThrottle(db.commit)
                def video_progress(sent, total_bytes):
                    segment.progress = 50 + (int(18 * sent / total_bytes) if total_bytes else 0)
                    video_throttle.update(sent)
                def drive_session_progress(uri, sent):
                    if int(sent or 0) > 0: upload_resume_count.labels(provider="google_drive").inc()
                    segment.drive_resumable_uri = encrypt(uri) if uri else None
                    segment.drive_resumable_progress = int(sent or 0)
                    session_throttle.update(sent, uri=uri)
                result = drive_upload_file(token, segment.file_path, Path(segment.file_path).name,
                    folders["videos"], "video/mp4", f"segment:{segment.id}:video", video_progress,
                    decrypt(segment.drive_resumable_uri) if segment.drive_resumable_uri else None,
                    segment.drive_resumable_progress, drive_session_progress)
                segment.drive_file_id = result["id"]
                segment.drive_resumable_uri = None
                segment.drive_resumable_progress = 0
                segment.drive_verified = True
                segment.progress = 70
                db.commit()
            if segment.thumbnail_path and Path(segment.thumbnail_path).is_file() and not segment.thumbnail_drive_file_id:
                thumbnail_throttle = ProgressCommitThrottle(db.commit)
                def thumbnail_progress(sent, total_bytes):
                    segment.progress = 70 + (int(5 * sent / total_bytes) if total_bytes else 0)
                    thumbnail_throttle.update(sent)
                thumb_result = drive_upload_file(token, segment.thumbnail_path, Path(segment.thumbnail_path).name,
                    folders["thumbnails"], "image/jpeg", f"segment:{segment.id}:thumbnail", thumbnail_progress)
                segment.thumbnail_drive_file_id = thumb_result["id"]
                segment.progress = 75
                db.commit()
            meta_path = write_metadata_file(segment, job)
            if not segment.metadata_drive_file_id:
                meta_result = drive_upload_file(token, str(meta_path), meta_path.name,
                    folders["metadata"], "application/json", f"segment:{segment.id}:metadata")
                segment.metadata_drive_file_id = meta_result["id"]
                db.commit()
            if segment.processing_status != "awaiting_approval":
                segment.processing_status = "awaiting_approval" if job.publishing_mode == "manual" else "archived"
            segment.progress = 85
            db.commit()
        job.archived = True
        needs_manual_review = any(seg.processing_status == "awaiting_approval" for seg in segments)
        job.status = Status.awaiting_approval if job.publishing_mode == "manual" or needs_manual_review else Status.scheduled
        job.progress = 85
        log(db, job, "segments_ready", f"{total} independent MP4 segments validated and archived in Google Drive")
        db.commit()
        update_job_publication_state(db, job)
        if job.publishing_mode == "automatic" and not needs_manual_review:
            base = datetime.now(timezone.utc)
            scheduled_index = 0
            for segment in segments:
                if segment.processing_status in {"published", "rejected"}:
                    continue
                segment.scheduled_at = base + timedelta(minutes=scheduled_index * job.publish_interval_minutes)
                segment.processing_status = "scheduled"
                scheduled_index += 1
            job.status = Status.scheduled
            db.commit()
            update_job_publication_state(db, job)
            dispatch_scheduled.delay()
    except GoogleReconnectRequired as exc:
        db.rollback()
        job = db.get(VideoJob, job_id)
        if job:
            job.status = Status.paused; job.stage = "google_reconnect"; job.error = str(exc)
            log(db, job, "google_reconnect", str(exc)); db.commit()
        return
    except Exception as exc:
        log_event("media_job_failed", job_id=job_id, level=__import__("logging").ERROR)
        db.rollback()
        job = db.get(VideoJob, job_id)
        if job:
            job.status = Status.failed; job.error = str(exc)[:1500]
            log(db, job, "failed", str(exc)); db.commit()
        raise self.retry(exc=exc, countdown=retry_backoff_seconds(self.request.retries, base=60))
    finally:
        db.close()


@celery.task(bind=True, max_retries=3, default_retry_delay=90)
@segment_execution_lock
def publish_segment_task(self, segment_id):
    db = SessionLocal()
    try:
        segment = db.scalar(select(VideoSegment).where(VideoSegment.id == segment_id).with_for_update())
        if not segment or segment.youtube_video_id or segment.processing_status == "published": return
        job = db.get(VideoJob, segment.job_id)
        if not job or segment.processing_status not in {"scheduled", "approved", "awaiting_approval", "upload_retry", "youtube_uploading", "quota_wait", "reconnect_wait"}: return
        pause = publish_pause_status(job.user_id)
        if pause["paused"]:
            segment.processing_status = "reconnect_wait" if pause["reconnect_required"] else "quota_wait"
            segment.scheduled_at = datetime.now(timezone.utc) + timedelta(seconds=max(60, pause["retry_after_seconds"]))
            db.commit()
            return
        if not segment.drive_verified or not segment.drive_file_id:
            raise RuntimeError("Segment cannot publish before its Drive archive is verified")
        if not segment.title or not segment.description:
            raise RuntimeError("Segment metadata is incomplete; review or regenerate metadata first")
        token = google_token(db, job.user_id, service="youtube")
        if not segment.youtube_resumable_uri and not segment.youtube_resumable_progress:
            allowed, seconds_until_reset = reserve_youtube_upload_quota()
            if not allowed:
                segment.processing_status = "quota_wait"
                segment.scheduled_at = datetime.now(timezone.utc) + timedelta(seconds=seconds_until_reset)
                job.error = "YouTube daily API quota exhausted; this segment is queued for the next 00:05 America/Los_Angeles quota window."
                db.commit()
                update_job_publication_state(db, job)
                return
        segment.processing_status = "youtube_uploading"
        segment.publish_attempts = int(segment.publish_attempts or 0) + 1
        segment.progress = 90
        db.commit()
        update_job_publication_state(db, job)
        meta = normalize_youtube_metadata({"title": segment.title, "description": segment.description,
                "hashtags": segment.hashtags or [], "tags": segment.tags or [],
                "category_id": segment.category_id or "22", "segment_number": segment.segment_number,
                "total_segments": segment.total_segments}, segment.segment_number, segment.total_segments)
        segment.title, segment.description = meta["title"], meta["description"]
        segment.hashtags, segment.tags, segment.category_id = meta["hashtags"], meta["tags"], meta["category_id"]
        db.commit()
        youtube_progress_throttle = ProgressCommitThrottle(db.commit)
        def persist_upload_progress(uri, progress):
            if int(progress or 0) > 0: upload_resume_count.labels(provider="youtube").inc()
            segment.youtube_resumable_uri = encrypt(uri) if uri else None
            segment.youtube_resumable_progress = int(progress or 0)
            if progress > 0: segment.publish_attempts = 0
            segment.progress = min(99, 90 + (int(9 * progress / segment.file_size) if segment.file_size else 0))
            youtube_progress_throttle.update(progress, uri=uri)
        resumable_uri = decrypt(segment.youtube_resumable_uri) if segment.youtube_resumable_uri else None
        def mark_final_chunk():
            segment.upload_unconfirmed = True
            alert_events.labels(event="upload_unconfirmed").inc()
            log_event("upload_unconfirmed", job_id=job.id, segment_id=segment.id, level=__import__("logging").WARNING)
            db.commit()
        result = youtube_upload(token, segment.file_path, meta, job.visibility,
            segment.thumbnail_path, resumable_uri,
            segment.youtube_resumable_progress, persist_upload_progress, mark_final_chunk)
        segment.youtube_video_id = result["id"]
        segment.upload_unconfirmed = False
        segment.youtube_resumable_uri = None
        segment.youtube_resumable_progress = 0
        segment.youtube_url = result["url"]
        effective_visibility = result.get("effective_visibility")
        if effective_visibility and effective_visibility != job.visibility:
            job.error = (f"YouTube applied {effective_visibility} visibility instead of the requested "
                         f"{job.visibility}; check Google API audit eligibility and YouTube Studio.")
        if result.get("processing_status") == "failed":
            segment.processing_status = "processing_failed"
            job.error = f"YouTube processing failed for segment {segment.segment_number}; video ID {segment.youtube_video_id} was retained for investigation"
        elif result.get("thumbnail_error"):
            if str(result["thumbnail_error"]).startswith("PERMANENT_403:"):
                segment.processing_status = "youtube_processing"
                note = f"Video published; thumbnail skipped because this channel is not eligible (403) for segment {segment.segment_number}."
                job.error = note
                log(db, job, "thumbnail_skipped", note)
            else:
                segment.processing_status = "thumbnail_retry"
                segment.thumbnail_attempts = (segment.thumbnail_attempts or 0) + 1
                job.error = f"Thumbnail upload needs retry for segment {segment.segment_number}: {result['thumbnail_error']}"
        elif result.get("processing_status") == "succeeded":
            segment.processing_status = "published"
            segment.progress = 100
        else:
            segment.processing_status = "youtube_processing"
        db.commit()
        # The YouTube ID is durable before this best-effort Redis cleanup. A Redis
        # outage must never roll back the accepted video ID and risk a duplicate insert.
        try:
            clear_network_publish_failures(job.user_id)
        except Exception:
            pass
        if segment.processing_status in {"thumbnail_retry", "youtube_processing"}:
            update_job_publication_state(db, job)
            verify_segment_processing_task.apply_async(args=[segment.id], countdown=30)
        else:
            update_job_publication_state(db, job)
    except Exception as exc:
        db.rollback()
        segment = db.get(VideoSegment, segment_id)
        if segment:
            job = db.get(VideoJob, segment.job_id)
            if segment.youtube_video_id:
                if segment.processing_status != "thumbnail_retry": segment.processing_status = "youtube_processing"
                if job: job.error = f"Post-upload verification will resume for segment {segment.segment_number}: {str(exc)[:1000]}"
                db.commit()
                if job:
                    update_job_publication_state(db, job)
                verify_segment_processing_task.apply_async(args=[segment.id], countdown=30)
                return
            from .services.google import UploadSessionExpired
            if isinstance(exc, UploadSessionExpired):
                segment.youtube_resumable_uri = None
                segment.youtube_resumable_progress = 0
                segment.upload_unconfirmed = False
                segment.processing_status = "upload_retry"
                if job: job.error = f"Resumable session expired before finalization for segment {segment.segment_number}; a new session will be created."
                db.commit()
                raise self.retry(exc=exc, countdown=5)
            classification, pause_seconds = classify_publish_failure(exc)
            if isinstance(exc, UploadUnconfirmed) or (segment.upload_unconfirmed and classification not in {"quota", "user_rate_limit", "reconnect", "permanent"}):
                if classification == "network":
                    try:
                        if record_network_publish_failure(job.user_id):
                            set_publish_pause("youtube_network", pause_seconds or 600, user_id=job.user_id)
                    except Exception:
                        # Keep the upload ambiguity guard even if Redis is unavailable.
                        pass
                segment.processing_status = "publish-unconfirmed"
                segment.upload_unconfirmed = True
                alert_events.labels(event="upload_unconfirmed").inc()
                log_event("upload_unconfirmed", job_id=job.id if job else None, segment_id=segment.id, level=__import__("logging").WARNING)
                if job:
                    job.error = f"Segment {segment.segment_number}: upload completion is ambiguous. Check YouTube Studio before resolving; automatic re-upload is blocked."
                    log(db, job, "publish_unconfirmed", job.error)
                db.commit()
                if job: update_job_publication_state(db, job)
                return
            if segment.upload_unconfirmed:
                alert_events.labels(event="upload_unconfirmed").inc()
                log_event("upload_unconfirmed", job_id=job.id, segment_id=segment.id, level=__import__("logging").WARNING)
                # These provider responses prove that the final insert was rejected;
                # retain any valid resumable session but clear the ambiguity guard.
                segment.upload_unconfirmed = False
            if classification == "reconnect":
                alert_events.labels(event="google_reconnect_required").inc()
                log_event("google_reconnect_required", job_id=job.id if job else None, segment_id=segment.id, level=__import__("logging").ERROR)
                set_reconnect_required(job.user_id, "Google authorization expired or was revoked; reconnect Google to resume publishing")
                segment.processing_status = "reconnect_wait"
                segment.scheduled_at = datetime.now(timezone.utc)
                if job: job.error = "Google authorization must be reconnected before publishing can continue."
                db.commit()
                if job: update_job_publication_state(db, job)
                return
            if classification == "network":
                no_resumable_progress = int(segment.youtube_resumable_progress or 0) <= 0
                if no_resumable_progress and int(segment.publish_attempts or 0) >= 8:
                    segment.processing_status = "upload_retry"
                    segment.scheduled_at = None  # operator action required; do not hot-loop forever
                    if job:
                        job.error = f"Segment {segment.segment_number} reached 8 network attempts without resumable progress; manual retry is required."
                        log(db, job, "publish_retry_exhausted", job.error)
                    db.commit()
                    if job: update_job_publication_state(db, job)
                    return
                try:
                    sustained = record_network_publish_failure(job.user_id)
                except Exception:
                    sustained = False
                if sustained:
                    try:
                        set_publish_pause("youtube_network", pause_seconds or 600, user_id=job.user_id)
                    except Exception:
                        sustained = False
                if sustained:
                    segment.processing_status = "quota_wait"
                    segment.scheduled_at = datetime.now(timezone.utc) + timedelta(seconds=pause_seconds or 600)
                    if job: job.error = "Repeated YouTube transport failures paused publishing for this user account."
                else:
                    segment.processing_status = "upload_retry"
                    segment.scheduled_at = datetime.now(timezone.utc) + timedelta(seconds=retry_backoff_seconds(self.request.retries, base=30, cap=300))
                    if job: job.error = "A transient YouTube transport failure occurred; this segment will retry without pausing other publishing."
                db.commit()
                if job: update_job_publication_state(db, job)
                return
            if classification in {"quota", "user_rate_limit"}:
                alert_events.labels(event="youtube_quota_pause").inc()
                log_event("youtube_quota_pause", job_id=job.id if job else None, segment_id=segment.id, level=__import__("logging").WARNING)
                reason = f"youtube_{classification}"
                set_publish_pause(reason, pause_seconds, user_id=job.user_id)
                segment.processing_status = "quota_wait"
                segment.scheduled_at = datetime.now(timezone.utc) + timedelta(seconds=pause_seconds or 600)
                if job: job.error = f"YouTube publishing paused for this account ({classification}); this segment will resume after the pause."
                db.commit()
                if job: update_job_publication_state(db, job)
                return
            if classification == "permanent":
                segment.processing_status = "processing_failed"
                if job:
                    job.error = f"Permanent YouTube publishing failure for segment {segment.segment_number}: {str(exc)[:900]}"
                    log(db, job, "publish_failed", job.error)
                db.commit()
                if job: update_job_publication_state(db, job)
                return
            segment.processing_status = "upload_retry"
            if job:
                job.error = f"Segment {segment.segment_number}: {str(exc)[:1200]}"
                log(db, job, "segment_retry", job.error)
            db.commit()
            if job: update_job_publication_state(db, job)
        retries = int(getattr(self.request, "retries", 0) or 0)
        raise self.retry(exc=exc, countdown=min(900, 60 * (2 ** retries)))
    finally:
        db.close()


def update_job_publication_state(db, job):
    all_segments = db.scalars(select(VideoSegment).where(VideoSegment.job_id == job.id)).all()
    terminal = {"published", "rejected"}
    if all_segments and all(s.processing_status in terminal for s in all_segments):
        published_count = sum(s.processing_status == "published" for s in all_segments)
        rejected_count = len(all_segments) - published_count
        job.status = Status.published if published_count else Status.rejected
        job.progress = 100
        job.error = None
        log(db, job, "publication_complete",
            f"Publishing workflow complete: {published_count} published, {rejected_count} rejected")
    else:
        has_pending_review = any(s.processing_status == "awaiting_approval" for s in all_segments)
        has_processing = any(s.processing_status in {"youtube_uploading", "youtube_processing", "thumbnail_retry"} for s in all_segments)
        has_failed = any(s.processing_status == "processing_failed" for s in all_segments)
        has_unconfirmed = any(s.processing_status == "publish-unconfirmed" for s in all_segments)
        has_wait = any(s.processing_status in {"quota_wait", "reconnect_wait"} for s in all_segments)
        if has_failed:
            job.status = Status.failed
        elif has_pending_review:
            job.status = Status.awaiting_approval
        elif has_unconfirmed:
            job.status = Status.paused
        elif has_processing:
            job.status = Status.youtube_uploading
        else:
            job.status = Status.scheduled
        if not has_failed and not has_unconfirmed and not has_wait:
            job.error = None
        job.progress = 85 + int(15 * sum(s.processing_status == "published" for s in all_segments) / max(len(all_segments), 1))
    db.commit()


@celery.task(bind=True, max_retries=180, default_retry_delay=30)
@segment_execution_lock
def verify_segment_processing_task(self, segment_id):
    db = SessionLocal()
    try:
        segment = db.scalar(select(VideoSegment).where(VideoSegment.id == segment_id).with_for_update())
        if not segment or segment.processing_status not in {"youtube_processing", "thumbnail_retry"}:
            return
        if not segment.youtube_video_id:
            return
        job = db.get(VideoJob, segment.job_id)
        if not job:
            return
        token = google_token(db, job.user_id, service="youtube")
        if segment.processing_status == "thumbnail_retry" and segment.thumbnail_path and Path(segment.thumbnail_path).is_file():
            try:
                youtube_set_thumbnail(token, segment.youtube_video_id, segment.thumbnail_path)
                segment.processing_status = "youtube_processing"
                segment.thumbnail_attempts = 0
                job.error = None
                db.commit()
                update_job_publication_state(db, job)
            except Exception as exc:
                http_status = getattr(getattr(exc, "resp", None), "status", None)
                segment.thumbnail_attempts = (segment.thumbnail_attempts or 0) + 1
                if http_status == 403 or segment.thumbnail_attempts >= 3:
                    segment.processing_status = "youtube_processing"
                    job.error = (f"Video published; thumbnail skipped after permanent 403 for segment {segment.segment_number}." if http_status == 403 else
                                 f"Video published; thumbnail skipped after 3 failed attempts for segment {segment.segment_number}: {str(exc)[:300]}")
                    log(db, job, "thumbnail_skipped", job.error)
                    db.commit()
                    update_job_publication_state(db, job)
                else:
                    job.error = f"Thumbnail retry {segment.thumbnail_attempts}/3 failed for segment {segment.segment_number}: {str(exc)[:500]}"
                    log(db, job, "thumbnail_retry", job.error)
                    db.commit()
                    raise self.retry(exc=exc, countdown=retry_backoff_seconds(segment.thumbnail_attempts - 1, base=30))
        try:
            status = youtube_processing_status(token, segment.youtube_video_id)
        except Exception as exc:
            raise self.retry(exc=exc, countdown=retry_backoff_seconds(self.request.retries, base=30))
        if status == "failed":
            segment.processing_status = "processing_failed"
            job.error = f"YouTube processing failed for segment {segment.segment_number}; video ID {segment.youtube_video_id} was retained"
            db.commit()
            update_job_publication_state(db, job)
            return
        if status != "succeeded":
            raise self.retry(countdown=30)
        segment.processing_status = "published"
        segment.progress = 100
        db.commit()
        update_job_publication_state(db, job)
    except GoogleReconnectRequired as exc:
        db.rollback()
        segment = db.get(VideoSegment, segment_id)
        if segment:
            segment.processing_status = "reconnect_wait"
            segment.scheduled_at = datetime.now(timezone.utc)
            job = db.get(VideoJob, segment.job_id)
            if job: job.error = str(exc)
            db.commit()
            if job: update_job_publication_state(db, job)
        return
    except Exception as exc:
        if self.request.retries >= self.max_retries:
            db.rollback()
            segment = db.get(VideoSegment, segment_id)
            if segment:
                job = db.get(VideoJob, segment.job_id)
                if segment.processing_status == "thumbnail_retry":
                    if job:
                        job.error = f"Thumbnail retries exhausted for segment {segment.segment_number}; retry the thumbnail without re-uploading the video"
                    db.commit()
                    if job:
                        update_job_publication_state(db, job)
                else:
                    segment.processing_status = "processing_failed"
                    if job:
                        job.error = f"YouTube processing verification exhausted retries for segment {segment.segment_number}: {str(exc)[:700]}"
                        db.commit()
                        update_job_publication_state(db, job)
        raise
    finally:
        db.close()


@celery.task
def approve_segment(segment_id, user_id):
    db = SessionLocal()
    try:
        segment = db.get(VideoSegment, segment_id)
        if not segment: return
        job = db.get(VideoJob, segment.job_id)
        if not job or job.user_id != user_id or segment.processing_status != "awaiting_approval": return
        segment.processing_status = "approved"
        if segment.scheduled_at is None: segment.scheduled_at = datetime.now(timezone.utc)
        db.commit()
        update_job_publication_state(db, job)
        # Dispatch through the ordered scheduler so approving a later part cannot
        # bypass an earlier segment that is still awaiting review or processing.
        dispatch_scheduled.delay()
    finally:
        db.close()


@celery.task
def approve_job(job_id, user_id):
    db = SessionLocal()
    try:
        job = db.scalar(select(VideoJob).where(VideoJob.id == job_id, VideoJob.user_id == user_id))
        if not job: return
        segments = db.scalars(select(VideoSegment).where(VideoSegment.job_id == job.id,
            VideoSegment.processing_status == "awaiting_approval").order_by(VideoSegment.segment_number)).all()
        base = datetime.now(timezone.utc)
        for index, segment in enumerate(segments):
            segment.processing_status = "scheduled"
            job.publish_interval_minutes = FORCED_PUBLISH_INTERVAL_MINUTES
            segment.scheduled_at = base + timedelta(minutes=index * FORCED_PUBLISH_INTERVAL_MINUTES)
        job.status = Status.scheduled
        db.commit()
        update_job_publication_state(db, job)
        dispatch_scheduled.delay()
    finally:
        db.close()


@celery.task
def dispatch_scheduled():
    db = SessionLocal()
    try:
        due = db.scalars(select(VideoSegment).where(
            or_(VideoSegment.processing_status == "approved",
                VideoSegment.processing_status == "scheduled",
                VideoSegment.processing_status.in_(["quota_wait", "reconnect_wait", "upload_retry"])),
            VideoSegment.scheduled_at <= datetime.now(timezone.utc))).all()
        for segment in due:
            # Never start a later automatic part while an earlier part is still
            # pending, uploading, processing, or awaiting a retry.
            earlier_pending = db.scalar(select(VideoSegment.id).where(
                VideoSegment.job_id == segment.job_id,
                VideoSegment.segment_number < segment.segment_number,
                VideoSegment.processing_status.notin_(["published", "rejected"])
            ).limit(1))
            if earlier_pending:
                continue
            job = db.get(VideoJob, segment.job_id)
            if not job:
                continue
            # Enforce the six-hour queue cadence for legacy and newly-created jobs.
            if job.publish_interval_minutes != FORCED_PUBLISH_INTERVAL_MINUTES:
                job.publish_interval_minutes = FORCED_PUBLISH_INTERVAL_MINUTES
                db.commit()
            pause = publish_pause_status(job.user_id)
            if pause["paused"]:
                continue
            previous_publish = db.scalar(select(VideoSegment.updated_at).where(
                VideoSegment.job_id == segment.job_id,
                VideoSegment.segment_number < segment.segment_number,
                VideoSegment.processing_status == "published"
            ).order_by(VideoSegment.segment_number.desc()).limit(1))
            if previous_publish:
                earliest_allowed = previous_publish + timedelta(minutes=FORCED_PUBLISH_INTERVAL_MINUTES)
                if segment.scheduled_at is None or segment.scheduled_at < earliest_allowed:
                    segment.scheduled_at = earliest_allowed
                    db.commit()
                    continue
            if segment.processing_status in {"scheduled", "quota_wait", "reconnect_wait", "upload_retry"}:
                segment.processing_status = "approved"
                db.commit()
            publish_segment_task.delay(segment.id)
    finally:
        db.close()


@celery.task
def cleanup_completed_sources():
    db = SessionLocal()
    try:
        jobs = db.scalars(select(VideoJob).where(VideoJob.archived.is_(True), VideoJob.original_deleted.is_(False),
            VideoJob.status.in_([Status.published, Status.rejected]))).all()
        for job in jobs:
            job_id = job.id
            user_id = job.user_id
            try:
                if maybe_cleanup_original(db, job):
                    # Drive video, thumbnail (when present), and metadata objects
                    # have been verified; every segment is terminal. Remove only
                    # this completed job's transient DB rows. Users, OAuth tokens,
                    # and workspace settings remain durable.
                    db.delete(job)
                    db.commit()
                    log_event("completed_job_purged", job_id=job_id, user_id=user_id,
                              reason="drive_verified_and_terminal")
                else:
                    db.commit()
            except Exception as exc:
                db.rollback()
                job = db.get(VideoJob, job_id)
                if job:
                    log(db, job, "cleanup_retry", str(exc)); db.commit()
    finally:
        db.close()


@celery.task(bind=True, max_retries=2, default_retry_delay=60)
def cleanup_expired_records(self):
    """Periodically remove expired OAuth states and aged operational logs."""
    from .models import OAuthState
    settings=get_settings(); now=datetime.now(timezone.utc)
    db=SessionLocal()
    try:
        oauth_cutoff=now-timedelta(days=settings.oauth_state_retention_days)
        log_cutoff=now-timedelta(days=settings.job_log_retention_days)
        expired_states=db.query(OAuthState).filter(OAuthState.expires_at < oauth_cutoff).delete(synchronize_session=False)
        old_logs=db.query(JobLog).filter(JobLog.created_at < log_cutoff).delete(synchronize_session=False)
        db.commit()
        log_event("retention_cleanup_completed", expired_oauth_states=expired_states, deleted_job_logs=old_logs)
        return {"expired_oauth_states":expired_states,"deleted_job_logs":old_logs}
    except Exception as exc:
        db.rollback(); raise self.retry(exc=exc)
    finally: db.close()
