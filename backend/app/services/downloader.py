import json,hashlib,subprocess,shutil,re
from pathlib import Path
import yt_dlp
from ..config import get_settings
from .egress import validate_source_url_egress
def _safe_component(value, label):
    value=str(value or "")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", value):
        raise ValueError(f"Invalid {label} for media path")
    return value


def download(job_id,url,user_id=None):
    s=get_settings()
    safe_job_id=_safe_component(job_id, "job ID")
    # New work is physically separated by owner as well as job. The legacy
    # fallback keeps direct callers and previously queued tasks compatible.
    if user_id is None:
        folder=Path(s.media_root)/safe_job_id
    else:
        folder=Path(s.media_root)/"users"/_safe_component(user_id, "user ID")/"jobs"/safe_job_id
    folder.mkdir(parents=True,exist_ok=True)
    # Preflight every source hostname; the mandatory proxy repeats DNS/IP checks
    # for each redirect and CDN request, preventing redirect-based SSRF.
    validate_source_url_egress(url, s.dns_timeout_seconds)
    in_flight_bytes={}
    reserve=int(s.min_free_disk_gb*1024**3)
    def check_disk_reserve():
        free=shutil.disk_usage(folder).free
        if free < reserve:
            raise RuntimeError(f"Insufficient disk space: {free} bytes free; {reserve} bytes must remain available")
    # Refuse to begin a potentially large download when the configured free-space
    # reserve is already exhausted. The progress hook checks it again continuously.
    check_disk_reserve()
    def enforce_download_limit(status):
        if status.get("status") == "downloading":
            filename=str(status.get("filename") or status.get("tmpfilename") or "current-format")
            downloaded=int(status.get("downloaded_bytes") or 0)
            total=int(status.get("total_bytes") or status.get("total_bytes_estimate") or 0)
            in_flight_bytes[filename]=max(downloaded,total)
            check_disk_reserve()
            # Separate audio/video formats are summed, not checked independently.
            if sum(in_flight_bytes.values())>s.max_download_bytes:
                raise yt_dlp.utils.DownloadError(f"Combined download exceeds MAX_DOWNLOAD_BYTES ({s.max_download_bytes} bytes)")
    if not s.ytdlp_egress_proxy:
        raise RuntimeError("Worker egress proxy is required; refusing direct yt-dlp network access")
    opts={"proxy":s.ytdlp_egress_proxy,"format":"bestvideo*+bestaudio/best","merge_output_format":"mp4","outtmpl":str(folder/"%(title).150B.%(ext)s"),"restrictfilenames":True,"windowsfilenames":True,
          "noplaylist":True,"quiet":True,"retries":10,"fragment_retries":10,"extractor_retries":10,"retry_sleep_functions": {
              "http": lambda attempt: min(60, 2 ** max(0, attempt - 1)),
              "fragment": lambda attempt: min(30, 2 ** max(0, attempt - 1)),
              "file_access": lambda attempt: min(15, 2 ** max(0, attempt - 1))},
          "file_access_retries":5,"socket_timeout":30,"max_filesize":s.max_download_bytes,"progress_hooks":[enforce_download_limit]}
    if s.download_rate_limit_bytes: opts["ratelimit"]=s.download_rate_limit_bytes
    if s.ytdlp_cookies_file: opts["cookiefile"]=s.ytdlp_cookies_file
    with yt_dlp.YoutubeDL(opts) as ydl:
        info=ydl.extract_info(url,download=True); file=Path(ydl.prepare_filename(info))
    if not file.exists():
        merged = file.with_suffix(".mp4")
        if merged.exists():
            file = merged
        else:
            candidates=[p for p in folder.iterdir() if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov", ".m4v"}]
            if not candidates: raise RuntimeError("Downloaded media file not found")
            file=max(candidates,key=lambda p:p.stat().st_size)
    if file.suffix.lower()!=".mp4":
        target=folder/f"{file.stem}.mp4"
        subprocess.run(["ffmpeg","-y","-i",str(file),"-c","copy","-movflags","+faststart",str(target)],check=True,capture_output=True,timeout=900)
        file=target
    if file.stat().st_size>s.max_download_bytes: raise RuntimeError("Media exceeds configured size limit")
    thumb=folder/"thumbnail.jpg"
    subprocess.run(["ffmpeg","-y","-ss","1","-i",str(file),"-frames:v","1",str(thumb)],check=True,capture_output=True,timeout=120)
    probe=subprocess.run(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(file)],check=True,capture_output=True,text=True,timeout=45)
    data=json.loads(probe.stdout); stream=next((x for x in data["streams"] if x.get("codec_type")=="video"),{})
    h=hashlib.sha256()
    with file.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk)
    return {"media_path":str(file),"thumbnail_path":str(thumb),"title":str(info.get("title") or "")[:100] or None,"source_description":str(info.get("description") or "")[:20000] or None,"duration":int(float(data["format"].get("duration",0))),
      "width":stream.get("width"),"height":stream.get("height"),"codec":stream.get("codec_name"),
      "bitrate":int(data["format"].get("bit_rate",0) or 0),"file_size":file.stat().st_size,"checksum":h.hexdigest()}
