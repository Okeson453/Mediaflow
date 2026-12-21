from pathlib import Path
from datetime import datetime,timezone
from contextlib import asynccontextmanager
import logging
from fastapi import FastAPI,Depends,HTTPException,Request,WebSocket,WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session
from sqlalchemy import select,func, text
from .config import get_settings
from .db import get_db,SessionLocal
from .models import User,VideoJob,VideoSegment,JobLog,Status,AppSetting,OAuthState,OAuthConnection
from .schemas import Submit,JobOut,SegmentOut,CalendarItemOut,SegmentMetadata,SegmentSchedule,ClippingConfig,WorkflowDefaults,UnconfirmedResolution
from .youtube_metadata import normalize_youtube_metadata
from .security import hash_password,verify_password,token_for,current_user,is_email_allowed,normalize_email
from .accounts import sync_configured_accounts
from .services.urls import validate_url,url_hash,resolve_host_bounded,resolve_fb_watch_video_url
from .celery_app import celery
from .tasks import process_job,approve_job,dispatch_scheduled,verify_segment_processing_task,update_job_publication_state
from datetime import timedelta
import json, time, asyncio
from concurrent.futures import ThreadPoolExecutor
from redis import Redis
from redis.exceptions import RedisError
from fastapi.responses import Response
from .observability import configure_json_logging, metrics_payload, install_job_transition_metrics
logger = logging.getLogger(__name__)
configure_json_logging()
install_job_transition_metrics()
s=get_settings()
# Bound DNS work globally: timed-out getaddrinfo calls cannot always be cancelled,
# so a shared fixed-size pool prevents unbounded thread creation under load.
_DNS_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="mediaflow-dns")

def _resolve_host_bounded(host: str):
    return resolve_host_bounded(host, s.dns_timeout_seconds, _DNS_EXECUTOR)

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Schema lifecycle is managed by Alembic before the API starts.
    Path(s.media_root).mkdir(parents=True,exist_ok=True)
    with SessionLocal() as db:
        sync_configured_accounts(db,s)
    yield

app=FastAPI(title="MediaFlow Automation",version="1.2.9",lifespan=lifespan)

@app.middleware("http")
async def apply_named_edge_client_ip(request: Request, call_next):
    # Trust only the configured edge header (Railway: X-Real-IP), not arbitrary
    # X-Forwarded-For chains. The edge must overwrite this header on ingress.
    import ipaddress
    header_name = s.client_ip_header.lower().encode("latin-1")
    raw = next((value.decode("latin-1").strip() for key, value in request.scope.get("headers", []) if key.lower() == header_name), "")
    if raw:
        try:
            client_ip = str(ipaddress.ip_address(raw))
            peer = request.scope.get("client") or ("unknown", 0)
            request.scope["client"] = (client_ip, peer[1])
        except ValueError:
            pass
    return await call_next(request)

def google_oauth_scopes(service: str = "all"):
    drive_scope = ("https://www.googleapis.com/auth/drive" if s.google_drive_full_access
                   else "https://www.googleapis.com/auth/drive.file")
    if service == "drive":
        return [drive_scope]
    if service == "youtube":
        return ["https://www.googleapis.com/auth/youtube.upload",
                "https://www.googleapis.com/auth/youtube.readonly",
                "https://www.googleapis.com/auth/yt-analytics.readonly"]
    return [drive_scope, "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/youtube.readonly",
            "https://www.googleapis.com/auth/yt-analytics.readonly"]
app.add_middleware(CORSMiddleware,allow_origins=[s.frontend_origin],allow_credentials=True,allow_methods=["*"],allow_headers=["*"])
@app.get("/metrics", include_in_schema=False)
def metrics(request:Request):
    import hmac
    expected = s.prometheus_metrics_token
    supplied = request.headers.get("authorization", "")
    if not expected or not hmac.compare_digest(supplied, "Bearer " + expected):
        raise HTTPException(404, "Not found")
    body, content_type = metrics_payload()
    return Response(content=body, media_type=content_type)

@app.get("/health")
def health(db:Session=Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        logger.error("Health check database probe failed (%s)", type(exc).__name__)
        raise HTTPException(503,"A required dependency is unavailable")
    client=None
    try:
        client=Redis.from_url(s.redis_url,socket_connect_timeout=2,socket_timeout=2)
        client.ping()
    except Exception as exc:
        logger.error("Health check Redis probe failed (%s)", type(exc).__name__)
        raise HTTPException(503,"A required dependency is unavailable")
    finally:
        if client is not None:
            client.close()
    # A live API with no queue consumers is not ready to process media or publish.
    # Check the actual queue subscriptions, not just whether Redis accepts PING.
    try:
        active_queues=celery.control.inspect(timeout=2).active_queues() or {}
        worker_queues={queue.get("name") for queues in active_queues.values() for queue in queues}
        missing_queues={"media","publish"}-worker_queues
        if missing_queues:
            raise RuntimeError("Missing Celery queue consumers: "+", ".join(sorted(missing_queues)))
    except Exception as exc:
        logger.error("Health check Celery worker probe failed (%s)", type(exc).__name__)
        raise HTTPException(503,"A required background worker is unavailable")
    return {"status":"ok","database":"ok","redis":"ok","workers":{"media":"ok","publish":"ok"}}
@app.post("/api/auth/login")
def login(request:Request,form:OAuth2PasswordRequestForm=Depends(),db:Session=Depends(get_db)):
    client_ip=request.client.host if request.client else "unknown"
    normalized_email=normalize_email(form.username)
    key="mediaflow:login:"+__import__("hashlib").sha256(f"{client_ip}:{normalized_email}".encode()).hexdigest()
    redis=Redis.from_url(s.redis_url,socket_connect_timeout=2,socket_timeout=2)
    try:
        attempts=redis.incr(key)
        if attempts==1: redis.expire(key,s.login_rate_limit_window_seconds)
        if attempts>s.login_rate_limit_attempts:
            raise HTTPException(429,"Too many login attempts. Try again later.",headers={"Retry-After":str(s.login_rate_limit_window_seconds)})
    except RedisError:
        raise HTTPException(503,"Authentication rate limiter is unavailable")
    finally: redis.close()
    u=db.scalar(select(User).where(User.email==normalized_email))
    if not is_email_allowed(normalized_email,s) or not u or not u.is_active or not verify_password(form.password,u.password_hash): raise HTTPException(401,"Invalid login")
    # Successful authentication clears accumulated failed-attempt budget.
    try:
        redis=Redis.from_url(s.redis_url,socket_connect_timeout=2,socket_timeout=2)
        redis.delete(key)
        redis.close()
    except RedisError:
        pass
    return {"access_token":token_for(u.id),"token_type":"bearer"}
@app.get("/api/auth/me")
def me(u:User=Depends(current_user)): return {"id":u.id,"email":u.email}
@app.get("/api/settings/workflow-defaults",response_model=WorkflowDefaults)
def get_workflow_defaults(db:Session=Depends(get_db),u:User=Depends(current_user)):
    row=db.get(AppSetting,"workflow_defaults")
    if not row: return WorkflowDefaults()
    try: return WorkflowDefaults.model_validate_json(row.value)
    except ValueError:
        logger.warning("Stored workflow defaults are invalid; using schema defaults")
        return WorkflowDefaults()

@app.put("/api/settings/workflow-defaults",response_model=WorkflowDefaults)
def save_workflow_defaults(p:WorkflowDefaults,db:Session=Depends(get_db),u:User=Depends(current_user)):
    row=db.get(AppSetting,"workflow_defaults")
    if row: row.value=p.model_dump_json()
    else: db.add(AppSetting(key="workflow_defaults",value=p.model_dump_json()))
    db.commit()
    return p
@app.post("/api/videos",response_model=list[JobOut])
def submit(p:Submit,db:Session=Depends(get_db),u:User=Depends(current_user)):
    active_statuses = [Status.queued, Status.downloading, Status.drive_uploading, Status.metadata,
                       Status.awaiting_approval, Status.scheduled, Status.youtube_uploading, Status.paused]
    # Validate URL shape and resolve DNS before acquiring the per-user row lock.
    validated = []
    for raw in p.urls:
        url = validate_url(raw, resolve=False)
        host = __import__("urllib.parse", fromlist=["urlparse"]).urlparse(url).hostname
        path = __import__("urllib.parse", fromlist=["urlparse"]).urlparse(url).path.lower().rstrip("/")
        if (host or "").lower() == "fb.watch" or path.startswith("/share/v/"):
            url = resolve_fb_watch_video_url(url, s.ytdlp_egress_proxy, s.dns_timeout_seconds + 5)
            host = __import__("urllib.parse", fromlist=["urlparse"]).urlparse(url).hostname
        try:
            _resolve_host_bounded(host)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(422, "Unable to resolve source") from exc
        validated.append((url, raw.strip()))
    # Serialize only the short database section; no DNS/network waits under lock.
    db.scalar(select(User).where(User.id == u.id).with_for_update())
    existing_active = db.scalar(select(func.count()).select_from(VideoJob).where(
        VideoJob.user_id == u.id, VideoJob.status.in_(active_statuses))) or 0
    result=[]
    queued_ids=set()
    new_count=0
    for url, submitted_url in validated:
        key=url_hash(url)
        j=db.scalar(select(VideoJob).where(VideoJob.user_id==u.id,VideoJob.source_key==key,VideoJob.status.notin_([Status.failed,Status.cancelled])))
        if not j:
            if existing_active + new_count >= s.active_jobs_per_user:
                raise HTTPException(429, f"Active job limit reached ({s.active_jobs_per_user} per user). Wait for existing jobs to finish.")
            j=VideoJob(user_id=u.id,source_url=url,submitted_source_url=submitted_url,source_key=key,publishing_mode=p.publishing_mode,visibility=p.visibility,clipping_enabled=p.clipping_enabled,clip_target_minutes=p.target_minutes,clip_parts=p.parts,publish_interval_minutes=360);db.add(j);db.flush();new_count += 1
        if j.id not in queued_ids:
            result.append(j)
            queued_ids.add(j.id)
    db.commit()
    for j in result:
        if j.status==Status.queued: process_job.delay(j.id)
    return result
@app.get("/api/videos",response_model=list[JobOut])
def videos(db:Session=Depends(get_db),u:User=Depends(current_user)):
    return db.scalars(select(VideoJob).where(VideoJob.user_id==u.id).order_by(VideoJob.created_at.desc()).limit(250)).all()

@app.get("/api/calendar",response_model=list[CalendarItemOut])
def calendar(start:datetime|None=None,end:datetime|None=None,db:Session=Depends(get_db),u:User=Depends(current_user)):
    """Return the user's scheduled publishing items for the calendar window."""
    window_start=start or datetime.now(timezone.utc)
    if window_start.tzinfo is None:
        window_start=window_start.replace(tzinfo=timezone.utc)
    window_start=window_start.astimezone(timezone.utc)
    window_end=end or window_start+timedelta(days=31)
    if window_end.tzinfo is None:
        window_end=window_end.replace(tzinfo=timezone.utc)
    window_end=window_end.astimezone(timezone.utc)
    if window_end<=window_start:
        raise HTTPException(422,"Calendar end must be after start")
    rows=db.execute(select(VideoSegment,VideoJob).join(VideoJob,VideoSegment.job_id==VideoJob.id).where(
        VideoJob.user_id==u.id,
        VideoSegment.scheduled_at.is_not(None),
        VideoSegment.scheduled_at>=window_start,
        VideoSegment.scheduled_at<=window_end,
        VideoSegment.processing_status.in_(["scheduled","quota_wait","reconnect_wait","upload_retry","youtube_uploading","published"]),
    ).order_by(VideoSegment.scheduled_at,VideoSegment.segment_number)).all()
    return [{"segment_id":segment.id,"job_id":job.id,"segment_number":segment.segment_number,
             "total_segments":segment.total_segments,"title":segment.title,"source_title":job.title,
             "source_url":job.source_url,"processing_status":segment.processing_status,
             "scheduled_at":segment.scheduled_at,"duration":segment.duration,
             "youtube_url":segment.youtube_url,"drive_verified":segment.drive_verified}
            for segment,job in rows]

@app.patch("/api/calendar/{sid}")
def reschedule_calendar_item(sid:str,p:SegmentSchedule,db:Session=Depends(get_db),u:User=Depends(current_user)):
    segment=db.scalar(select(VideoSegment).join(VideoJob,VideoSegment.job_id==VideoJob.id).where(
        VideoSegment.id==sid,VideoJob.user_id==u.id).with_for_update())
    if not segment: raise HTTPException(404,"Calendar item not found")
    if segment.processing_status!="scheduled": raise HTTPException(409,"Only scheduled segments can be rescheduled")
    if p.scheduled_at.tzinfo is None or p.scheduled_at<=datetime.now(timezone.utc):
        raise HTTPException(422,"Future timezone-aware datetime required")
    segment.scheduled_at=p.scheduled_at.astimezone(timezone.utc)
    db.commit()
    return {"status":"rescheduled","scheduled_at":segment.scheduled_at}

@app.delete("/api/calendar/{sid}")
def cancel_calendar_item(sid:str,db:Session=Depends(get_db),u:User=Depends(current_user)):
    segment=db.scalar(select(VideoSegment).join(VideoJob,VideoSegment.job_id==VideoJob.id).where(
        VideoSegment.id==sid,VideoJob.user_id==u.id).with_for_update())
    if not segment: raise HTTPException(404,"Calendar item not found")
    if segment.processing_status!="scheduled": raise HTTPException(409,"Only scheduled segments can be cancelled")
    job=db.get(VideoJob,segment.job_id)
    segment.scheduled_at=None
    segment.processing_status="awaiting_approval"
    db.commit()
    if job: update_job_publication_state(db,job)
    return {"status":"cancelled"}

@app.patch("/api/videos/{jid}/clipping",response_model=JobOut)
def update_clipping(jid:str,p:ClippingConfig,db:Session=Depends(get_db),u:User=Depends(current_user)):
    job=db.scalar(select(VideoJob).where(VideoJob.id==jid,VideoJob.user_id==u.id))
    if not job: raise HTTPException(404,"Not found")
    if job.status not in {Status.queued,Status.paused}:
        raise HTTPException(409,"Clipping can only be changed before processing starts")
    job.clipping_enabled=p.enabled
    job.clip_target_minutes=p.target_minutes
    job.clip_parts=p.parts
    if p.enabled:
        job.status=Status.queued;job.error=None;db.commit();process_job.delay(job.id)
    else:
        job.status=Status.paused;job.stage="clipping_disabled";job.progress=0;db.commit()
    db.refresh(job)
    return job
@app.post("/api/videos/{jid}/approve")
def approve(jid:str,db:Session=Depends(get_db),u:User=Depends(current_user)):
    j=db.scalar(select(VideoJob).where(VideoJob.id==jid,VideoJob.user_id==u.id))
    if not j or j.status!=Status.awaiting_approval: raise HTTPException(409,"Not awaiting approval")
    approve_job.delay(j.id,u.id);return {"queued":True}
@app.post("/api/videos/{jid}/reject")
def reject(jid:str,db:Session=Depends(get_db),u:User=Depends(current_user)):
    j=db.scalar(select(VideoJob).where(VideoJob.id==jid,VideoJob.user_id==u.id))
    if not j: raise HTTPException(404,"Not found")
    if j.status != Status.awaiting_approval:
        raise HTTPException(409,"A job can only be rejected from the manual review state; reject individual segments otherwise")
    active_segment = db.scalar(select(VideoSegment.id).where(
        VideoSegment.job_id == jid, VideoSegment.processing_status != "awaiting_approval").limit(1))
    if active_segment:
        raise HTTPException(409,"At least one segment has already left manual review; reject remaining segments individually")
    published=db.scalar(select(VideoSegment.id).where(VideoSegment.job_id==jid,VideoSegment.youtube_video_id.is_not(None)).limit(1))
    if j.youtube_video_id or published: raise HTTPException(409,"One or more segments are already published; the entire job cannot be rejected")
    for segment in db.scalars(select(VideoSegment).where(VideoSegment.job_id==jid)).all():
        if segment.processing_status!="published":
            segment.processing_status="rejected"
            segment.progress=100
    j.error="Rejected by user";db.commit();update_job_publication_state(db,j);return {"status":"rejected"}
@app.post("/api/videos/{jid}/retry")
def retry(jid:str,db:Session=Depends(get_db),u:User=Depends(current_user)):
    j=db.scalar(select(VideoJob).where(VideoJob.id==jid,VideoJob.user_id==u.id))
    if not j or j.status!=Status.failed: raise HTTPException(409,"Only failed jobs can be retried")
    segment_level_state = db.scalar(select(VideoSegment.id).where(
        VideoSegment.job_id == jid,
        VideoSegment.processing_status.in_(["upload_retry", "thumbnail_retry", "youtube_processing", "youtube_uploading", "processing_failed"])
    ).limit(1))
    if segment_level_state:
        raise HTTPException(409,"A segment has its own upload or YouTube-processing state; retry or reject that segment instead of restarting the job")
    j.status=Status.queued;j.error=None;db.commit();process_job.delay(j.id);return {"queued":True}
@app.get("/api/events")
async def event_stream(request:Request,u:User=Depends(current_user)):
    """Poll bounded user state with a per-user Redis-backed connection cap."""
    import asyncio, uuid
    connection_id = str(uuid.uuid4())
    connection_key = f"mediaflow:sse:{u.id}"
    lease_ttl = max(120, 3 * s.events_poll_seconds)
    redis = Redis.from_url(s.redis_url, socket_connect_timeout=2, socket_timeout=2)
    try:
        acquire_script = """
        redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
        redis.call('ZADD', KEYS[1], ARGV[2], ARGV[3])
        local count = redis.call('ZCARD', KEYS[1])
        if count > tonumber(ARGV[4]) then
          redis.call('ZREM', KEYS[1], ARGV[3])
          return 0
        end
        redis.call('EXPIRE', KEYS[1], ARGV[5])
        return 1
        """
        now = int(time.time())
        allowed = redis.eval(acquire_script, 1, connection_key, now, now + lease_ttl, connection_id, s.sse_connections_per_user, lease_ttl)
        if not allowed:
            raise HTTPException(429, "Too many event-stream connections for this user")
    except RedisError:
        raise HTTPException(503, "Event-stream connection limiter is unavailable")
    finally:
        redis.close()

    async def generate():
        previous = None
        try:
            while not await request.is_disconnected():
                lease = Redis.from_url(s.redis_url, socket_connect_timeout=2, socket_timeout=2)
                try:
                    now = int(time.time())
                    lease.zremrangebyscore(connection_key, "-inf", now)
                    lease.zadd(connection_key, {connection_id: now + lease_ttl})
                    lease.expire(connection_key, lease_ttl)
                finally:
                    lease.close()
                with SessionLocal() as db:
                    jobs = db.scalars(select(VideoJob).where(VideoJob.user_id == u.id).order_by(VideoJob.created_at.desc()).limit(250)).all()
                    ids = [job.id for job in jobs]
                    segments = db.scalars(select(VideoSegment).where(VideoSegment.job_id.in_(ids)).order_by(VideoSegment.job_id, VideoSegment.segment_number)).all() if ids else []
                    grouped = {}
                    for seg in segments:
                        grouped.setdefault(seg.job_id, []).append({"id": seg.id, "status": seg.processing_status, "youtube_url": seg.youtube_url})
                    payload = [{"id": j.id, "status": j.status.value, "progress": j.progress, "stage": j.stage,
                                "error": j.error, "archived": j.archived, "youtube_url": j.youtube_url,
                                "segments": grouped.get(j.id, [])} for j in jobs]
                signature = json.dumps(payload, sort_keys=True, default=str)
                if signature != previous:
                    yield "event: update\ndata: " + signature + "\n\n"
                    previous = signature
                yield ": keep-alive\n\n"
                await asyncio.sleep(s.events_poll_seconds)
        finally:
            cleanup = Redis.from_url(s.redis_url, socket_connect_timeout=2, socket_timeout=2)
            try:
                cleanup.zrem(connection_key, connection_id)
                cleanup.zremrangebyscore(connection_key, "-inf", int(time.time()))
                if cleanup.zcard(connection_key) == 0:
                    cleanup.delete(connection_key)
            finally:
                cleanup.close()
    return StreamingResponse(generate(), media_type="text/event-stream",
        headers={"Cache-Control":"no-cache", "X-Accel-Buffering":"no", "Connection":"keep-alive"})


def _analytics_snapshot(db:Session,u:User):
    jobs=list(db.scalars(select(VideoJob).where(VideoJob.user_id==u.id).order_by(VideoJob.created_at)).all())
    counts:dict[str,int]={}
    for job in jobs:
        key=job.status.value if hasattr(job.status,"value") else str(job.status)
        counts[key]=counts.get(key,0)+1
    segments=list(db.scalars(select(VideoSegment).join(VideoJob,VideoSegment.job_id==VideoJob.id).where(VideoJob.user_id==u.id)).all())
    now=datetime.now(timezone.utc)
    daily=[]
    for offset in range(29,-1,-1):
        day=(now-timedelta(days=offset)).date()
        day_jobs=[j for j in jobs if j.created_at and j.created_at.date()==day]
        day_ids={j.id for j in day_jobs}
        daily.append({"date":day.isoformat(),"submitted":len(day_jobs),"published":sum(1 for j in day_jobs if j.status==Status.published),"failed":sum(1 for j in day_jobs if j.status==Status.failed),"segments":sum(1 for x in segments if x.job_id in day_ids)})
    published=counts.get("published",0)
    completed=published+counts.get("scheduled",0)+counts.get("awaiting_approval",0)
    return {"total":len(jobs),"counts":counts,"summary":{"segments":len(segments),"archived":sum(1 for j in jobs if j.archived),"published":published,"success_rate":round(published/len(jobs)*100,1) if jobs else 0,"average_progress":round(sum(j.progress or 0 for j in jobs)/len(jobs),1) if jobs else 0,"completed_pipeline":completed},"daily":daily}

@app.get("/api/stats")
def stats(db:Session=Depends(get_db),u:User=Depends(current_user)):
    return _analytics_snapshot(db,u)

@app.post("/api/analytics/ws-ticket")
def create_analytics_ws_ticket(u:User=Depends(current_user)):
    """Issue a single-use, 30-second WebSocket ticket; never expose the app JWT in a URL."""
    import hashlib, secrets
    ticket=secrets.token_urlsafe(32)
    key="mediaflow:ws-ticket:"+hashlib.sha256(ticket.encode()).hexdigest()
    redis=Redis.from_url(s.redis_url,socket_connect_timeout=2,socket_timeout=2)
    try:
        if not redis.set(key,u.id,nx=True,ex=30):
            raise HTTPException(503,"Could not issue analytics connection ticket")
    except RedisError:
        raise HTTPException(503,"Analytics authentication is temporarily unavailable")
    finally:
        redis.close()
    return {"ticket":ticket,"expires_in":30}


@app.websocket("/api/analytics/ws")
async def analytics_websocket(websocket:WebSocket):
    import hashlib
    ticket=websocket.query_params.get("ticket")
    user=None
    if ticket and len(ticket)<=256:
        key="mediaflow:ws-ticket:"+hashlib.sha256(ticket.encode()).hexdigest()
        redis=Redis.from_url(s.redis_url,socket_connect_timeout=2,socket_timeout=2)
        try:
            # GET + DEL in one Lua operation makes the ticket strictly single-use.
            user_id=redis.eval(
                "local v=redis.call('GET',KEYS[1]); if v then redis.call('DEL',KEYS[1]); end; return v",
                1,key)
        except RedisError:
            await websocket.close(code=1013,reason="Authentication service unavailable")
            return
        finally:
            redis.close()
        if isinstance(user_id,bytes):
            user_id=user_id.decode("utf-8","strict")
        if user_id:
            with SessionLocal() as db:
                user=db.get(User,user_id)
    if not user or not user.is_active:
        await websocket.close(code=1008,reason="Invalid or expired connection ticket")
        return
    await websocket.accept()
    previous=None
    try:
        while True:
            with SessionLocal() as db:
                payload=_analytics_snapshot(db,user)
            signature=json.dumps(payload,sort_keys=True,default=str)
            if signature!=previous:
                await websocket.send_text(signature)
                previous=signature
            await asyncio.sleep(max(2,s.events_poll_seconds))
    except WebSocketDisconnect:
        return
@app.get("/api/videos/{jid}/logs")
def logs(jid:str,db:Session=Depends(get_db),u:User=Depends(current_user)):
    j=db.scalar(select(VideoJob).where(VideoJob.id==jid,VideoJob.user_id==u.id))
    if not j: raise HTTPException(404,"Not found")
    return db.scalars(select(JobLog).where(JobLog.job_id==jid).order_by(JobLog.created_at)).all()

@app.get("/api/integrations/google/connect")
def google_connect(service:str,db:Session=Depends(get_db),u:User=Depends(current_user)):
    from google_auth_oauthlib.flow import Flow
    if not s.google_client_id or not s.google_client_secret:
        raise HTTPException(503,"Google OAuth credentials are not configured")
    if service not in {"drive", "youtube"}:
        raise HTTPException(422,"Unknown Google service")
    config={"web":{"client_id":s.google_client_id,"client_secret":s.google_client_secret,
      "auth_uri":"https://accounts.google.com/o/oauth2/auth",
      "token_uri":"https://oauth2.googleapis.com/token","redirect_uris":[s.google_redirect_uri]}}
    flow=Flow.from_client_config(config,scopes=google_oauth_scopes(service))
    flow.redirect_uri=s.google_redirect_uri
    url,state=flow.authorization_url(access_type="offline",include_granted_scopes="false",prompt="consent select_account")
    db.add(OAuthState(state=state,user_id=u.id,expires_at=datetime.now(timezone.utc)+timedelta(minutes=10)))
    db.merge(AppSetting(key="google_oauth_service:"+state,value=service))
    db.commit()
    return {"authorization_url":url}

@app.post("/api/integrations/google/{service}/disconnect")
def google_disconnect(service:str,db:Session=Depends(get_db),u:User=Depends(current_user)):
    if service not in {"drive","youtube"}:
        raise HTTPException(404,"Unknown Google integration")
    # Remove only the credential belonging to the selected integration.
    conn=db.scalar(select(OAuthConnection).where(OAuthConnection.user_id==u.id,OAuthConnection.provider=="google:"+service).with_for_update())
    if conn: db.delete(conn)
    db.merge(AppSetting(key="google_disabled:"+u.id+":"+service,value="true"))
    db.commit()
    return {"disconnected":True,"service":service,"scope":"service"}

@app.get("/api/integrations/google/status")
def google_status(db:Session=Depends(get_db),u:User=Depends(current_user)):
    from .publish_pause import publish_pause_status
    from .services.crypto import decrypt
    from .services.google import verify_google_services, google_destination_details
    providers={"drive_connected":False,"youtube_connected":False,"drive_error":None,"youtube_error":None,
               "drive_folder_name":None,"drive_folder_url":None,"youtube_channel_name":None,
               "youtube_channel_id":None,"analytics_connected":False,"analytics_error":None}
    for service in ("drive","youtube"):
        disabled=db.get(AppSetting,"google_disabled:"+u.id+":"+service)
        if disabled and disabled.value=="true":
            providers[service+"_error"]=service.title()+" is disconnected from this MediaFlow workspace."
            if service=="youtube": providers["analytics_error"]="YouTube is disconnected from this MediaFlow workspace."
            continue
        conn=db.scalar(select(OAuthConnection).where(OAuthConnection.user_id==u.id,OAuthConnection.provider=="google:"+service))
        if not conn: continue
        try:
            token_data=json.loads(decrypt(conn.encrypted_token))
            verified=verify_google_services(token_data,services={service})
            details=google_destination_details(token_data,s.google_drive_folder_id,services={service})
            if service=="drive":
                providers["drive_connected"]=verified["drive_connected"]
                providers["drive_error"]=verified["drive_error"]
                providers["drive_folder_name"]=details["drive_folder_name"]
                providers["drive_folder_url"]=details["drive_folder_url"]
            else:
                providers["youtube_connected"]=verified["youtube_connected"]
                providers["youtube_error"]=verified["youtube_error"]
                providers["youtube_channel_name"]=details["youtube_channel_name"]
                providers["youtube_channel_id"]=details["youtube_channel_id"]
                providers["analytics_connected"]=details["analytics_connected"]
                providers["analytics_error"]=details["analytics_error"]
        except Exception as exc:
            logger.warning("Google %s connection verification failed for user %s (%s)",service,u.id,type(exc).__name__)
            providers[service+"_error"]="Google "+service.title()+" credentials could not be refreshed. Reconnect "+service.title()+" and try again."
    pause=publish_pause_status(u.id)
    connected=bool(providers["drive_connected"] and providers["youtube_connected"])
    return {"connected":connected,"oauth_connected":connected,**providers,"reconnect_required":bool(pause["reconnect_required"]),
            "publishing_paused":bool(pause["paused"]),"pause_reason":pause["reason"],"retry_after_seconds":pause["retry_after_seconds"]}

@app.get("/api/integrations/google/callback")
def google_callback(code:str|None=None,state:str|None=None,error:str|None=None,
                    scope:str|None=None,db:Session=Depends(get_db)):
    from google_auth_oauthlib.flow import Flow
    from .services.crypto import encrypt,decrypt
    if not state:
        logger.warning("Google OAuth callback arrived without state")
        return RedirectResponse(url=s.frontend_origin.rstrip("/") + "/?google=error",status_code=303)
    # Lock and consume state before exchanging the code. Concurrent/replayed callbacks
    # cannot both redeem the same authorization response.
    record=db.scalar(select(OAuthState).where(OAuthState.state==state).with_for_update())
    if not record or record.expires_at < datetime.now(timezone.utc):
        if record:
            db.delete(record)
            db.commit()
        logger.warning("Google OAuth callback rejected an invalid or expired state")
        return RedirectResponse(url=s.frontend_origin.rstrip("/") + "/?google=error",status_code=303)
    user_id=record.user_id
    db.delete(record)
    service_setting=db.get(AppSetting,"google_oauth_service:"+state)
    authorized_service=service_setting.value if service_setting else None
    if service_setting: db.delete(service_setting)
    db.commit()
    if error:
        logger.info("Google OAuth consent was not completed for user %s (provider error: %s)",user_id,error[:80])
        return RedirectResponse(url=s.frontend_origin.rstrip("/") + "/?google=error",status_code=303)
    if not code:
        logger.warning("Google OAuth callback contained neither a code nor a provider error for user %s",user_id)
        return RedirectResponse(url=s.frontend_origin.rstrip("/") + "/?google=error",status_code=303)
    if authorized_service not in {"drive","youtube"}:
        logger.warning("Google OAuth callback rejected missing or invalid service state for user %s",user_id)
        return RedirectResponse(url=s.frontend_origin.rstrip("/") + "/?google=error",status_code=303)
    if not s.google_client_id or not s.google_client_secret:
        logger.error("Google OAuth credentials are not configured")
        return RedirectResponse(url=s.frontend_origin.rstrip("/") + "/?google=error",status_code=303)
    config={"web":{"client_id":s.google_client_id,"client_secret":s.google_client_secret,
      "auth_uri":"https://accounts.google.com/o/oauth2/auth",
      "token_uri":"https://oauth2.googleapis.com/token","redirect_uris":[s.google_redirect_uri]}}
    flow=Flow.from_client_config(config,scopes=google_oauth_scopes(authorized_service),state=state)
    flow.redirect_uri=s.google_redirect_uri
    from .services.google_transport import (
        apply_google_callback_scope,
        disable_google_oauth_environment_proxy,
    )
    disable_google_oauth_environment_proxy(flow)
    apply_google_callback_scope(flow, scope)
    try:
        flow.fetch_token(code=code)
        credentials=flow.credentials
        # Google may omit refresh_token on a repeat authorization. Preserve the
        # previously stored refresh token rather than replacing it with null.
        # Serialize multiple independent consent windows for the same account,
        # including the first connection where no OAuthConnection row exists yet.
        db.scalar(select(User).where(User.id==user_id).with_for_update())
        provider="google:"+authorized_service
        conn=db.scalar(select(OAuthConnection).where(
            OAuthConnection.user_id==user_id,OAuthConnection.provider==provider).with_for_update())
        token_data=json.loads(credentials.to_json())
        if conn and not token_data.get("refresh_token"):
            previous=json.loads(decrypt(conn.encrypted_token))
            if previous.get("refresh_token"):
                token_data["refresh_token"]=previous["refresh_token"]
        token_json=json.dumps(token_data)
        if conn:
            conn.encrypted_token=encrypt(token_json)
        else:
            db.add(OAuthConnection(user_id=user_id,provider=provider,encrypted_token=encrypt(token_json)))
        db.merge(AppSetting(key="google_disabled:"+user_id+":"+authorized_service,value="false"))
        db.commit()
    except Exception as exc:
        db.rollback()
        # Do not log exception text or traceback: OAuth libraries can include request
        # details. The callback URL and authorization code must never enter logs.
        logger.warning("Google OAuth token exchange or persistence failed for user %s (%s)",
                       user_id,type(exc).__name__)
        return RedirectResponse(url=s.frontend_origin.rstrip("/") + "/?google=error",status_code=303)
    from .publish_pause import clear_reconnect_required
    try:
        clear_reconnect_required(user_id)
        paused_jobs=db.scalars(select(VideoJob).where(VideoJob.user_id==user_id,VideoJob.status==Status.paused,VideoJob.stage=="google_reconnect")).all()
        for job in paused_jobs:
            process_job.delay(job.id)
        dispatch_scheduled.delay()
    except Exception as exc:
        logger.warning("Google OAuth succeeded but job resume dispatch failed for user %s (%s)",
                       user_id,type(exc).__name__)
    return RedirectResponse(url=s.frontend_origin.rstrip("/") + "/?google=connected",status_code=303)


@app.get("/api/videos/{jid}/segments",response_model=list[SegmentOut])
def segments(jid:str,db:Session=Depends(get_db),u:User=Depends(current_user)):
    job=db.scalar(select(VideoJob).where(VideoJob.id==jid,VideoJob.user_id==u.id))
    if not job: raise HTTPException(404,"Not found")
    return db.scalars(select(VideoSegment).where(VideoSegment.job_id==jid).order_by(VideoSegment.segment_number)).all()

@app.post("/api/videos/{jid}/segments/{sid}/resolve-unconfirmed")
def resolve_unconfirmed_upload(jid:str,sid:str,p:UnconfirmedResolution,db:Session=Depends(get_db),u:User=Depends(current_user)):
    segment=db.scalar(select(VideoSegment).where(VideoSegment.id==sid,VideoSegment.job_id==jid))
    if not segment or not db.scalar(select(VideoJob).where(VideoJob.id==jid,VideoJob.user_id==u.id)):
        raise HTTPException(404,"Segment not found")
    if segment.processing_status!="publish-unconfirmed" or not segment.upload_unconfirmed:
        raise HTTPException(409,"Segment is not awaiting upload confirmation")
    if p.youtube_video_id:
        segment.youtube_video_id=p.youtube_video_id
        segment.youtube_url="https://www.youtube.com/watch?v="+p.youtube_video_id
        segment.youtube_resumable_uri=None; segment.youtube_resumable_progress=0
        segment.upload_unconfirmed=False; segment.processing_status="youtube_processing"
        db.commit()
        verify_segment_processing_task.delay(segment.id)
        return {"status":"verification_queued"}
    if not p.confirmed_absent:
        raise HTTPException(422,"Provide the existing YouTube video ID, or confirm that you checked YouTube Studio and no upload exists")
    segment.upload_unconfirmed=False; segment.youtube_resumable_uri=None; segment.youtube_resumable_progress=0
    segment.processing_status="scheduled"; segment.scheduled_at=datetime.now(timezone.utc)
    db.commit()
    dispatch_scheduled.delay()
    return {"status":"retry_queued"}

@app.post("/api/videos/{jid}/segments/{sid}/approve")
def approve_one_segment(jid:str,sid:str,db:Session=Depends(get_db),u:User=Depends(current_user)):
    from .tasks import approve_segment
    segment=db.scalar(select(VideoSegment).where(VideoSegment.id==sid,VideoSegment.job_id==jid))
    if not segment or not db.scalar(select(VideoJob).where(VideoJob.id==jid,VideoJob.user_id==u.id)):
        raise HTTPException(404,"Segment not found")
    if segment.processing_status!="awaiting_approval": raise HTTPException(409,"Segment is not awaiting approval")
    approve_segment.delay(segment.id,u.id)
    return {"queued":True}

@app.patch("/api/videos/{jid}/segments/{sid}/metadata",response_model=SegmentOut)
def update_segment_metadata(jid:str,sid:str,p:SegmentMetadata,db:Session=Depends(get_db),u:User=Depends(current_user)):
    segment=db.scalar(select(VideoSegment).where(VideoSegment.id==sid,VideoSegment.job_id==jid))
    if not segment or not db.scalar(select(VideoJob).where(VideoJob.id==jid,VideoJob.user_id==u.id)):
        raise HTTPException(404,"Segment not found")
    if segment.processing_status not in {"awaiting_approval","scheduled"}: raise HTTPException(409,"Segment metadata is locked")
    metadata_values = {"title": segment.title, "description": segment.description,
        "hashtags": segment.hashtags or [], "tags": segment.tags or [],
        "category_id": segment.category_id or "22"}
    metadata_values.update(p.model_dump(exclude_unset=True))
    normalized = normalize_youtube_metadata(metadata_values, segment.segment_number, segment.total_segments)
    for key in ("title", "description", "hashtags", "tags", "category_id"):
        setattr(segment, key, normalized[key])
    if p.thumbnail_text is not None:
        segment.thumbnail_text = p.thumbnail_text
    db.commit();db.refresh(segment);return segment

@app.post("/api/videos/{jid}/segments/{sid}/schedule")
def schedule_segment(jid:str,sid:str,p:SegmentSchedule,db:Session=Depends(get_db),u:User=Depends(current_user)):
    segment=db.scalar(select(VideoSegment).where(VideoSegment.id==sid,VideoSegment.job_id==jid).with_for_update())
    job=db.scalar(select(VideoJob).where(VideoJob.id==jid,VideoJob.user_id==u.id))
    if not segment or not job:
        raise HTTPException(404,"Segment not found")
    if segment.processing_status!="awaiting_approval": raise HTTPException(409,"Segment is not awaiting approval")
    if p.scheduled_at.tzinfo is None or p.scheduled_at<=datetime.now(timezone.utc): raise HTTPException(422,"Future timezone-aware datetime required")
    segment.scheduled_at=p.scheduled_at.astimezone(timezone.utc);segment.processing_status="scheduled"
    db.commit();update_job_publication_state(db,job);return {"status":"scheduled"}

@app.post("/api/videos/{jid}/segments/{sid}/retry")
def retry_segment(jid:str,sid:str,db:Session=Depends(get_db),u:User=Depends(current_user)):
    segment=db.scalar(select(VideoSegment).where(VideoSegment.id==sid,VideoSegment.job_id==jid).with_for_update())
    job=db.scalar(select(VideoJob).where(VideoJob.id==jid,VideoJob.user_id==u.id))
    if not segment or not job:
        raise HTTPException(404,"Segment not found")
    if segment.processing_status=="thumbnail_retry" and segment.youtube_video_id:
        verify_segment_processing_task.delay(segment.id)
        return {"queued":True,"scope":"youtube_thumbnail"}
    if segment.processing_status=="upload_retry":
        if segment.youtube_video_id:
            raise HTTPException(409,"This segment already has a YouTube video ID; use its processing verification instead of uploading again")
        segment.processing_status="approved"
        if segment.scheduled_at is None: segment.scheduled_at=datetime.now(timezone.utc)
        db.commit();update_job_publication_state(db,job);dispatch_scheduled.delay()
        return {"queued":True,"scope":"youtube_upload"}
    if job.status==Status.failed and segment.processing_status not in {"published","rejected","processing_failed"}:
        segment_level_state = db.scalar(select(VideoSegment.id).where(
            VideoSegment.job_id == jid,
            VideoSegment.processing_status.in_(["upload_retry", "thumbnail_retry", "youtube_processing", "youtube_uploading", "processing_failed"])
        ).limit(1))
        if segment_level_state:
            raise HTTPException(409,"Retry or reject the segment with the active upload/processing state before retrying the processing pipeline")
        if not job.media_path or not Path(job.media_path).is_file():
            raise HTTPException(409,"The retained source is unavailable; this segment cannot be rebuilt")
        segment.processing_status="planned"
        job.status=Status.queued;job.error=None;db.commit();process_job.delay(job.id)
        return {"queued":True,"scope":"segment_pipeline","reuses_validated_segments":True}
    raise HTTPException(409,"This segment is not currently retryable")


@app.post("/api/videos/{jid}/segments/{sid}/reject")
def reject_one_segment(jid: str, sid: str, db: Session = Depends(get_db), u: User = Depends(current_user)):
    segment = db.scalar(select(VideoSegment).where(VideoSegment.id == sid, VideoSegment.job_id == jid).with_for_update())
    job = db.scalar(select(VideoJob).where(VideoJob.id == jid, VideoJob.user_id == u.id))
    if not segment or not job:
        raise HTTPException(404, "Segment not found")
    if segment.processing_status not in {"awaiting_approval", "scheduled", "approved", "upload_retry", "thumbnail_retry", "processing_failed"}:
        raise HTTPException(409, "This segment cannot be rejected while an upload or processing operation is active")
    segment.processing_status = "rejected"
    segment.progress = 100
    db.commit()
    update_job_publication_state(db, job)
    return {"status": "rejected", "segment_id": segment.id}


# Avoid stale app shells after deployments and OAuth redirects; hashed assets
# remain cacheable, while the entry document must always be revalidated.
@app.middleware("http")
async def revalidate_frontend_entry(request:Request,call_next):
    response=await call_next(request)
    if request.url.path in {"/","/index.html"}:
        response.headers["Cache-Control"]="no-cache, no-store, must-revalidate"
    return response

# The Railway API image also contains the production Vite build. Mount this
# after every API route so /api/* (and /health) keep their normal precedence.
_FRONTEND_DIST = Path(__file__).resolve().parents[1] / "frontend_dist"
if _FRONTEND_DIST.is_dir():
    app.mount("/", StaticFiles(directory=_FRONTEND_DIST, html=True), name="frontend")
