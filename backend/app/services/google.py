from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
import hashlib
import time
from google.oauth2.credentials import Credentials
from .google_transport import google_api_http
CHUNK=8*1024*1024

def _google_service(name, token):
    credentials = Credentials.from_authorized_user_info(token)
    return build(name, "v2" if name == "youtubeAnalytics" else "v3", http=google_api_http(credentials), cache_discovery=False)


def verify_google_services(token, services=None):
    """Verify only the APIs authorized by this service-specific credential."""
    services=set(services or {"drive","youtube"})
    result={"drive_connected":False,"youtube_connected":False,"drive_error":None,"youtube_error":None}
    if "drive" in services:
        try:
            drive=_google_service("drive",token)
            drive.files().list(pageSize=1,fields="files(id)").execute()
            result["drive_connected"]=True
        except Exception as exc:
            result["drive_error"]=_connection_error(exc)
    if "youtube" in services:
        try:
            youtube=_google_service("youtube",token)
            channels=youtube.channels().list(part="id",mine=True,maxResults=1).execute()
            result["youtube_connected"]=bool(channels.get("items"))
            if not result["youtube_connected"]:
                result["youtube_error"]="No YouTube channel is available for this Google account."
        except Exception as exc:
            result["youtube_error"]=_connection_error(exc)
    return result


def google_destination_details(token, configured_folder_id=None, services=None):
    services=set(services or {"drive","youtube"})
    result={"drive_folder_name":None,"drive_folder_url":None,"youtube_channel_name":None,
            "youtube_channel_id":None,"analytics_connected":False,"analytics_error":None}
    if "drive" in services:
        try:
            drive=_google_service("drive",token)
            if configured_folder_id:
                folder=drive.files().get(fileId=configured_folder_id,fields="id,name,mimeType,webViewLink").execute()
                result["drive_folder_name"]=folder.get("name") or "Configured Drive folder"
                result["drive_folder_url"]=folder.get("webViewLink") or "https://drive.google.com/drive/folders/"+folder["id"]
            else:
                result["drive_folder_name"]="My Drive (root)"
                result["drive_folder_url"]="https://drive.google.com/drive/my-drive"
        except Exception:
            pass
    if "youtube" in services:
        try:
            youtube=_google_service("youtube",token)
            channels=youtube.channels().list(part="id,snippet",mine=True,maxResults=1).execute().get("items",[])
            if channels:
                result["youtube_channel_id"]=channels[0].get("id")
                result["youtube_channel_name"]=(channels[0].get("snippet") or {}).get("title")
        except Exception:
            pass
        try:
            analytics=_google_service("youtubeAnalytics",token)
            from datetime import date,timedelta
            end=date.today()-timedelta(days=2)
            start=end-timedelta(days=7)
            analytics.reports().query(ids="channel==MINE",startDate=start.isoformat(),
                                      endDate=end.isoformat(),metrics="views").execute()
            result["analytics_connected"]=True
        except Exception as exc:
            result["analytics_error"]=_connection_error(exc)
    return result

def _connection_error(exc):
    status = getattr(getattr(exc, "resp", None), "status", None)
    if status == 401:
        return "Google authorization expired or was revoked. Reconnect Google."
    if status == 403:
        return "Google denied this API access. Check OAuth scopes and enabled APIs."
    return "Google service could not be reached. Try again shortly."

class DriveUploadSessionExpired(RuntimeError):
    """Drive resumable session expired and idempotency lookup found no object."""
def drive_upload(token,path,name,folder_id=None):
    svc=_google_service("drive",token)
    body={"name":name,"mimeType":"video/mp4"}
    if folder_id: body["parents"]=[folder_id]
    req=svc.files().create(body=body,media_body=MediaFileUpload(path,mimetype="video/mp4",chunksize=CHUNK,resumable=True),fields="id,name,size,mimeType,md5Checksum")
    result=None
    while result is None: _,result=req.next_chunk(num_retries=5)
    if not result or not result.get("id"): raise RuntimeError("Drive did not return a file ID")
    check=svc.files().get(fileId=result["id"],fields="id,size,mimeType,md5Checksum").execute()
    import os
    if int(check.get("size",0))!=os.path.getsize(path): raise RuntimeError("Drive size verification failed")
    return check
from ..youtube_metadata import sanitize_youtube_text as _youtube_text, normalize_youtube_metadata

class UploadSessionExpired(RuntimeError):
    """A resumable session expired before the final chunk was attempted."""


def youtube_upload(token,path,metadata,visibility,thumbnail=None,resumable_uri=None,resumable_progress=0,on_resumable_progress=None,on_final_chunk=None):
    if visibility not in {"public","unlisted","private"}: raise ValueError("Invalid visibility")
    yt=_google_service("youtube",token)
    normalized = normalize_youtube_metadata(metadata, metadata.get("segment_number", 1), metadata.get("total_segments", 1), append_hashtags=True)
    title = _youtube_text(normalized["title"])[:100]
    desc = _youtube_text(normalized["description"], 4900)
    body={"snippet":{"title":title,"description":desc,"tags":normalized["tags"],"categoryId":normalized["category_id"]},
          "status":{"privacyStatus":visibility,"selfDeclaredMadeForKids":False}}
    req=yt.videos().insert(part="snippet,status",body=body,media_body=MediaFileUpload(path,mimetype="video/mp4",chunksize=CHUNK,resumable=True))
    if resumable_uri:
        req.resumable_uri = resumable_uri
        req.resumable_progress = int(resumable_progress or 0)
        # Force a server-side status query before sending bytes: a worker may have
        # died after Google accepted a chunk but before its progress commit.
        req._in_error_state = True
    result=None
    last_uri = resumable_uri
    last_progress = int(resumable_progress or 0)
    final_chunk_started = False
    media_size = int(req.resumable.size() or 0)
    while result is None:
        current_progress = int(getattr(req, "resumable_progress", 0) or 0)
        chunk_size = int(getattr(req, "resumable_chunksize", CHUNK) or CHUNK)
        if media_size and current_progress + chunk_size >= media_size and not final_chunk_started:
            final_chunk_started = True
            if on_final_chunk:
                on_final_chunk()
        try:
            _,result=req.next_chunk(num_retries=5)
        except Exception as exc:
            status = getattr(getattr(exc, "resp", None), "status", None)
            if status in {404, 410}:
                if final_chunk_started:
                    from ..publish_errors import UploadUnconfirmed
                    raise UploadUnconfirmed("YouTube resumable session expired during finalization; verify YouTube Studio before retrying") from exc
                raise UploadSessionExpired("YouTube resumable session expired before the final chunk") from exc
            raise
        current_uri = getattr(req, "resumable_uri", None)
        current_progress = int(getattr(req, "resumable_progress", 0) or 0)
        if on_resumable_progress and (current_uri != last_uri or current_progress != last_progress):
            on_resumable_progress(current_uri, current_progress)
            last_uri, last_progress = current_uri, current_progress
    vid=result.get("id") if result else None
    if not vid: raise RuntimeError("YouTube returned no video ID")
    thumbnail_error=None
    if thumbnail:
        try:
            yt.thumbnails().set(videoId=vid,media_body=MediaFileUpload(thumbnail,mimetype="image/jpeg")).execute()
        except Exception as exc:
            # Video publication is durable; unsupported channel eligibility is terminal.
            status = getattr(getattr(exc, "resp", None), "status", None)
            thumbnail_error = ("PERMANENT_403: " if status == 403 else "") + str(exc)[:780]
    # A returned video ID only confirms that YouTube accepted the upload. Poll for
    # processing, but return the durable ID even if processing exceeds this worker's
    # wait window; a separate verifier resumes without uploading the video again.
    from ..config import get_settings
    settings=get_settings()
    deadline=time.monotonic()+settings.youtube_processing_timeout_seconds
    processing_status="processing"
    while True:
        try:
            response=yt.videos().list(part="status,processingDetails",id=vid).execute()
        except Exception:
            # The upload ID is already known. Defer verification rather than losing
            # that ID and accidentally uploading a second copy on a network retry.
            processing_status="verification_pending"
            break
        items=response.get("items",[])
        if not items:
            processing_status="verification_pending"
            break
        item=items[0]
        upload_status=item.get("status",{}).get("uploadStatus")
        raw_processing_status=item.get("processingDetails",{}).get("processingStatus")
        processing_status=raw_processing_status or upload_status or "processing"
        if upload_status in {"failed","rejected","deleted"} or raw_processing_status in {"failed","terminated"}:
            processing_status="failed"
            break
        if upload_status == "processed" and raw_processing_status in {None,"succeeded"}:
            processing_status="succeeded"
            break
        if time.monotonic() >= deadline:
            break
        time.sleep(max(1,settings.youtube_processing_poll_seconds))
    return {"id":vid,"url":"https://www.youtube.com/watch?v="+vid,
            "processing_status":processing_status,"thumbnail_error":thumbnail_error,
            "effective_visibility":(result.get("status") or {}).get("privacyStatus")}


def youtube_processing_status(token, video_id):
    yt=_google_service("youtube",token)
    response=yt.videos().list(part="status,processingDetails",id=video_id).execute()
    items=response.get("items",[])
    if not items:
        raise RuntimeError("YouTube video resource was not found during processing verification")
    item=items[0]
    upload_status=item.get("status",{}).get("uploadStatus")
    processing_status=item.get("processingDetails",{}).get("processingStatus")
    if upload_status in {"failed","rejected","deleted"} or processing_status in {"failed","terminated"}:
        return "failed"
    return "succeeded" if upload_status == "processed" and processing_status in {None,"succeeded"} else (processing_status or upload_status or "processing")


def youtube_set_thumbnail(token, video_id, thumbnail):
    yt=_google_service("youtube",token)
    return yt.thumbnails().set(videoId=video_id,media_body=MediaFileUpload(thumbnail,mimetype="image/jpeg")).execute()

def drive_create_folder(token,name,parent_id=None):
    svc=_google_service("drive",token)
    body={"name":name,"mimeType":"application/vnd.google-apps.folder"}
    if parent_id: body["parents"]=[parent_id]
    return svc.files().create(body=body,fields="id,name,mimeType").execute()
def drive_upload_file(token,path,name,parent_id,mime_type,idempotency_key=None,on_progress=None,resumable_uri=None,resumable_progress=0,on_resumable_progress=None):
    svc=_google_service("drive",token)
    # A task can be killed after Drive accepts bytes but before the database commit.
    # appProperties let the retry discover and verify the same remote object.
    if idempotency_key:
        safe_key = str(idempotency_key).replace("\\", "\\\\").replace("'", "\\'")
        query = f"'{parent_id}' in parents and trashed=false and appProperties has {{ key='mediaflow_key' and value='{safe_key}' }}"
        matches = svc.files().list(q=query, fields="files(id,name,size,mimeType,md5Checksum,appProperties)", pageSize=5).execute().get("files", [])
        if matches:
            verified = matches[0]
            import os
            if int(verified.get("size", 0)) != os.path.getsize(path):
                drive_verification_failures.inc(); log_event("drive_verification_failed", provider="google_drive", status="size_mismatch")
                raise RuntimeError(f"Existing Drive object size mismatch for {name}")
            if verified.get("mimeType") != mime_type:
                drive_verification_failures.inc(); log_event("drive_verification_failed", provider="google_drive", status="mime_mismatch")
                raise RuntimeError(f"Existing Drive object MIME type mismatch for {name}")
            digest = hashlib.md5()
            with open(path, "rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            if verified.get("md5Checksum") and verified["md5Checksum"].lower() != digest.hexdigest():
                drive_verification_failures.inc(); log_event("drive_verification_failed", provider="google_drive", status="checksum_mismatch")
                raise RuntimeError(f"Existing Drive object checksum mismatch for {name}")
            return verified
    body={"name":name,"parents":[parent_id]}
    if idempotency_key:
        body["appProperties"]={"mediaflow_key":str(idempotency_key)}

    def make_request(uri=None, progress=0):
        request=svc.files().create(body=body,
           media_body=MediaFileUpload(path,mimetype=mime_type,chunksize=CHUNK,resumable=True),
           fields="id,name,size,mimeType,md5Checksum")
        if uri:
            request.resumable_uri = uri
            request.resumable_progress = int(progress or 0)
            request._in_error_state = True
        return request

    req=make_request(resumable_uri,resumable_progress)
    result=None
    last_uri=resumable_uri
    last_progress=int(resumable_progress or 0)
    restarted_expired_session=False
    while result is None:
        current_progress = int(getattr(req, "resumable_progress", 0) or 0)
        current_chunk = int(getattr(req, "resumable_chunksize", CHUNK) or CHUNK)
        media_size = int(req.resumable.size() or 0)
        final_chunk_started = bool(media_size and current_progress + current_chunk >= media_size)
        try:
            status,result=req.next_chunk(num_retries=5)
        except Exception as exc:
            status_code=getattr(getattr(exc,"resp",None),"status",None)
            # Before the final chunk, an expired session can safely restart. Once
            # finalization begins, leave the idempotency key/session intact so the
            # next task attempt can discover a completed Drive object before retry.
            if status_code in {404,410} and final_chunk_started:
                # The idempotency lookup at function entry found no completed object;
                # discard the stale session so the next attempt creates a fresh one.
                if on_resumable_progress:
                    on_resumable_progress(None, 0)
                raise DriveUploadSessionExpired("Drive resumable session expired during finalization; no completed object was found") from exc
            if status_code in {404,410} and not restarted_expired_session:
                restarted_expired_session=True
                req=make_request()
                last_uri=None
                last_progress=0
                if on_resumable_progress:
                    on_resumable_progress(None,0)
                continue
            raise
        current_uri=getattr(req,"resumable_uri",None)
        current_progress=int(getattr(req,"resumable_progress",0) or 0)
        if on_resumable_progress and (current_uri != last_uri or current_progress != last_progress):
            on_resumable_progress(current_uri,current_progress)
            last_uri,last_progress=current_uri,current_progress
        if status is not None and on_progress:
            on_progress(int(status.resumable_progress), int(status.total_size or 0))
    if not result or not result.get("id"): raise RuntimeError(f"Drive upload failed for {name}")
    verified=svc.files().get(fileId=result["id"],fields="id,size,mimeType,md5Checksum").execute()
    import os
    if int(verified.get("size",0))!=os.path.getsize(path):
        drive_verification_failures.inc(); log_event("drive_verification_failed", provider="google_drive", status="size_mismatch")
        raise RuntimeError(f"Drive size verification failed for {name}")
    if verified.get("mimeType") != mime_type:
        drive_verification_failures.inc(); log_event("drive_verification_failed", provider="google_drive", status="mime_mismatch")
        raise RuntimeError(f"Drive MIME type verification failed for {name}")
    digest=hashlib.md5()
    with open(path,"rb") as stream:
        for block in iter(lambda:stream.read(1024*1024),b""): digest.update(block)
    remote_md5=verified.get("md5Checksum")
    if remote_md5 and remote_md5.lower()!=digest.hexdigest():
        drive_verification_failures.inc(); log_event("drive_verification_failed", provider="google_drive", status="checksum_mismatch")
        raise RuntimeError(f"Drive checksum verification failed for {name}")
    return verified


def drive_get_or_create_folder(token,name,parent_id=None):
    svc=_google_service("drive",token)
    safe_name=name.replace("\\", "\\\\").replace("'", "\\'")
    query=f"name='{safe_name}' and mimeType='application/vnd.google-apps.folder' and trashed=false"
    if parent_id: query += f" and '{parent_id}' in parents"
    found=svc.files().list(q=query,fields="files(id,name)",pageSize=10).execute().get("files",[])
    if found: return found[0]
    body={"name":name,"mimeType":"application/vnd.google-apps.folder"}
    if parent_id: body["parents"]=[parent_id]
    return svc.files().create(body=body,fields="id,name,mimeType").execute()
