## 1.2.9

- Preserve the original Facebook post description as the authoritative YouTube description when available.
- Prevent AI metadata generation from replacing it with a longer transcript-based rewrite; empty descriptions retain concise fallback metadata.

## 1.2.8

- Accepted Facebook share-video URLs such as `/share/v/.../` and route them through the controlled redirect resolver before downloading.
- Kept approved-host, public-DNS, and final direct-video validation in place.

## 1.2.7

- Hardened workers for Redis interruptions with indefinite broker reconnect-on-startup and task publish retries.
- Added child-process recycling after a bounded task count, optional per-child memory limits, and configurable media/publish concurrency.
- Preserved late acknowledgements, worker-loss rejection, execution leases, and task-specific time limits.

## 1.2.6

- Namespaced newly downloaded worker media under `MEDIA_ROOT/users/{user_id}/jobs/{job_id}` so accounts do not share physical working directories.
- Validated user and job path components before filesystem creation; legacy direct downloader callers retain the previous layout when no user ID is supplied.
- Added regression coverage confirming downloaded media is placed inside the authenticated user/job namespace.
- Added Railway-managed `ALLOWED_USER_EMAILS` provisioning with a shared login password; each approved email receives a separate user record and user ID.
- Added a per-video frontend selector for 1–20 exact parts, persisted the choice, and added migration `0010_clip_parts`; legacy jobs continue using duration-based planning.
- Enforced a six-hour cadence between automatically queued parts, including legacy queued jobs; the dashboard now displays the cadence as read-only.

## 1.2.5

- Throttled Drive and YouTube upload-progress persistence to a 3-second / 32 MiB cadence, with immediate commits when resumable-session URIs change and durable commits at finalization.
- Scoped Google reconnect, publishing pause, and network-failure Redis keys by user; Google OAuth callback resumes only the reconnecting user’s paused jobs.
- Canonicalized Facebook watch/video/reel URLs to a stable video ID before hashing, preserved the original submitted URL, and resolved `fb.watch` short links through the controlled proxy with fail-closed redirect validation. Added migration `0009_source_url_retention`.
- Added version-prefixed Fernet ciphertexts, legacy-key compatibility, multi-key decryption, and an operator token-rotation command.
- Added DeepSeek kill switch, Redis-backed monthly request budget, common PII redaction, untrusted-source delimiters/system instructions, and visual metadata opt-in (disabled by default).
- Added coalesced frontend refreshes with a 12-second abort timeout, maintained object/list FastAPI error normalization, and enabled HSTS at the Nginx TLS edge.
- Added hourly expired OAuth-state and aged job-log cleanup; frontend package version is now 1.2.5.
- Added behavior-focused regression tests for canonicalization, redirect validation, progress throttling, per-user pause isolation, encryption rotation, and AI prompt/redaction boundaries.
- Dependency lockfiles remain outstanding because npm/PyPI registry DNS resolution was unavailable; CI continues using `npm install` rather than `npm ci` until a real lockfile can be generated.

## 1.2.4
- Isolated the Docker worker on an internal-only network and routed `yt-dlp` through a dedicated Facebook-only Squid gateway and other worker integrations through a separate provider allowlist gateway; both enforce special-use IP destination blocks.
- Added worker-side DNS/IP preflight validation; redirects and CDN requests are rechecked by the proxy. FFmpeg processing remains local-file-only.
- Added authenticated Prometheus metrics, worker JSON event logging, operational alert rules, CI and Dependabot configuration.
- Added frontend CSP/security headers, normalized structured FastAPI error details, bumped frontend version to 1.2.3, and removed pytest from production requirements.
- Full npm and Python transitive lockfiles are not yet committed because dependency registry resolution timed out in this environment.

# Changelog

## 1.2.3

- Made the video-submit route synchronous so FastAPI executes blocking SQLAlchemy work in its threadpool; DNS resolution now happens before the per-user row lock and uses a shared eight-thread executor with a configured timeout.
- Added PostgreSQL `lock_timeout=5000` and `statement_timeout=60000` connection options.
- Restored the root `.env.example` required by the README setup instructions.
- Added persistent per-segment `publish_attempts` tracking and migration `0008_publish_attempts`; segments with eight network failures and no resumable progress move to operator-action `upload_retry` rather than retrying indefinitely.
- Changed thumbnail seeking to 25% of the probed clip duration before FFmpeg's representative-frame filter; vertical/wide sources are padded to 1280×720.
- Raised publish task soft/hard limits to 3600/3900 seconds while retaining the 12-hour Redis visibility timeout.
- Fixed hashtag cleanup to remove only listed hashtag tokens and preserve legitimate text such as `#1`; normalized multi-word hashtags with per-word capitalization.
- Clear persisted Drive resumable URI/progress when final-chunk expiry is confirmed and the idempotency lookup finds no completed object.
- Added terminal DeepSeek failure logging and regression coverage for the deployment blockers and minor fixes.


## 1.2.2

- Added one canonical `normalize_youtube_metadata()` used by DeepSeek generation, manual metadata edits, and the final YouTube upload boundary.
- Deduplicated and sanitized hashtags, capped them at five, and append them exactly once at upload time after reserving description-byte space.
- Enforced a 480-character tag budget including commas and quotes around multi-word tags; invalid YouTube category IDs now fall back to category `22`.
- Removed incorrect model-provided `| Part N` suffixes; only multi-segment clips receive the correct part suffix, and single-segment descriptions no longer claim “Part 1 of 1”.
- Explicitly set `selfDeclaredMadeForKids=false` on YouTube inserts.
- Made thumbnail 403 responses permanent skips while retaining the accepted video ID; non-permanent thumbnail retries are capped at three and no longer make the overall job fail.
- Replaced the fixed one-second thumbnail with FFmpeg's representative-frame `thumbnail` filter, normalized output to 1280×720, and re-encoded until it is at or below 2 MiB or fails clearly.
- Added persistent thumbnail-attempt tracking and Alembic migration `0007_thumbnail_attempts`.
- Added regression coverage for normalization, upload request construction, thumbnail policy, retry bounds, and migration chain.

## 1.2.1


- Split Celery execution into isolated `media` and `publish` queues, consumed by two processes in one worker container sharing `/data/media`.
- Added Redis broker visibility timeout, per-task soft/hard limits, and Beat task expiry.
- Shortened synchronous YouTube processing wait; asynchronous verification remains responsible for final processing state.
- Added provider chunk retries, encrypted/persisted Drive resumable upload state, and safe pre-final Drive session recovery.
- Added repeated-network-failure escalation instead of globally pausing publishing after one transient transport failure.
- Added DeepSeek retries, transcript-grounded deterministic fallback, and explicit manual-review state in the API/dashboard.
- Increased yt-dlp retry budgets, exponential retry sleeps, socket timeout, optional bandwidth cap, and pre-download/progress disk-reserve checks.
- Added per-user active-job and SSE limits plus bounded DNS resolution.
- Raised the configurable YouTube upload quota reservation default to 1,750 units.
- Fixed the YouTube finalization exception import and prevented local disk errors from being classified as publishing network outages.
- Made migrations 0005/0006 safe for fresh databases whose initial metadata already contains newer columns.
- Added V1.2.1 regression tests and updated deployment/configuration documentation.

## Validation

- V1.2.3 backend test suite: 95 passed.
- Python application compile check (`python -m compileall -q app`): passed.
- Worker and Docker entrypoint shell syntax checks: passed.
- Fresh SQLite Alembic migration through `0008_publish_attempts` (head): passed.
- Docker image build was not run because Docker is unavailable in this environment.
- Frontend TypeScript/Vite build was not run; frontend dependencies were not installed in this environment.
- Live Facebook, DeepSeek, Google Drive, YouTube OAuth/upload, and production load tests require provider credentials and a staging deployment and were not run.
