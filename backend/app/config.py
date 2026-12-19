import ipaddress
from functools import lru_cache
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from urllib.parse import urlsplit


def sqlalchemy_database_url(url: str) -> str:
    """Use psycopg 3 for provider URLs that omit an explicit SQLAlchemy driver."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


class Settings(BaseSettings):
    model_config=SettingsConfigDict(env_file=".env",extra="ignore")
    app_env:str="production"
    app_secret_key:str=Field(min_length=24)
    jwt_secret:str=Field(min_length=24)
    jwt_expire_minutes:int=720
    login_rate_limit_attempts:int=5
    login_rate_limit_window_seconds:int=300
    client_ip_header:str=""
    events_poll_seconds:int=10
    bootstrap_admin_email:str="admin@example.com"
    bootstrap_admin_password:str|None=None
    allowed_user_emails:str|None=None
    shared_login_password:str|None=None
    database_url:str="postgresql+psycopg://mediaflow:mediaflow@db:5432/mediaflow"
    redis_url:str="redis://redis:6379/0"
    media_root:str="/data/media"
    max_download_bytes:int=21474836480
    ytdlp_cookies_file:str|None=None
    ytdlp_egress_proxy:str="http://fb-egress-proxy:3128"
    prometheus_metrics_token:str|None=None
    token_encryption_key:str|None=None
    token_encryption_keys:str|None=None
    token_encryption_active_key_id:str="v1"
    google_client_id:str|None=None
    google_client_secret:str|None=None
    google_redirect_uri:str="http://localhost:8000/api/integrations/google/callback"
    google_drive_folder_id:str|None=None
    google_drive_full_access:bool=False
    deepseek_api_key:str|None=None
    deepseek_base_url:str="https://api.deepseek.com"
    deepseek_model:str="deepseek-flash"
    deepseek_enabled:bool=True
    deepseek_monthly_request_budget:int=1000
    deepseek_redact_pii:bool=True
    frontend_origin:str="http://localhost:5173"
    timezone:str="Africa/Lagos"
    clipping_enabled:bool=True
    clip_min_minutes:int=20
    clip_max_minutes:int=25
    clip_target_minutes:int=20
    ffmpeg_concurrency:int=1
    ffmpeg_threads:int=2
    min_free_disk_gb:float=5.0
    publish_interval_minutes:int=30
    original_retention_hours:int=24
    youtube_daily_quota_units:int=10000
    youtube_upload_quota_units:int=1750
    youtube_processing_timeout_seconds:int=30
    celery_visibility_timeout_seconds:int=43200
    media_task_soft_limit_seconds:int=21600
    media_task_hard_limit_seconds:int=22200
    publish_task_soft_limit_seconds:int=3600
    publish_task_hard_limit_seconds:int=3900
    active_jobs_per_user:int=5
    sse_connections_per_user:int=3
    dns_timeout_seconds:int=5
    download_rate_limit_bytes:int=0
    youtube_processing_poll_seconds:int=10
    transcription_enabled:bool=True
    visual_metadata_enabled:bool=False
    whisper_model:str="base"
    whisper_device:str="cpu"
    whisper_compute_type:str="int8"
    whisper_cache_dir:str="/data/media/models"
    oauth_state_retention_days:int=2
    job_log_retention_days:int=90

    @model_validator(mode="after")
    def validate_production_secrets(self):
        if not (0 < self.clip_min_minutes <= self.clip_target_minutes <= self.clip_max_minutes <= 60):
            raise ValueError("Clip duration settings must satisfy 0 < minimum <= target <= maximum <= 60")
        if self.ffmpeg_concurrency < 1 or self.ffmpeg_threads < 1:
            raise ValueError("FFmpeg concurrency and thread counts must be positive")
        if self.login_rate_limit_attempts < 1 or self.login_rate_limit_window_seconds < 1 or self.events_poll_seconds < 3:
            raise ValueError("Authentication and event-stream limits must be positive (events polling >= 3s)")
        if self.app_env == "production" and not self.ytdlp_egress_proxy:
            raise ValueError("YTDLP_EGRESS_PROXY is required in production; worker downloads must use the egress gateway")
        if self.max_download_bytes < 1 or self.min_free_disk_gb < 0 or self.original_retention_hours < 0:
            raise ValueError("Download limit, disk reserve, and retention settings are invalid")
        if self.youtube_daily_quota_units < 1 or self.youtube_upload_quota_units < 1 or self.youtube_upload_quota_units > self.youtube_daily_quota_units:
            raise ValueError("YouTube quota limits must be positive and each upload must fit the daily allowance")
        if (self.celery_visibility_timeout_seconds < 3600 or
            self.media_task_soft_limit_seconds < 1 or self.media_task_hard_limit_seconds <= self.media_task_soft_limit_seconds or
            self.publish_task_soft_limit_seconds < 1 or self.publish_task_hard_limit_seconds <= self.publish_task_soft_limit_seconds or
            self.media_task_hard_limit_seconds >= self.celery_visibility_timeout_seconds or
            self.publish_task_hard_limit_seconds >= self.celery_visibility_timeout_seconds):
            raise ValueError("Celery visibility and task time limits are invalid")
        if self.active_jobs_per_user < 1 or self.sse_connections_per_user < 1 or self.dns_timeout_seconds < 1 or self.download_rate_limit_bytes < 0:
            raise ValueError("Request concurrency, DNS timeout, and bandwidth settings are invalid")
        if self.deepseek_monthly_request_budget < 0 or self.oauth_state_retention_days < 1 or self.job_log_retention_days < 1:
            raise ValueError("Provider budget and retention settings are invalid")
        if self.youtube_processing_timeout_seconds < 1 or self.youtube_processing_poll_seconds < 1:
            raise ValueError("YouTube processing verification timeouts must be positive")
        if self.app_env.lower() == "production":
            placeholders={"replace-with-long-random-secret", "replace-with-another-long-random-secret"}
            if self.app_secret_key in placeholders or self.jwt_secret in placeholders:
                raise ValueError("APP_SECRET_KEY and JWT_SECRET must be replaced with unique random values")
            if not self.bootstrap_admin_password or self.bootstrap_admin_password in {"change-this-now", "replace-with-a-unique-strong-password"}:
                raise ValueError("BOOTSTRAP_ADMIN_PASSWORD must be explicitly configured in production")
            if not self.token_encryption_key:
                raise ValueError("TOKEN_ENCRYPTION_KEY is required in production for OAuth token storage")
            if not self.google_redirect_uri.startswith("https://"):
                raise ValueError("GOOGLE_REDIRECT_URI must use HTTPS in production")
            frontend = urlsplit(self.frontend_origin.strip())
            frontend_host = (frontend.hostname or "").lower().rstrip(".")
            try:
                frontend_ip = ipaddress.ip_address(frontend_host)
            except ValueError:
                frontend_ip = None
            if (frontend.scheme != "https" or not frontend_host or frontend.username or frontend.password or
                frontend_host == "localhost" or frontend_host.endswith(".localhost") or
                (frontend_ip is not None and not frontend_ip.is_global)):
                raise ValueError("FRONTEND_ORIGIN must be a public, non-loopback HTTPS origin in production; localhost is not allowed")
            if frontend.path not in {"", "/"} or frontend.query or frontend.fragment:
                raise ValueError("FRONTEND_ORIGIN must contain only the public site origin")
        if self.allowed_user_emails and not self.shared_login_password:
            raise ValueError("SHARED_LOGIN_PASSWORD is required when ALLOWED_USER_EMAILS is configured")
        if self.shared_login_password and len(self.shared_login_password) < 12:
            raise ValueError("SHARED_LOGIN_PASSWORD must be at least 12 characters")
        return self

@lru_cache
def get_settings(): return Settings()
