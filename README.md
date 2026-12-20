# MediaFlow Automation

MediaFlow Automation turns authorized Facebook video links into reviewed, scheduled, and independently published YouTube segments. It provides per-user data isolation while sharing PostgreSQL, Redis, worker capacity, storage, and provider quotas across the deployment.

The Railway deployment uses one public API service. That service builds and serves the React dashboard and FastAPI backend from the same origin, so a separate frontend deployment is not required.

## What it does

- Accepts Facebook watch, reel, video, `fb.watch`, and supported `/share/v/.../` links.
- Resolves share links through a controlled Facebook egress proxy.
- Downloads and validates the original media with `yt-dlp`, FFmpeg, and FFprobe.
- Divides each source into an exact number of balanced parts selected in the dashboard.
- Archives generated clips, thumbnails, and metadata in Google Drive.
- Preserves Facebook descriptions when available.
- Generates concise supporting metadata with optional DeepSeek and local transcription.
- Supports manual approval or automatic scheduling.
- Publishes queued segments at an enforced six-hour interval.
- Uses resumable Google Drive and YouTube uploads for large files.
- Keeps upload progress and recovery state in PostgreSQL.
- Provides retry and manual-review states for ambiguous or interrupted uploads.
- Isolates each user's jobs, OAuth connections, logs, publishing state, and media namespace.

## Architecture

| Component | Responsibility |
|---|---|
| API | FastAPI application, authentication, dashboard hosting, URL validation, job admission, OAuth callbacks, and health checks |
| Worker | Facebook downloads, FFmpeg processing, transcription, Drive uploads, YouTube uploads, and recovery tasks |
| Scheduler | Celery Beat dispatch for scheduled segments and maintenance jobs |
| PostgreSQL | Users, jobs, segments, OAuth state, upload progress, logs, and durable workflow state |
| Redis | Celery broker, rate limits, event state, quotas, and short-lived coordination data |
| React dashboard | Login, URL submission, part selection, review, scheduling, retries, and publishing status |

The Worker runs separate `media` and `publish` Celery consumers in one container. Both consumers use the same persistent `/data/media` volume. Keep one Worker replica unless all replicas use shared storage.

## User accounts and isolation

Set `ALLOWED_USER_EMAILS` to a comma-separated list of approved email addresses and set `SHARED_LOGIN_PASSWORD`. On startup, MediaFlow provisions or reactivates a separate user record for every listed email and synchronizes those accounts to the configured shared password. Removing an address deactivates that account; sign-in and already-issued sessions are both rejected until the address is allowlisted again. The bootstrap administrator remains separately controlled by `BOOTSTRAP_ADMIN_EMAIL` and `BOOTSTRAP_ADMIN_PASSWORD`.

Each user receives a separate database identity and media namespace:

```text
MEDIA_ROOT/users/{user_id}/jobs/{job_id}
```

Jobs, OAuth connections, logs, publishing state, event streams, and filesystem paths are filtered by user ID. Infrastructure and provider quotas remain shared.

A shared password is convenient for a trusted team. Use unique passwords or an invitation flow when account-level credential separation is required.

## Processing workflow

1. The API validates the submitted URL and resolves supported Facebook share links through the configured Facebook proxy.
2. The Worker downloads the source and stores it on persistent media storage.
3. FFprobe checks duration, codecs, resolution, frame rate, and file size.
4. The segment planner creates the exact number of parts selected by the user. Boundaries preserve the complete source timeline without gaps or overlaps.
5. FFmpeg creates each segment. Stream copy is used only when the source and boundaries are compatible; otherwise the Worker transcodes to a compatible format.
6. Every segment is probed, duration-checked, resolution-checked, checksummed, and given an independent thumbnail.
7. Google Drive receives the generated clips, thumbnails, and metadata sidecars. The original full-length source is not uploaded by default.
8. Optional transcription and metadata generation use only the configured providers. Facebook's description remains authoritative when present.
9. Manual mode waits for approval. Automatic mode schedules segments in source order.
10. The scheduler releases queued segments at six-hour intervals. Later segments wait while an earlier segment is incomplete.
11. YouTube uploads use resumable sessions. Ambiguous finalization is held for manual review instead of blindly creating a possible duplicate.
12. Source and temporary artifacts remain available until the workflow reaches a terminal state and the retention period expires.

## Deployment on Railway

Create these application services from the repository root:

| Service | Dockerfile | Command |
|---|---|---|
| API | `backend/Dockerfile.railway` | Use the default command |
| Worker | `backend/Dockerfile.railway` | `/usr/local/bin/worker-entrypoint.sh` |
| Scheduler | `backend/Dockerfile.railway` | `celery -A app.celery_app.celery beat --loglevel=INFO` |

The API Docker image builds the frontend and serves it at `/`. Do not create a separate Railway frontend service.

Provision PostgreSQL and Redis. Attach a persistent Railway volume to the Worker at `/data/media`. Run exactly one Scheduler instance.

Set the API public URL as the frontend origin and Google OAuth callback base:

```env
FRONTEND_ORIGIN=https://your-api-domain.up.railway.app
GOOGLE_REDIRECT_URI=https://your-api-domain.up.railway.app/api/integrations/google/callback
```

Set the Railway health check to `/health` on the API only. Worker and Scheduler do not expose an HTTP server.

The complete variable template is in [`deploy/railway-variables.example`](deploy/railway-variables.example). The service commands, storage requirements, and recovery settings are documented in [`deploy/railway-services.md`](deploy/railway-services.md).

### Required production variables

```env
APP_ENV=production
APP_SECRET_KEY=<unique-secret-at-least-24-characters>
JWT_SECRET=<different-secret-at-least-32-bytes>
BOOTSTRAP_ADMIN_EMAIL=admin@example.com
BOOTSTRAP_ADMIN_PASSWORD=<strong-password>
TOKEN_ENCRYPTION_KEY=<Fernet-key>
DATABASE_URL=${{Postgres.DATABASE_URL}}
REDIS_URL=${{Redis.REDIS_URL}}
MEDIA_ROOT=/data/media
YTDLP_EGRESS_PROXY=http://<facebook-egress-proxy-service>:3128
GOOGLE_REDIRECT_URI=https://your-api-domain.up.railway.app/api/integrations/google/callback
GOOGLE_CLIENT_ID=<google-client-id>
GOOGLE_CLIENT_SECRET=<google-client-secret>
FRONTEND_ORIGIN=https://your-api-domain.up.railway.app
PUBLISH_INTERVAL_MINUTES=360
```

Replace the PostgreSQL and Redis service names with the exact names used in the Railway project. Generate secrets before saving them. Never commit completed production values to GitHub.

### Worker settings

The default Worker settings support large files while limiting concurrent resource use:

```env
MEDIA_CONCURRENCY=1
PUBLISH_CONCURRENCY=2
CELERY_MAX_TASKS_PER_CHILD=10
CELERY_VISIBILITY_TIMEOUT_SECONDS=43200
MAX_DOWNLOAD_BYTES=21474836480
MIN_FREE_DISK_GB=5
MEDIA_TASK_HARD_LIMIT_SECONDS=22200
PUBLISH_TASK_HARD_LIMIT_SECONDS=3900
```

A 1.5 GB source requires space for the original, generated segments, thumbnails, temporary FFmpeg files, and the transcription model cache. Provision at least 20–30 GiB for the Worker volume when processing sources of that size.

## Local development

### Prerequisites

- Docker and Docker Compose
- Node.js 22 or later for frontend-only development
- Python 3.12 for backend development
- Google Drive and YouTube API credentials for publishing tests
- A controlled Facebook egress proxy for Facebook extraction

### Start the local stack

1. Copy `.env.example` to `.env`.
2. Set application secrets, Google OAuth values, database, Redis, and proxy settings.
3. Generate `TOKEN_ENCRYPTION_KEY` as a Fernet key.
4. Start the stack:

   ```bash
   docker compose up --build
   ```

5. Open the dashboard at `http://localhost:5173`.
6. Open the API documentation at `http://localhost:8000/docs`.

Docker Compose keeps the frontend in a separate Nginx container for local development. Railway uses the combined API image described above.

### Frontend-only development

```bash
cd frontend
npm install
npm run dev
```

Set `VITE_API_URL=http://localhost:8000` when the Vite development server needs to call a separately running API.

### Backend checks

```bash
cd backend
PYTHONPATH=. pytest -q
python -m compileall -q app alembic
```

Build the frontend with:

```bash
cd frontend
npm run build
```

## Configuration reference

| Setting | Default | Purpose |
|---|---:|---|
| `PUBLISH_INTERVAL_MINUTES` | `360` | Enforced interval between automatic publications |
| `MAX_DOWNLOAD_BYTES` | `21474836480` | Maximum source download size |
| `MIN_FREE_DISK_GB` | `5` | Required free-space reserve before and during processing |
| `CLIP_MIN_MINUTES` | `20` | Preferred minimum segment duration for legacy planning |
| `CLIP_MAX_MINUTES` | `25` | Maximum segment duration for legacy planning |
| `TRANSCRIPTION_ENABLED` | `true` | Enables local faster-whisper transcription |
| `WHISPER_MODEL` | `base` | Local transcription model |
| `DEEPSEEK_ENABLED` | `true` | Enables provider metadata generation |
| `VISUAL_METADATA_ENABLED` | `false` | Allows sampled frames to be sent to DeepSeek Vision |
| `ORIGINAL_RETENTION_HOURS` | `24` | Retention period after workflow completion |
| `ACTIVE_JOBS_PER_USER` | `5` | Maximum active jobs per user |
| `SSE_CONNECTIONS_PER_USER` | `3` | Maximum simultaneous event streams per user |
| `CELERY_VISIBILITY_TIMEOUT_SECONDS` | `43200` | Redis task visibility timeout |
| `MEDIA_TASK_HARD_LIMIT_SECONDS` | `22200` | Maximum media task duration |
| `PUBLISH_TASK_HARD_LIMIT_SECONDS` | `3900` | Maximum publishing task duration |

## API endpoints

- `POST /api/auth/login` — authenticate a user.
- `GET /api/auth/me` — return the current user.
- `POST /api/videos` — submit Facebook URLs for processing.
- `GET /api/videos` — list the current user's jobs.
- `GET /api/videos/{job_id}/segments` — inspect segment state and progress.
- `PATCH /api/videos/{job_id}/clipping` — change clipping before processing starts.
- `POST /api/videos/{job_id}/approve` — approve all waiting segments.
- `POST /api/videos/{job_id}/segments/{segment_id}/approve` — approve one segment.
- `PATCH /api/videos/{job_id}/segments/{segment_id}/metadata` — edit segment metadata.
- `POST /api/videos/{job_id}/segments/{segment_id}/schedule` — schedule one segment.
- `POST /api/videos/{job_id}/segments/{segment_id}/retry` — retry an eligible segment operation.
- `POST /api/videos/{job_id}/retry` — retry an eligible job-level operation.
- `GET /api/events` — receive authenticated server-sent updates.
- `GET /health` — verify API, PostgreSQL, and Redis availability.

## Security and operational boundaries

Use only media you own or are authorized to download and republish. MediaFlow does not bypass DRM, access controls, or platform restrictions.

The Worker must use a Facebook-only egress proxy for `YTDLP_EGRESS_PROXY`. Provider traffic such as Google, YouTube, DeepSeek, and model downloads should use a separate controlled proxy where required. Do not give the Worker unrestricted outbound access in production.

Keep secrets, cookies, OAuth credentials, and completed Railway variable files outside Git. Mount Facebook cookies read-only when authorized content requires them. Rotate encryption keys only after existing OAuth tokens have been migrated.

Monitor disk usage, Redis availability, PostgreSQL backups, YouTube quota, proxy health, Worker memory, and failed or unconfirmed uploads. Confirm that the Google OAuth callback uses HTTPS in production.

## Repository layout

```text
backend/                  FastAPI application, Celery tasks, migrations, and Dockerfiles
frontend/                 React/Vite dashboard
deploy/                   Railway, proxy, and observability configuration
railway.toml              Railway build and restart configuration
docker-compose.yml        Local multi-service development stack
```

## License and use

This repository is intended for authorized media automation. Review the terms of service and copyright requirements of every platform and source used with the application.
