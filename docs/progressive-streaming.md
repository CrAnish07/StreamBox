# Progressive upload and playback

## Status

This design tracks [issue #3](https://github.com/CrAnish07/StreamBox/issues/3). Resumable chunk intake and a progressive FFmpeg worker path are implemented in the current branch. The progressive path is limited to recognizable fragmented MP4 and MPEG-TS prefixes. Other accepted MP4, MOV, and MKV files use upload-first processing. The new flow has not been verified end to end yet.

## Flow

```mermaid
flowchart LR
  U[Uploader browser] -->|Create session + sequential chunks| A[FastAPI]
  A -->|Owns session, offset and state| DB[(PostgreSQL)]
  A -->|Durable private chunks| S[Local upload staging]
  DB -->|Claim durable video job| W[Separate worker]
  S -->|Read committed chunks in order| W
  W -->|Open eligible upload| F[Streaming FFmpeg pipeline]
  W -->|Completed source + keyframe ranges| Q[Local range scheduler]
  Q --> F1[FFmpeg range worker 1]
  Q --> F2[FFmpeg range worker 2]
  F1 -->|Closed segments| P[Ordered segment publisher]
  F2 -->|Closed segments| P
  F -->|Event playlists + closed segments| H[HLS storage]
  P -->|Timeline ordered event playlists| H
  DB -->|Streaming link after first complete segments| V[Viewer browser]
  V -->|Playlist and segments| M[Static media server]
  M --> H
```

The API stores each bounded chunk under a server-generated key before advancing the durable upload offset. Chunk writes are sequential, and a retry of an already committed offset is accepted only when its length and SHA-256 match the stored record. `HEAD` reports the committed offset so the browser can recover from a lost response.

For an open upload, the worker claims the job after a prefix is recognized as MPEG-TS or fragmented MP4, then feeds committed chunks to one FFmpeg pipeline while the upload is still open. Other containers wait for upload completion because they may need trailing metadata before FFmpeg can decode from the start. For a completed source, the worker scans keyframe timestamps and divides the timeline at keyframes. It uses an initial range of about ten seconds, then ranges near `TRANSCODE_RANGE_SECONDS`. Each FFmpeg process encodes one range into all required renditions. The scheduler accepts results in any completion order, but publishes them only when earlier ranges are available.

## Lifecycle and playback

```text
uploading -> processing -> streaming -> ready
uploading -> failed
processing -> failed
streaming -> failed
```

- `uploading`: the owner can send chunks; no public playback metadata is returned yet.
- `processing`: a worker is validating or encoding; playback is not available until the first complete HLS segments are published.
- `streaming`: each configured rendition has two closed five-second segments referenced by its event playlist. The owner library exposes the bearer watch link once roughly 10 seconds are ready, giving the player an initial buffer while range workers continue encoding. The playlist keeps every segment from the beginning, so the player can start at time zero or seek through already encoded segments on the same timeline.
- `ready`: the upload is complete, FFmpeg finalized output, and the source/output checks passed.
- `failed`: the owner receives a safe failure summary; playback metadata is unavailable.

Progressive HLS output uses an `EVENT` playlist with no `ENDLIST` while FFmpeg is running. Segment files are five seconds long, attempt-scoped, and published only after closure; changing playlists are served without caching. The player opens at time zero, while the full growing playlist remains seekable through the newest available segments. The elapsed-time display follows the same timeline, and a Go live control jumps to the newest available segments. On successful completion, FFmpeg adds `ENDLIST`, making the full duration available. The watch page uses native HLS or hls.js and follows playlist updates without a page refresh.

## Current API changes

- `POST /api/uploads` creates an authenticated session with expected size and returns the video ID, upload ID, offset, and chunk size.
- `PATCH /api/uploads/{upload_id}` appends a bounded octet-stream chunk at `Upload-Offset`.
- `HEAD /api/uploads/{upload_id}` returns `Upload-Offset`, `Upload-Length`, and session state.
- `POST /api/uploads/{upload_id}/complete` validates the assembled source and marks the upload complete. Repeating completion after a lost response returns the current video state.
- `GET /api/videos` and `GET /api/videos/{id}` include a watch link once a video is `streaming` or `ready`.
- `GET /api/playback/{public_id}` is available in `streaming` and `ready` states and returns whether the playlist is still growing. The random public ID remains a bearer link.

The legacy multipart `POST /api/videos` path remains for compatibility. Upload limits are configured by `MAX_UPLOAD_BYTES`, `UPLOAD_CHUNK_BYTES`, `PROGRESSIVE_PROBE_BYTES`, and `UPLOAD_SESSION_TTL_SECONDS`. Range scheduling uses `TRANSCODE_RANGE_SECONDS` (default 30) and `TRANSCODE_WORKERS` (default two FFmpeg processes per video job).

## Reliability and safety

- PostgreSQL remains the durable coordinator and job queue; no new broker is introduced.
- The worker uses the existing lease and heartbeat. If a progressive worker loses its lease, it stops FFmpeg and its chunk feeder; if a range scheduler loses its lease, it stops accepting range results. Both hide streaming state and cannot finalize stale output. A retry uses a fresh HLS attempt prefix rather than overwriting segments a viewer may have cached. The worker periodically removes old, unreferenced attempt directories after a grace period; it keeps the current playback prefix and skips videos with a live lease.
- Expired sessions are failed and their chunks are cleaned by the worker. Deleting a video removes its source, HLS files, and upload chunks.
- Source chunks stay outside the static media root. Public endpoints return playback metadata only, never owner data or source locations.
- FFmpeg uses argument arrays, bounded threads, an input pixel cap, a processing timeout, and generated output paths.
- A video is not marked ready until the upload is complete, the entire source can be probed, source duration/dimensions pass configured limits, and all rendition playlists end cleanly.

## Known limitations and next steps

- Only fragmented MP4 and MPEG-TS are eligible for early playback. A normal MP4/MOV may have its index at the end and require seeking; it falls back to processing after the complete upload. The UI explains this compatibility rule.
- The range scheduler is local to a claimed video job. If a worker process crashes, the parent job lease recovers and all ranges are retried; individual range leases are not persisted. Running multiple service worker processes multiplies `TRANSCODE_WORKERS`, so operators must budget CPU and memory accordingly.
- Completed ranges are cached under `rendition-cache/{video_id}` using a key derived from the immutable source key/version, exact range, rendition ladder, segment duration, and encoding profile version. Cache entries are written to a temporary directory and become reusable only after all variant segments and metadata are complete. Local output segments hard-link to cache files when possible. The cache expires after `RENDITION_CACHE_TTL_SECONDS` (default 30 days), and deleting a video removes its cache namespace. This cache is local to the storage filesystem; workers on separate machines need shared cache storage before they can reuse each other's ranges.
- Cache settings are controlled by `RENDITION_CACHE_ENABLED` and `RENDITION_CACHE_TTL_SECONDS`. Bump the encoding profile version in the worker when codec options or output semantics change so incompatible segments do not get reused.
- The first implementation uses local filesystem staging. Production object storage must support workers reading committed parts before multipart upload completion, or use a separate durable chunk store.
- After a browser refresh, the uploader must reselect the same file. The page stores the session ID and file metadata per account, fingerprints file samples, asks the server for the committed offset, and resumes from there. It does not retain a browser file handle, so file selection is still required.
- Verify the FFmpeg behavior with slow uploads, pauses, worker restarts, and native HLS/hls.js clients before treating the feature as production ready. Add synchronized watch controls only as a separate feature.
