# Railway service commands (V1.2.9)

Create three backend services using repository root as build context and `backend/Dockerfile.railway`. The API image builds the React frontend during Docker build and serves it from the same FastAPI origin, so **do not create or deploy a separate frontend service on Railway**.

- **API:** run `sh -c 'alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log'`. Access logging is disabled because Uvicorn includes raw query strings in access records; OAuth authorization codes and WebSocket tickets must never be logged. The API runs Alembic then Uvicorn and serves the dashboard at `/`. Frontend API calls use same-origin `/api/*` paths. The application reads the named `CLIENT_IP_HEADER` (set to `X-Real-IP` on Railway) overwritten by Railway ingress; it does not trust wildcard forwarded-header chains. Set Railway's service healthcheck path to `/health` **on the API service only** (timeout 120 seconds).
- **Worker:** run `/usr/local/bin/worker-entrypoint.sh`. It starts two Celery consumers in the same container: `media` queue (one worker) and `publish` queue (two workers). Both processes share the same mounted `/data/media` volume. Do not split these consumers into separate Railway services unless both can mount the exact same shared filesystem; Railway service-local volumes are not shared.
- **Scheduler:** `celery -A app.celery_app.celery beat --loglevel=INFO`

Do not configure an HTTP healthcheck for Worker or Scheduler; neither runs an HTTP server. Override the Dockerfile API command for those two services. Share PostgreSQL, Redis, encryption, OAuth and required media-volume configuration. Mount persistent storage at `/data/media` on the worker. Run exactly one Celery beat instance unless using a distributed scheduler.

The API service is the only public web service. Set `FRONTEND_ORIGIN` to the API's public HTTPS URL because the dashboard and API now share that origin. Google OAuth should use the API URL's callback path: `/api/integrations/google/callback`.

Set `CLIENT_IP_HEADER=X-Real-IP` on the Railway API service (leave it empty for direct/local deployments). The login limiter trusts only this configured edge header when it contains a valid IP, and otherwise falls back to the direct peer address. Verify that Railway ingress overwrites `X-Real-IP`; do not expose the API directly to untrusted clients or allow clients to set this header through an untrusted path.

YouTube quota accounting uses the `America/Los_Angeles` calendar day and automatically handles PST/PDT daylight-saving transitions. The default 10,000-unit budget and 1,750-unit upload reservation allow approximately six new uploads per quota day; verify the active YouTube quota allocation before enabling bulk publishing.

Keep the worker at one replica unless concurrency, disk capacity, and per-segment execution behavior have been load-tested. Persistent worker storage must accommodate the source file plus generated clips and temporary FFmpeg/transcription artifacts.

The worker reconnects indefinitely while Redis is unavailable, acknowledges tasks late, rejects tasks when a worker is lost, and recycles child processes after `CELERY_MAX_TASKS_PER_CHILD` tasks (default 10). Set `CELERY_MAX_MEMORY_PER_CHILD` in KiB to recycle a child after it exceeds a memory threshold. `MEDIA_CONCURRENCY` and `PUBLISH_CONCURRENCY` are configurable, but increase them only after measuring CPU, RAM, disk I/O, and shared-volume contention.

## Railway variables: paste into Raw Editor

The API, Worker, and Scheduler must receive the same shared backend variables. Never print or log OAuth callback query strings, authorization codes, access tokens, refresh tokens, WebSocket bearer tokens, or short-lived WebSocket tickets. The API issues 30-second single-use analytics WebSocket tickets; the long-lived application JWT is sent only in the HTTPS Authorization header. The attached deployment log showed the API failing during Alembic startup because `APP_SECRET_KEY` and `JWT_SECRET` were missing. Both are mandatory in production, as are `BOOTSTRAP_ADMIN_PASSWORD`, `TOKEN_ENCRYPTION_KEY`, an HTTPS `GOOGLE_REDIRECT_URI`, and `YTDLP_EGRESS_PROXY`.

Use [`deploy/railway-variables.example`](./railway-variables.example) as the copy-ready template. Replace every value in angle brackets before deploying, and do not commit the completed values to GitHub. For Railway service references, use the exact names of your PostgreSQL and Redis services, for example:

```env
DATABASE_URL=${{Postgres.DATABASE_URL}}
REDIS_URL=${{Redis.REDIS_URL}}
```

Set these variables on **API**, **Worker**, and **Scheduler**:

| Variable | Required value or rule |
|---|---|
| `APP_ENV` | `production` |
| `APP_SECRET_KEY` | Unique random value, at least 24 characters |
| `JWT_SECRET` | Different unique random value, at least 32 bytes (HS256); rotating it invalidates all existing application sessions |
| `BOOTSTRAP_ADMIN_EMAIL` | Initial administrator email |
| `BOOTSTRAP_ADMIN_PASSWORD` | Strong non-placeholder password |
| `TOKEN_ENCRYPTION_KEY` | Fernet key for OAuth token storage |
| `DATABASE_URL` | Railway PostgreSQL reference or connection URL |
| `REDIS_URL` | Railway Redis reference or connection URL |
| `MEDIA_ROOT` | `/data/media` on Worker; same value is safe on other services |
| `YTDLP_EGRESS_PROXY` | Reachable Facebook-only egress proxy URL |
| `GOOGLE_REDIRECT_URI` | Exact public HTTPS callback URL |
| `GOOGLE_CLIENT_ID` | Google OAuth client ID |
| `GOOGLE_CLIENT_SECRET` | Google OAuth client secret |
| `FRONTEND_ORIGIN` | Exact public frontend origin, including `https://` and no trailing path |
| `CLIENT_IP_HEADER` | `X-Real-IP` only when Railway ingress overwrites it |
| `PUBLISH_INTERVAL_MINUTES` | `360`; automatic publishing is enforced at six hours |

Set these account variables on the **API** and copy them to Worker/Scheduler if those services import the same application settings:

```env
ALLOWED_USER_EMAILS=user1@example.com,user2@example.com
SHARED_LOGIN_PASSWORD=<at-least-12-character-password>
```

Set the worker resilience and persistent-volume variables on **Worker**:

```env
MEDIA_CONCURRENCY=1
PUBLISH_CONCURRENCY=2
CELERY_MAX_TASKS_PER_CHILD=10
CELERY_MAX_MEMORY_PER_CHILD=2097152
CELERY_VISIBILITY_TIMEOUT_SECONDS=43200
MEDIA_TASK_SOFT_LIMIT_SECONDS=21600
MEDIA_TASK_HARD_LIMIT_SECONDS=22200
PUBLISH_TASK_SOFT_LIMIT_SECONDS=3600
PUBLISH_TASK_HARD_LIMIT_SECONDS=3900
MAX_DOWNLOAD_BYTES=21474836480
MIN_FREE_DISK_GB=5
```

The complete copy-ready list, including optional DeepSeek, transcription, monitoring, retention, quota, proxy, and Facebook-cookie settings, is in `deploy/railway-variables.example`. Generate secrets before pasting them. For example, generate the two application secrets with `python -c "import secrets; print(secrets.token_urlsafe(48))"` and generate `TOKEN_ENCRYPTION_KEY` with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.

After adding variables, redeploy the API first and confirm `/health` is healthy, Alembic completes, and opening the API public URL displays the MediaFlow login page. Then deploy Worker and Scheduler. Attach persistent storage at `/data/media` to Worker; variables alone cannot replace that volume.

## Publishing recovery safeguards

YouTube publishing failures are classified before retrying. Quota exhaustion pauses all publishing until 00:05 America/Los_Angeles; user-rate-limit failures pause publishing for ten minutes; transport failures are counted over a two-minute window and trigger a ten-minute global pause only after three failures. Permanent API errors are not retried. An `invalid_grant` refresh failure pauses publishing until the Google account is reconnected in the dashboard; a successful OAuth callback clears the pause and wakes the scheduler.

A resumable upload is marked `upload_unconfirmed` before its final chunk is sent. If the session expires ambiguously during finalization, the segment is held for manual review. Check YouTube Studio, then enter the existing video ID or explicitly confirm that no video was created before retrying. Never blindly retry an unconfirmed upload.

The backend images run the application as UID/GID 10001. The entrypoint fixes ownership of `/data/media` before dropping privileges. Mount a persistent volume at that path for the worker. `APP_ENV` defaults to `production`; set `APP_ENV=development` explicitly only for local development. Set `CLIENT_IP_HEADER=X-Real-IP` only where the trusted ingress overwrites that header.

## V1.2.2 worker isolation and limits

Media processing (`process_job`, cleanup) is routed to the `media` queue; publishing, verification, approvals, and the scheduler dispatcher are routed to `publish`. Both consumers run in the same worker container and share the same `/data/media` mount. Redis visibility timeout is 12 hours; task-specific soft/hard limits are shorter. Beat dispatch entries expire before the next 30-second tick. YouTube upload processing waits only 30 seconds in the upload task; the verification task continues asynchronously.

The API enforces per-user active-job and SSE connection limits, with bounded DNS resolution. `YOUTUBE_UPLOAD_QUOTA_UNITS=1750` is a configurable reservation estimate; confirm it against the current Google Cloud project quota and enabled API methods before bulk publishing.


## V1.2.2 YouTube metadata and thumbnail safeguards

A single metadata normalizer is applied when DeepSeek metadata is generated, when manual edits are saved, and immediately before `videos.insert`. Hashtags are normalized to at most five and appended only once at upload time; serialized tags are held to a 480-character budget; invalid categories default to `22`; single-segment titles have no part suffix; and the insert status explicitly declares `selfDeclaredMadeForKids=false`. Thumbnail 403 responses are treated as permanent skips, other thumbnail attempts are capped at three, and the segment's existing YouTube video ID is retained throughout. Generated thumbnails are representative FFmpeg frames, cropped to 1280×720, and constrained to 2 MiB.
