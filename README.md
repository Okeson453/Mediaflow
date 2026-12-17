# MediaFlow Automation

Release 1.2.9 accepts Facebook share-video URLs such as `https://www.facebook.com/share/v/.../` and resolves them through the controlled Facebook egress proxy before downloading. When Facebook provides a post description, it remains the authoritative concise YouTube description; AI generates supporting metadata without replacing it. The release also namespaces new worker media under `MEDIA_ROOT/users/{user_id}/jobs/{job_id}`. Database records, OAuth credentials, logs, publishing state, and filesystem working directories are owner-scoped; PostgreSQL, Redis, worker capacity, and provider quotas remain shared infrastructure. Existing jobs with legacy paths remain recoverable. Each new video can be divided into 1–20 balanced parts from the dashboard; existing jobs without a saved part count retain the legacy 20–25 minute planner. Automatic queued parts are enforced at a six-hour cadence.

For a controlled Railway deployment, set `ALLOWED_USER_EMAILS` to a comma-separated list of approved email addresses and set `SHARED_LOGIN_PASSWORD` to a long random password. On startup, each listed email is provisioned as a separate user account; users log in with their own email and the shared password. Email matching is case-insensitive. This mode is convenient for a trusted team but weaker than unique passwords or invitation-based registration because one leaked password affects every allowlisted account.

Facebook video URL → authorized download → FFmpeg segmentation → Google Drive clip archive → transcript-grounded DeepSeek metadata → per-clip review/scheduling → independent YouTube uploads.

Use only media you own or are authorized to download and republish. The application does not bypass DRM, access controls, or platform restrictions.

## Processing contract

1. Validate the Facebook URL, resolve supported Facebook share links, and download the source to the shared persistent media volume. The source filename is derived from the source video title. The original remains on the worker’s persistent local media volume while processing and recovery are possible.
2. Inspect duration, video/audio codecs, resolution, frame rate, and file size with FFprobe.
3. Plan sequential segments using a 20-minute default target and a configurable 20–25-minute target. The planner preserves the full source timeline without gaps or overlaps. Where a mathematically valid 20–25-minute partition is impossible, it keeps normal target-sized clips and permits a shorter final remainder or balances the clips as appropriate.
4. FFmpeg prefers stream copy only when the source codec and both segment boundaries are compatible and the resulting duration/resolution verify. Otherwise it transcodes to H.264 or H.265, preserves dimensions, uses passthrough frame timing for VFR, and encodes synchronized AAC audio. Every output is probed, duration-checked, resolution-checked, checksummed with SHA-256, and given an independent JPEG thumbnail.
5. The worker caches a local transcript of the original audio using the open-source `faster-whisper` CPU model. Each segment receives only transcript text overlapping its own source time range. Visual metadata is disabled by default. If explicitly enabled with `VISUAL_METADATA_ENABLED=true` and `deepseek-flash`, representative JPEG frames are sent to DeepSeek Vision. Titles, descriptions, tags, hashtags, and thumbnail-text suggestions are grounded in transcript evidence; sampled visuals are opt-in. Metadata is normalized consistently at generation, manual edit, and upload; hashtags are appended once at upload time, tags stay within YouTube's serialized budget, and category IDs are allowlisted. Thumbnails use FFmpeg's representative-frame filter, are cropped to 1280×720, and are capped at 2 MiB; a channel eligibility 403 skips only the thumbnail, not the accepted video. The model is instructed not to infer events between frames. Set `TRANSCRIPTION_ENABLED=false` to disable local transcription; keep `VISUAL_METADATA_ENABLED=false` unless visual data sharing is explicitly approved. Source descriptions and transcript text are delimited as untrusted data, common email/phone/card-like identifiers are redacted by default, and provider calls can be disabled with `DEEPSEEK_ENABLED=false`. `DEEPSEEK_MONTHLY_REQUEST_BUDGET` caps monthly calls using Redis.
6. Google Drive receives one folder per original source, with `videos`, `thumbnails`, and `metadata` subfolders. **Only generated clips, clip thumbnails, and metadata sidecars are uploaded by default. The original full-length video is never uploaded.** Each Drive artifact has a stable idempotency key in `appProperties`, is independently verified, and its remote ID is persisted.
7. Manual mode leaves each segment awaiting approval. Automatic mode schedules parts in source order using the configured interval; later parts are not dispatched while an earlier part remains incomplete. Each segment has independent progress, metadata, retry, approval, rejection, scheduling, and publication state.
8. YouTube uploads use resumable sessions. The upload-session URI is encrypted at rest; progress is persisted every 3 seconds or 32 MiB, and immediately when a resumable URI changes, rather than committing every chunk. A restarted worker queries Google for the authoritative upload offset before resuming, rather than blindly creating a duplicate. The returned YouTube ID is stored before server-side processing verification. A segment is marked published only after YouTube reports successful processing.
9. The original source, segment files, thumbnails, transcript cache, and metadata sidecars remain on local storage until every segment is Drive-verified and the publishing workflow reaches a terminal state. Cleanup runs after `ORIGINAL_RETENTION_HOURS`.

## Duration examples and edge cases

- A 2h25m source at a 20-minute target becomes six 20-minute clips and one 25-minute clip.
- A 26-minute source becomes a 20-minute clip plus a 6-minute final remainder; forcing two 13-minute clips would be less useful.
- When target-sized clips plus the remainder would exceed 25 minutes, the planner balances the number of clips while preserving the complete timeline.
- A source shorter than 25 minutes remains one independent clip.

## Run locally

1. Copy `.env.example` to `.env`.
2. Replace the app/JWT secrets and bootstrap admin password. Set `TOKEN_ENCRYPTION_KEY` to a Fernet key for legacy compatibility. For rotation, configure `TOKEN_ENCRYPTION_KEYS` as a JSON object mapping key IDs to Fernet keys and set `TOKEN_ENCRYPTION_ACTIVE_KEY_ID` to the new key ID. Keep old keys available until `cd backend && PYTHONPATH=. python -m app.rotate_tokens` completes; then remove retired keys in a later deployment.
3. Configure Google OAuth credentials, enable Google Drive API and YouTube Data API v3, and configure the exact HTTPS redirect URI for production. By default the app requests the narrower `drive.file` scope and creates its folders in Drive root. If you set an existing `GOOGLE_DRIVE_FOLDER_ID`, enable `GOOGLE_DRIVE_FULL_ACCESS=true` if that folder is not already accessible to the app; this requests the broader Drive scope and may require OAuth verification. Reconnect Google after changing scopes.
4. Configure `DEEPSEEK_API_KEY` only if you approve sending redacted transcript/source-description text to DeepSeek. Visual frames are disabled by default; enable them explicitly only after approving that data sharing. `DEEPSEEK_ENABLED=false` is an immediate provider kill switch and `DEEPSEEK_MONTHLY_REQUEST_BUDGET` limits monthly requests. The speech model is open source and runs locally; its initial model download requires network access. The default `base` model uses CPU int8 inference. Set `YTDLP_COOKIES_FILE` only when authorized Facebook content requires an exported browser cookie file; mount that file read-only into the worker container at the configured path (see the commented Compose volume example).
5. Attach persistent storage at `/data/media` to the worker. The API does not need this volume; the worker stores the source, generated clips, transcript cache, and Whisper model cache there. Keep one worker replica unless all workers use the same shared filesystem.
6. Run `docker compose up --build`.
7. Dashboard: `http://localhost:5173`; API documentation: `http://localhost:8000/docs`.

The Compose worker runs two Celery consumers in one container sharing `/data/media`: one `media` consumer (concurrency 1) and one `publish` consumer (concurrency 2). `FFMPEG_THREADS` controls per-task FFmpeg threads. Measure CPU, memory, and disk throughput before increasing concurrency. PostgreSQL stores durable job/segment state; database sessions set 5-second row-lock and 60-second statement timeouts. Submit requests resolve Facebook hostnames in a shared, fixed-size DNS thread pool with a per-host timeout before taking the per-user database lock. Publishing attempts without resumable progress are capped at eight before operator intervention.

## Important environment settings

| Setting | Default | Purpose |
|---|---:|---|
| `CLIPPING_ENABLED` | `true` | Enables the segment-first pipeline |
| `CLIP_MIN_MINUTES` | `20` | Preferred minimum clip length |
| `CLIP_MAX_MINUTES` | `25` | Maximum planned clip length |
| `CLIP_TARGET_MINUTES` | `20` | Default target; user can select 20–25 |
| `MAX_DOWNLOAD_BYTES` | `21474836480` | Maximum source download size; raise for long/high-bitrate media |
| `FFMPEG_CONCURRENCY` | `1` | Legacy setting; V1.2.1 uses fixed media/publish queue consumers |
| `FFMPEG_THREADS` | `2` | FFmpeg threads per worker task |
| `MIN_FREE_DISK_GB` | `5` | Free-space reserve before processing |
| `TRANSCRIPTION_ENABLED` | `true` | Local speech transcription for segment metadata |
| `VISUAL_METADATA_ENABLED` | `false` | Opt in to sending sampled segment frames to DeepSeek Vision (`deepseek-flash`) |
| `DEEPSEEK_ENABLED` | `true` | Provider kill switch; `false` forces manual-review fallback metadata |
| `DEEPSEEK_MONTHLY_REQUEST_BUDGET` | `1000` | Redis-backed monthly generation request cap |
| `DEEPSEEK_REDACT_PII` | `true` | Redact common email, phone, and card-like identifiers before provider calls |
| `OAUTH_STATE_RETENTION_DAYS` | `2` | Retention window for expired OAuth state records |
| `JOB_LOG_RETENTION_DAYS` | `90` | Operational job-log retention before cleanup |
| `WHISPER_MODEL` | `base` | faster-whisper model (`tiny`, `base`, `small`, etc.) |
| `WHISPER_DEVICE` | `cpu` | Transcription device |
| `WHISPER_COMPUTE_TYPE` | `int8` | CPU-friendly quantization |
| `WHISPER_CACHE_DIR` | `/data/media/models` | Persistent local model cache |
| `PUBLISH_INTERVAL_MINUTES` | `360` | Enforced interval between automatic parts (six hours) |
| `ORIGINAL_RETENTION_HOURS` | `24` | Retention after all segment workflows finish |
| `CELERY_VISIBILITY_TIMEOUT_SECONDS` | `43200` | Redis visibility timeout; task hard limits must remain lower |
| `MEDIA_TASK_SOFT_LIMIT_SECONDS` / `MEDIA_TASK_HARD_LIMIT_SECONDS` | `21600` / `22200` | Media task execution limits |
| `PUBLISH_TASK_SOFT_LIMIT_SECONDS` / `PUBLISH_TASK_HARD_LIMIT_SECONDS` | `3600` / `3900` | Publishing and verification execution limits |
| `YOUTUBE_PROCESSING_TIMEOUT_SECONDS` | `30` | Synchronous processing wait before async verification takes over |
| `YOUTUBE_UPLOAD_QUOTA_UNITS` | `1750` | Configurable per-insert quota reservation estimate |
| `ACTIVE_JOBS_PER_USER` | `5` | Maximum active jobs per account |
| `SSE_CONNECTIONS_PER_USER` | `3` | Maximum simultaneous event streams per account |
| `DNS_TIMEOUT_SECONDS` | `5` | Maximum URL host-resolution wait |
| `DOWNLOAD_RATE_LIMIT_BYTES` | `0` | Optional yt-dlp bandwidth cap; `0` disables the cap |

The 20 GB download default accommodates many multi-hour sources; raise it for higher-bitrate media and provision enough persistent disk. Processing needs temporary space for the source plus generated clips and model cache.

## API

- `POST /api/videos` — submit one or more Facebook URLs.
- `GET /api/videos` — list jobs.
- `GET /api/videos/{job_id}/segments` — inspect segment state and progress.
- `PATCH /api/videos/{job_id}/clipping` — enable/disable clipping before processing and update the target duration; disabled jobs remain paused and do not download or upload the original.
- `POST /api/videos/{job_id}/approve` — approve all waiting segments in source order.
- `POST /api/videos/{job_id}/segments/{segment_id}/approve` — approve one segment.
- `PATCH /api/videos/{job_id}/segments/{segment_id}/metadata` — edit metadata before publication.
- `POST /api/videos/{job_id}/segments/{segment_id}/schedule` — schedule one segment.
- `POST /api/videos/{job_id}/segments/{segment_id}/reject` — reject one segment.
- `POST /api/videos/{job_id}/segments/{segment_id}/retry` — resume a failed YouTube upload, retry a thumbnail, or reprocess a failed segment without re-downloading healthy artifacts.
- `POST /api/videos/{job_id}/retry` — retry a failed job-level download/transcription/segmentation/archive stage while reusing validated segment artifacts.
- `GET /api/events` — authenticated server-sent updates.

## Database migrations

API startup runs `alembic upgrade head`. Migration `0004_segment_transcript_upload_session` adds per-segment progress, processing method, transcript text, thumbnail suggestion, and resumable YouTube session state. Migration `0007_thumbnail_attempts` tracks the bounded thumbnail retry count. Legacy original-Drive columns remain for compatibility but are not used by the pipeline.

## Validation

Run:

```bash
cd backend
PYTHONPATH=. pytest -q
python -m compileall -q app alembic
```

Tests cover segmentation planning, transcript scoping/cache behavior, segment retry semantics, Drive idempotency contracts, automatic publication ordering, URL validation, and existing helper behavior. FFmpeg smoke tests should be run in the same image used for deployment.

## Deployment and operational gates

For Railway, deploy the API, worker, and scheduler services; the API image builds and serves the React frontend at the same public URL, so no separate frontend service is required. Provision PostgreSQL and Redis, and attach persistent `/data/media` storage to the worker. Set the same database and Redis URLs on all backend services. Keep one worker replica until the media pipeline is moved to shared object storage. The worker needs FFmpeg, enough CPU/RAM for the selected Whisper model, and persistent disk. See `deploy/railway-services.md`.

This source package cannot verify live Facebook extraction, Google OAuth consent/refresh, Drive upload, YouTube quota/processing, or public playback without the owner's provider credentials and staging accounts. Validate those flows before unattended publishing. Also configure HTTPS, database backups, secret rotation, monitoring, provider quota alerts, rate limiting, and a tested restore process before production.

Transcript grounding improves spoken-content specificity but does not provide visual scene understanding. A silent or mostly visual segment will still receive conservative metadata; do not represent transcript-derived metadata as proof of what appears on screen. Manual review remains recommended for high-stakes or unattended publishing.


## YouTube API quota and upload visibility (V1.1)

YouTube Data API `videos.insert` consumes 1,600 units before thumbnail and processing-status requests. MediaFlow reserves a configurable 1,750 units per new upload as a conservative allowance; with a 10,000-unit daily project quota, plan for approximately five to six uploads per day, subject to actual API usage and quota allocation. Uploads beyond remaining quota must wait for quota reset; immediate retries cannot bypass it. Google may restrict API uploads to private visibility for projects that have not completed the applicable YouTube API compliance audit. MediaFlow stores the requested visibility, but effective visibility is determined by Google's project eligibility and API response. Verify actual privacy status in YouTube Studio. Request quota extension or complete the required audit before planning higher-volume public publishing.

## Long downloads and size limits

`MAX_DOWNLOAD_BYTES` is enforced by yt-dlp's advisory maximum, a progress hook checking observed and estimated bytes during transfer, and a final post-download check for merged formats.


MediaFlow reserves YouTube upload quota centrally in Redis before starting a new `videos.insert` operation. With the defaults of 10,000 daily units and 1,750 units per upload, at most six new uploads are admitted per `America/Los_Angeles` quota day. Remaining clips enter `quota_wait` and are released by the scheduler after the 00:05 Pacific safety reset (including PST/PDT transitions). Resumable uploads with a persisted session do not reserve a second new-upload charge. Configure `YOUTUBE_DAILY_QUOTA_UNITS` and `YOUTUBE_UPLOAD_QUOTA_UNITS` to match the actual Google Cloud project quota and current API pricing.


After each YouTube insert, MediaFlow records the effective `privacyStatus` returned by the API and raises a visible job warning if Google applies a different visibility than requested (for example, private visibility for an API project subject to audit restrictions). The actual status should still be confirmed in YouTube Studio.


## V1.2.1 operational fixes

- YouTube upload quota reservations are bucketed by the `America/Los_Angeles` calendar day (midnight Pacific), including daylight-saving transitions.
- Railway healthchecks belong only on the API service (`/health`); do not assign HTTP healthchecks to Celery Worker or Scheduler services.
- The API trusts only the configured `CLIENT_IP_HEADER` for login-rate-limit client identity (leave it empty for direct/local deployments; set it to `X-Real-IP` on Railway only after verifying ingress overwrites that header). Ensure Railway ingress overwrites this header and do not expose the API through an untrusted direct path.
- `yt-dlp` is pinned to `2026.12.6` in the dependency files and should be refreshed regularly as Facebook extraction changes.
- DeepSeek metadata requests retry transient provider failures up to three times with exponential backoff; if vision still fails, generation retries without frames, then uses a deterministic transcript-grounded fallback flagged for manual review.
- The Docker Compose frontend uses the production Nginx image; dependencies are installed at image build time, not on every container start.
- API, Worker, Scheduler and Nginx runtime processes drop root privileges (backend UID/GID 10001; frontend UID/GID 101).
- Google `invalid_grant` and missing refresh credentials produce a typed reconnect-required state; the dashboard exposes a reconnect action and OAuth callback wakes paused work.
- Video titles and descriptions are normalized immediately before `videos.insert`; descriptions are truncated by UTF-8 bytes, not character count.
- Source post descriptions are persisted and supplied to DeepSeek as context for metadata regeneration.
- Facebook submission accepts direct video/watch/reel links and rejects profile, page and collection URLs before a worker is queued.

### Publishing recovery

Quota exhaustion pauses all publishing until 00:05 Pacific time; provider user-rate-limit errors pause publishing for ten minutes. Network failures are counted per user over a two-minute window and trigger a ten-minute account-scoped pause only after three failures; an isolated transport error schedules a segment retry without stopping other users. Google reconnect state is also scoped per user, and reconnecting resumes only that user’s jobs. Permanent YouTube errors are not retried. Revoked Google refresh credentials trigger a reconnect-required dashboard state for the affected user; reconnecting Google clears only that user’s reconnect-required state and wakes only that user’s paused jobs.

Before the final YouTube resumable chunk, MediaFlow persists an `upload_unconfirmed` guard. An ambiguous 404/410 during finalization is held for manual review to prevent duplicate videos. Check YouTube Studio and either provide the existing video ID or explicitly confirm that no video was created before allowing a new upload.

The backend image runs as UID 10001 and the frontend Nginx process runs as UID 101. The entrypoint prepares `/data/media` ownership and drops privileges. `APP_ENV` defaults to `production`; explicitly set `APP_ENV=development` and use a local HTTP Google redirect URI only for local development. Run `pip-audit -r backend/requirements-prod.txt` as part of the release gate and resolve or document findings before production.

### V1.2.1 reliability controls

Celery uses a 12-hour Redis visibility timeout, task-specific soft/hard execution limits, and expiring Beat dispatch entries. DeepSeek retries transient failures three times and falls back to deterministic, transcript-grounded metadata that is held for manual review. yt-dlp uses ten extractor/download/fragment retries, a 30-second socket timeout, and an optional `DOWNLOAD_RATE_LIMIT_BYTES` cap. Disk reserve is checked before download and during progress updates. API admission is bounded by `ACTIVE_JOBS_PER_USER`, `SSE_CONNECTIONS_PER_USER`, and `DNS_TIMEOUT_SECONDS`. Drive and YouTube resumable chunk requests use provider-client retries; Drive video upload URI/progress is encrypted/persisted for resume.


## V1.2.2 metadata and thumbnail safeguards

The same `normalize_youtube_metadata()` function runs during DeepSeek generation, manual PATCH edits, and immediately before the YouTube insert. It removes model-supplied part suffixes, adds a correct suffix only when a job has multiple segments, sanitizes/deduplicates hashtags (five maximum), enforces a 480-character serialized tag budget, validates category IDs, and removes single-segment “Part 1 of 1” wording. Hashtags are appended to the description once, at upload time, after the body has been truncated to preserve the UTF-8 byte limit. The YouTube insert explicitly sets `selfDeclaredMadeForKids=false`.

Thumbnail upload failure is independent of video publication: a channel eligibility 403 permanently skips the thumbnail, other failures are retried at most three times, and the existing YouTube video ID is never discarded. FFmpeg selects a representative frame with its `thumbnail` filter, outputs a 1280×720 crop, and progressively re-encodes until the JPEG is at most 2 MiB. `thumbnail_text` remains a suggestion in metadata; no text overlay is rendered.


## Worker egress hardening (V1.2.4)

Docker Compose isolates the worker on an internal-only network. The worker has no direct outbound route. `yt-dlp` is pinned to the Facebook-only Squid gateway (`deploy/egress/squid.conf`), which permits HTTPS destinations under `facebook.com`, `facebook.net`, `fb.com`, `fb.watch`, `fbcdn.net`, and `fbsbx.com`. Squid resolves each destination itself and denies private, loopback, link-local, reserved, documentation, multicast, and other special-use IPv4/IPv6 ranges before connecting. Redirects are evaluated as new requests; unexpected hosts and blocked DNS destinations fail closed. A separate worker-integration Squid gateway (`deploy/egress/squid-worker.conf`) permits only the Google/YouTube, DeepSeek, and speech-model download domains needed by the worker. It applies the same destination-IP restrictions. `yt-dlp` cannot use that broader gateway; it receives the Facebook-only proxy explicitly. The downloader also resolves and validates the initial Facebook hostname against the approved suffix family and requires all returned addresses to be globally routable. Facebook `fb.watch` short links are resolved through the same controlled proxy before deduplication; the final redirect must be an approved Facebook video URL. FFmpeg/FFprobe receive only local media paths.

Do not attach the worker to `outbound_net` or remove either proxy setting. Deployments outside Docker Compose (including Railway) must provide two controlled HTTP CONNECT proxies: a Facebook-only proxy for `YTDLP_EGRESS_PROXY` and a provider-only proxy configured through `HTTP_PROXY`/`HTTPS_PROXY`. Both must enforce the same destination-IP policy; the Compose network isolation is not automatically reproduced by Railway.

The frontend retains its bearer token in `localStorage` in this release, so the Nginx frontend adds a restrictive CSP (`script-src 'self'`, no objects, no inline scripts), plus nosniff/referrer/permissions headers. Do not add raw HTML rendering. Prometheus metrics are exposed at `/metrics` only when `PROMETHEUS_METRICS_TOKEN` is configured and supplied as a Bearer token. Alert rules are in `deploy/observability/alerts.yml`. JSON worker event logs include job/segment identifiers where available.

CI is defined in `.github/workflows/ci.yml`; Dependabot is configured in `.github/dependabot.yml`. The CI workflow is configured for backend tests, Python compilation, Alembic migrations, frontend typecheck/build, dependency audits, and Docker builds. Registry-dependent jobs must be observed on GitHub; they were not executed locally in this environment. npm and Python transitive lockfiles still need to be generated and committed from a network-enabled dependency-resolution environment; do not treat pinned top-level requirements as a complete transitive lock.


### V1.2.5 security and operations notes

- Facebook URLs are canonicalized to the stable video ID for `/watch`, `/videos`, `/video`, and `/reel` forms. The original submitted URL is retained in `submitted_source_url` for audit. `fb.watch` short links are resolved through the controlled proxy and canonicalized from the approved final video URL.
- Resumable upload progress is persisted at most every 3 seconds or 32 MiB, and immediately when the resumable session URI changes. Final upload state is still committed durably.
- Google reconnect, publishing pause, and network-failure Redis state is scoped by `user_id`; a reconnect only resumes that user's paused jobs. YouTube quota reservations remain separately coordinated by the API project.
- OAuth ciphertexts are key-version-prefixed. Preserve old Fernet keys during a rotation and run the rotation command before retiring them.
- Expired OAuth states and job logs older than `JOB_LOG_RETENTION_DAYS` are cleaned hourly.
- `VISUAL_METADATA_ENABLED=false` is the privacy-preserving default.
- A dependency lockfile could not be regenerated in this build environment because package registry DNS was unavailable; do not use `npm ci` until `frontend/package-lock.json` is generated and committed from a network-enabled environment. CI currently uses `npm install` for this reason.
