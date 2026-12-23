# StreamBox MVP: architecture and requirements

## Product goal

A user uploads a video file and receives a unique browser page that plays an adaptive-bitrate HLS stream. The original upload is private to the service; playback assets are served through a stable URL. Authentication, public discovery, live broadcasting, and advanced editing are outside the first MVP.

The progressive upload extension and its current implementation boundary are documented in [progressive-streaming.md](progressive-streaming.md).

## Protocol decisions

- **HLS is the playback format.** The worker creates a master playlist, variant playlists, and media segments. Browsers use native HLS where available; hls.js supplies playback on browsers that need Media Source Extensions.
- **RTSP is not needed for uploaded files.** It is commonly used to ingest a live camera or encoder stream. Add it later only if live input becomes a product requirement; it would need a distinct ingest and recording pipeline.
- **ABR is a packaging and player behavior.** The worker produces multiple renditions and the player selects a suitable rendition as bandwidth changes. The MVP can use a small fixed ladder and cap output resolution at the source resolution.

## MVP user flow

1. The browser requests an upload and sends the file to the API (multipart for the simplest local MVP).
2. The API creates a video record and stores the original file, then returns a processing job ID.
3. A separate worker claims pending jobs, probes the source, transcodes it with FFmpeg, and writes HLS output.
4. The worker updates the record to `ready` or `failed` with a safe error summary.
5. The browser polls the video status endpoint. When ready, the UI shows a shareable `/watch/{public_id}` URL.
6. The watch page fetches public playback metadata and plays the master playlist.

## Architecture

```mermaid
flowchart TD
  U[Uploader browser] -->|POST video| API[HTTP API]
  API --> DB[(Relational database)]
  API --> ORIG[(Original file storage)]
  API -->|pending job| DB
  W[Worker process] -->|claim / update job| DB
  W -->|read source| ORIG
  W -->|FFmpeg transcode + HLS package| HLS[(HLS output storage)]
  V[Viewer browser] -->|GET /watch/{id}| WEB[Web app]
  WEB -->|GET playback metadata| API
  V -->|master + variants + segments| CDN[Static file server / CDN]
  CDN --> HLS
```

### Component responsibilities

- **Web app:** upload progress, processing state, video list/details, share page, HLS player, copy-link action.
- **API:** validate requests, stream uploads to storage, create video/job records, expose status and playback metadata, enforce ownership for management operations.
- **Database:** video metadata, processing state, storage keys, timestamps, and a simple durable job queue for the initial worker.
- **Worker:** claim jobs safely, probe media, select renditions, run FFmpeg with timeouts/resource limits, publish output only after successful completion, and record failures.
- **Storage:** local filesystem for development; object storage in a deployed service. Keep originals and generated HLS under separate prefixes. HLS files need HTTP range/CORS/cache configuration suitable for browser playback.
- **Static delivery:** local static server in development; object storage behind a CDN in production. Keep media delivery off the API process.

For a small MVP, the worker can poll and claim rows in the database; this avoids adding Redis/Celery before there is a scaling need. Use an atomic claim/lease with retry limits so two workers cannot process the same job and a crashed worker's job can be recovered. Move the queue to a dedicated broker if throughput, scheduling, or operational needs justify it.

## API shape (initial proposal)

- `POST /api/videos` — multipart upload; returns `{id, status}`.
- `GET /api/videos/{id}` — owner-facing metadata and processing status.
- `POST /api/videos/{id}/cancel` — owner-only cancellation for queued jobs or processing jobs whose worker lease has expired.
- `GET /api/videos` — owner's videos.
- `GET /api/playback/{public_id}` — public playback metadata when streaming or ready; returns the HLS master URL, title, and whether the event playlist is still growing.
- `DELETE /api/videos/{id}` — owner-only deletion of a video record, source, HLS output, and stale job staging files.
- `GET /watch/{public_id}` — frontend route, not necessarily an API route.
- `POST /api/rooms` — owner-only creation for a streamable owned video; returns an invitation token.
- `POST /api/rooms/join` — authenticated invitation redemption, capped at four members including the owner.
- `GET /api/rooms/{room_id}` — member-only room snapshot and recent chat history.
- `POST /api/rooms/{room_id}/leave` and `/close` — member leave and owner close actions.
- `POST /api/rooms/{room_id}/control` and `/messages` — authenticated playback and chat fallback when WebSockets are unavailable.
- `WS /api/rooms/{room_id}/socket` — authenticated member channel for live shared playback controls and text chat.

### Implemented contract so far

- `POST /api/auth/register` creates an account when the configured invite code is valid; passwords must be at least 12 characters. `POST /api/auth/login` creates a signed, expiring HttpOnly session cookie, `GET /api/auth/me` returns the signed-in account, and `POST /api/auth/logout` clears the cookie. Configure `AUTH_INVITE_CODE` and a random `SESSION_SECRET_KEY` of at least 32 characters. Password hashes use Python's scrypt implementation. Sessions are signed, expire after the configured `SESSION_MAX_AGE_SECONDS`, and are not stored server-side.
- `POST /api/videos`, `GET /api/videos`, and `GET /api/videos/{id}` require a signed-in account. New uploads store the account's `owner_id`, and list/status queries filter by that ID. A video belonging to another account returns the same 404 as an unknown video. The migration leaves preexisting rows unowned; they are not visible in any account library until explicitly assigned.
- `GET /api/playback/{public_id}` remains public. A ready video's random public ID is a bearer link, so anyone holding the link can view it; authentication does not make playback private.
- The legacy `POST /api/videos` multipart endpoint remains available. The web app uses `POST /api/uploads`, sequential `PATCH /api/uploads/{upload_id}` chunks with `Upload-Offset`, `HEAD /api/uploads/{upload_id}` to recover the committed byte offset, and `POST /api/uploads/{upload_id}/complete`. Chunks are stored privately under generated keys and checked for contiguous offsets and exact duplicate retries. Recognized fragmented MP4 and MPEG-TS uploads can be claimed before completion; the worker feeds chunks to FFmpeg and exposes closed HLS segments while upload continues. Other valid MP4, MOV, and MKV files wait for upload completion, then use parallel keyframe-aligned FFmpeg ranges and ordered HLS publication. Finalization probes and validates the complete source. Configure `UPLOAD_CHUNK_BYTES` (default 8 MiB), `PROGRESSIVE_PROBE_BYTES` (default 16 MiB), and `UPLOAD_SESSION_TTL_SECONDS` (default 24 hours); `MAX_UPLOAD_BYTES` remains the total size limit. See [progressive upload and playback](progressive-streaming.md) for the format boundary and lifecycle.
- `GET /api/videos/{id}` returns the signed-in owner's video title and status. It exposes the opaque `public_id` and configured `watch_url` only when processing succeeds, and maps final failures to a safe user message. `GET /api/videos` lists only that account's videos.
- `POST /api/videos/{id}/cancel` marks a queued job or an expired processing lease as failed with a safe stopped message. It refuses cancellation while a worker still holds a live lease; stop that worker and wait for lease expiry first. This prevents an abandoned local job from being reclaimed and restarted.
- `DELETE /api/videos/{id}` deletes only the signed-in owner's video. It removes the stored original, published HLS output, and job staging files, and refuses while a worker holds a live lease.
- The account library is a simple newest-first list with processing status, safe failure messages, stop/delete actions, and watch/copy-link actions for ready videos. Search, custom sorting, and retry are outside the current MVP scope.
- The separate `python -m streambox.worker` process polls PostgreSQL and claims one video job at a time using `FOR UPDATE SKIP LOCKED`. It retries transient failures up to `WORKER_MAX_ATTEMPTS` and reclaims expired leases. Completed source files are divided into keyframe-aligned ranges. A bounded local scheduler runs up to `TRANSCODE_WORKERS` FFmpeg processes concurrently; each range produces all required H.264/AAC renditions, and the publisher exposes completed ranges only in timeline order. Complete ranges are kept in a local rendition cache so retries can reuse them; the cache key includes the immutable source version, range, ladder, segment duration, and encoding profile. `RENDITION_CACHE_TTL_SECONDS` controls expiration (default 30 days), and deleting a video removes its cache. The cache is not shared across machines. The first two five-second segments unlock playback while later ranges continue encoding. `TRANSCODE_RANGE_SECONDS` controls the target length after the initial playback range. Configure worker count against available CPU and memory, especially when running multiple worker processes. Input duration and dimensions are capped by `MAX_INPUT_DURATION_SECONDS`, `MAX_INPUT_WIDTH`, and `MAX_INPUT_HEIGHT` (defaults: 2 hours and 3840×2160).
- `GET /api/playback/{public_id}` returns the title, master-playlist URL, and live state for streaming or ready videos. A separate local static media process serves only the HLS storage directory with HLS MIME types, CORS, and cache headers; original uploads remain outside its document root.
- The web app sends multipart uploads with progress, polls the video status endpoint, and exposes the bearer watch link after success. The watch page uses native HLS when available and hls.js in supported browsers.
- Watch rooms belong to a video's owner, allow at most four account members including the owner, and use an unguessable invitation token. Room membership, playback state, and chat messages are stored in PostgreSQL. Any member can send play, pause, seek, and five-second skip controls; WebSocket updates carry a sequence and timestamp so clients follow the shared playhead. Clients fall back to authenticated HTTP controls and one-second room polling if WebSockets fail. Chat history is limited to the latest 100 messages in a room response. WebSocket fanout currently lives in the API process, so deploy one API process until cross-process pub/sub is added. Existing video watch links and HLS assets remain bearer-accessible; room membership gates room state and chat, not the underlying media URL.
- Local LAN access requires the Vite server to bind to `0.0.0.0`, `MEDIA_HOST=0.0.0.0`, and `MEDIA_BASE_URL` and `WEB_ORIGIN` to use the host's LAN IP. Configure a strong invite code and session secret before allowing account registration. Do not expose development servers directly to the public internet.

Use opaque, unguessable public IDs rather than sequential database IDs. Treat share links as bearer links in the MVP: anyone with the URL can view. Add revocation and access controls before promising private sharing.

## Functional requirements

1. Accept MP4, MOV, and MKV uploads; document maximum size and supported codecs/container limitations.
2. Reject unsupported types, empty uploads, and files above the configured limit. Do not trust only the filename or browser MIME type; probe the actual media.
3. Show upload progress, then processing state, completion, or a useful failure message.
4. Store original media and produce an HLS master playlist, variant playlists, and segments.
5. Generate lower-resolution renditions only when the source supports them; avoid upscaling.
6. Provide a stable unique watch URL and play on current desktop and mobile browsers using native HLS or hls.js.
7. Provide owner listing and status, with clear separation between owner endpoints and public playback endpoints.
8. Make retries safe and avoid exposing local paths, FFmpeg command lines, or internal errors to viewers.

## Non-functional requirements and safeguards

- **Reliability:** durable job state, worker lease/heartbeat, bounded retries, idempotent output paths, and cleanup of partial output after failure.
- **Resource limits:** upload size, processing timeout, concurrent jobs, per-job CPU/memory/disk limits, and a cap on input duration/resolution for the MVP.
- **Security:** authentication for upload and management; authorization checks on every owner endpoint; random public IDs; safe generated filenames; rate limits; FFmpeg runs without shell interpolation and with restricted filesystem/network access.
- **Storage lifecycle:** define retention and deletion behavior for source files, HLS output, and failed jobs before production launch.
- **Observability:** structured job logs, processing duration, failure reason category, queue depth, and storage usage. Do not log sensitive upload contents.
- **Playback:** correct MIME types, byte-range support as applicable, CORS for the web origin, and cache headers for immutable segments. Playlists should have a cache strategy consistent with whether output can change.

## Rendition and packaging approach

Start with a conservative H.264/AAC HLS ladder, for example 480p and 720p, with bitrate and frame-rate limits selected after testing representative source files. Only create a rendition when the input is taller than its target. Use a master playlist with accurate bandwidth/resolution metadata. The exact codecs, segment duration, and ladder should be validated against target devices and expected network/storage costs before production; avoid promising that every arbitrary MP4, MOV, or MKV codec is supported.

## Backend language choice

Go can serve a high-concurrency API efficiently, but FFmpeg performs the expensive media work in its own process, so Go does not make transcoding materially faster. For this MVP, choose the language the team can build and operate confidently:

- **FastAPI + Python worker:** quickest path for a media-processing MVP; convenient FFmpeg orchestration and validation ecosystem.
- **Go API + worker:** good fit if the team already prefers Go and wants one compiled service/toolchain; still shells out to FFmpeg.
- **Split stack:** possible, but adds deployment and maintenance overhead without a clear MVP benefit.

Recommendation: start with FastAPI and a separate Python worker unless Go is already the team's stronger stack. Keep the API and worker boundaries clear so either can be replaced later. Do not introduce Redis/Celery until measured job volume or operational requirements call for a real broker.

## Suggested implementation phases

1. **Design validation:** confirm target upload size/duration, user/account model, sharing expectations, hosting/storage budget, and target browser/device support.
2. **Local vertical slice:** upload one file, persist metadata, process with FFmpeg, play HLS from a watch page.
3. **MVP hardening:** authentication, ownership, worker recovery/retries, input/resource limits, deletion, and useful errors.
4. **Deployment:** object storage, CDN/static delivery, HTTPS, monitoring, backups, and operational limits.
5. **Scale only from evidence:** add a broker, multiple workers, direct-to-object-storage uploads, or live RTSP ingest when usage requires them.

## Decisions to confirm before implementation

- Is the service single-user/private initially, or should users create accounts and manage their own videos?
- What maximum upload size and duration should the MVP support?
- Should anyone with the share link be able to watch, or should playback require sign-in/password?
- Where will the first deployment run, and what storage/bandwidth budget is acceptable?
