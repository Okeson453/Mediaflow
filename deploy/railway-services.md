# Railway service commands (V1.2.2)

Create three independent backend services using repository root as build context and `backend/Dockerfile.railway`:

- **API:** keep the Dockerfile command. It runs Alembic then Uvicorn. The application reads the named `CLIENT_IP_HEADER` (set to `X-Real-IP` on Railway) overwritten by Railway ingress; it does not trust wildcard forwarded-header chains. Set Railway's service healthcheck path to `/health` **on the API service only** (timeout 120 seconds).
- **Worker:** run `/usr/local/bin/worker-entrypoint.sh`. It starts two Celery consumers in the same container: `media` queue (one worker) and `publish` queue (two workers). Both processes share the same mounted `/data/media` volume. Do not split these consumers into separate Railway services unless both can mount the exact same shared filesystem; Railway service-local volumes are not shared.
- **Scheduler:** `celery -A app.celery_app.celery beat --loglevel=INFO`

Do not configure an HTTP healthcheck for Worker or Scheduler; neither runs an HTTP server. Override the Dockerfile API command for those two services. Share PostgreSQL, Redis, encryption, OAuth and required media-volume configuration. Mount persistent storage at `/data/media` on the worker. Run exactly one Celery beat instance unless using a distributed scheduler.

Set `CLIENT_IP_HEADER=X-Real-IP` on the Railway API service (leave it empty for direct/local deployments). The login limiter trusts only this configured edge header when it contains a valid IP, and otherwise falls back to the direct peer address. Verify that Railway ingress overwrites `X-Real-IP`; do not expose the API directly to untrusted clients or allow clients to set this header through an untrusted path.

YouTube quota accounting uses the `America/Los_Angeles` calendar day and automatically handles PST/PDT daylight-saving transitions. The default 10,000-unit budget and 1,750-unit upload reservation allow approximately six new uploads per quota day; verify the active YouTube quota allocation before enabling bulk publishing.

Keep the worker at one replica unless concurrency, disk capacity, and per-segment execution behavior have been load-tested. Persistent worker storage must accommodate the source file plus generated clips and temporary FFmpeg/transcription artifacts.

The worker reconnects indefinitely while Redis is unavailable, acknowledges tasks late, rejects tasks when a worker is lost, and recycles child processes after `CELERY_MAX_TASKS_PER_CHILD` tasks (default 10). Set `CELERY_MAX_MEMORY_PER_CHILD` in KiB to recycle a child after it exceeds a memory threshold. `MEDIA_CONCURRENCY` and `PUBLISH_CONCURRENCY` are configurable, but increase them only after measuring CPU, RAM, disk I/O, and shared-volume contention.

## Publishing recovery safeguards

YouTube publishing failures are classified before retrying. Quota exhaustion pauses all publishing until 00:05 America/Los_Angeles; user-rate-limit failures pause publishing for ten minutes; transport failures are counted over a two-minute window and trigger a ten-minute global pause only after three failures. Permanent API errors are not retried. An `invalid_grant` refresh failure pauses publishing until the Google account is reconnected in the dashboard; a successful OAuth callback clears the pause and wakes the scheduler.

A resumable upload is marked `upload_unconfirmed` before its final chunk is sent. If the session expires ambiguously during finalization, the segment is held for manual review. Check YouTube Studio, then enter the existing video ID or explicitly confirm that no video was created before retrying. Never blindly retry an unconfirmed upload.

The backend images run the application as UID/GID 10001. The entrypoint fixes ownership of `/data/media` before dropping privileges. Mount a persistent volume at that path for the worker. `APP_ENV` defaults to `production`; set `APP_ENV=development` explicitly only for local development. Set `CLIENT_IP_HEADER=X-Real-IP` only where the trusted ingress overwrites that header.

## V1.2.2 worker isolation and limits

Media processing (`process_job`, cleanup) is routed to the `media` queue; publishing, verification, approvals, and the scheduler dispatcher are routed to `publish`. Both consumers run in the same worker container and share the same `/data/media` mount. Redis visibility timeout is 12 hours; task-specific soft/hard limits are shorter. Beat dispatch entries expire before the next 30-second tick. YouTube upload processing waits only 30 seconds in the upload task; the verification task continues asynchronously.

The API enforces per-user active-job and SSE connection limits, with bounded DNS resolution. `YOUTUBE_UPLOAD_QUOTA_UNITS=1750` is a configurable reservation estimate; confirm it against the current Google Cloud project quota and enabled API methods before bulk publishing.


## V1.2.2 YouTube metadata and thumbnail safeguards

A single metadata normalizer is applied when DeepSeek metadata is generated, when manual edits are saved, and immediately before `videos.insert`. Hashtags are normalized to at most five and appended only once at upload time; serialized tags are held to a 480-character budget; invalid categories default to `22`; single-segment titles have no part suffix; and the insert status explicitly declares `selfDeclaredMadeForKids=false`. Thumbnail 403 responses are treated as permanent skips, other thumbnail attempts are capped at three, and the segment's existing YouTube video ID is retained throughout. Generated thumbnails are representative FFmpeg frames, cropped to 1280×720, and constrained to 2 MiB.
