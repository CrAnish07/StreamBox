# Progressive upload and playback

## Status

This design tracks [issue #3](https://github.com/CrAnish07/StreamBox/issues/3). Resumable chunk intake and a progressive FFmpeg worker path are implemented in the current branch. The progressive path is limited to recognizable fragmented MP4 and MPEG-TS prefixes. Other accepted MP4, MOV, and MKV files use upload-first processing. The new flow has not been verified end to end yet.

## Flow

```mermaid
flowchart LR
  U[Uploader browser] -->|Create session + sequential chunks| A[FastAPI]
  A -->|Owns session, offset and state| DB[(PostgreSQL)]
  A -->|Durable private chunks| S[Local upload staging]
  DB -->|Claim eligible job| W[Separate worker]
  S -->|Read committed chunks in order| W
  W -->|FFmpeg stdin| F[FFmpeg]
  F -->|Event playlists + closed segments| H[HLS storage]
  DB -->|Streaming link after first complete segments| V[Viewer browser]
  V -->|Playlist and segments| M[Static media server]
  M --> H
```

The API stores each bounded chunk under a server-generated key before advancing the durable upload offset. Chunk writes are sequential, and a retry of an already committed offset is accepted only when its length and SHA-256 match the stored record. `HEAD` reports the committed offset so the browser can recover from a lost response.

The worker claims an upload job only after a prefix is recognized as MPEG-TS or fragmented MP4. It feeds committed chunks to FFmpeg through a pipe while the upload is still open. On explicit upload completion, the worker feeds the remaining chunks, closes FFmpeg input, probes the assembled original, checks input limits, and finalizes the HLS playlists.

## Lifecycle and playback

```text
uploading -> processing -> streaming -> ready
uploading -> failed
processing -> failed
streaming -> failed
```

- `uploading`: the owner can send chunks; no public playback metadata is returned yet.
- `processing`: a worker is validating or encoding; playback is not available until HLS output is complete enough to play.
- `streaming`: each configured rendition has at least one closed segment referenced by its playlist. The owner library exposes the bearer watch link, and public playback metadata points at the event playlist.
- `ready`: the upload is complete, FFmpeg finalized output, and the source/output checks passed.
- `failed`: the owner receives a safe failure summary; playback metadata is unavailable.

Progressive HLS output uses an `EVENT` playlist with no `ENDLIST` while FFmpeg is running. Segment files are attempt-scoped and published only after closure; changing playlists are served without caching. On successful completion, FFmpeg adds `ENDLIST`. The watch page continues using the existing native HLS / hls.js player.

## Current API changes

- `POST /api/uploads` creates an authenticated session with expected size and returns the video ID, upload ID, offset, and chunk size.
- `PATCH /api/uploads/{upload_id}` appends a bounded octet-stream chunk at `Upload-Offset`.
- `HEAD /api/uploads/{upload_id}` returns `Upload-Offset`, `Upload-Length`, and session state.
- `POST /api/uploads/{upload_id}/complete` validates the assembled source and marks the upload complete. Repeating completion after a lost response returns the current video state.
- `GET /api/videos` and `GET /api/videos/{id}` include a watch link once a video is `streaming` or `ready`.
- `GET /api/playback/{public_id}` is available in `streaming` and `ready` states. The random public ID remains a bearer link.

The legacy multipart `POST /api/videos` path remains for compatibility. Upload limits are configured by `MAX_UPLOAD_BYTES`, `UPLOAD_CHUNK_BYTES`, `PROGRESSIVE_PROBE_BYTES`, and `UPLOAD_SESSION_TTL_SECONDS`.

## Reliability and safety

- PostgreSQL remains the durable coordinator and job queue; no new broker is introduced.
- The worker uses the existing lease and heartbeat. If a worker fails, a retry replays committed chunks into a new HLS attempt prefix rather than overwriting segments a viewer may have cached.
- Expired sessions are failed and their chunks are cleaned by the worker. Deleting a video removes its source, HLS files, and upload chunks.
- Source chunks stay outside the static media root. Public endpoints return playback metadata only, never owner data or source locations.
- FFmpeg uses argument arrays, bounded threads, an input pixel cap, a processing timeout, and generated output paths.
- A video is not marked ready until the upload is complete, the entire source can be probed, source duration/dimensions pass configured limits, and all rendition playlists end cleanly.

## Known limitations and next steps

- Only fragmented MP4 and MPEG-TS are eligible for early playback. A normal MP4/MOV may have its index at the end and require seeking; it falls back to processing after the complete upload. The UI explains this compatibility rule.
- The first implementation uses local filesystem staging. Production object storage must support workers reading committed parts before multipart upload completion, or use a separate durable chunk store.
- After a browser refresh, the uploader must reselect the same file. The page stores the session ID and file metadata per account, fingerprints file samples, asks the server for the committed offset, and resumes from there. It does not retain a browser file handle, so file selection is still required.
- Verify the FFmpeg behavior with slow uploads, pauses, worker restarts, and native HLS/hls.js clients before treating the feature as production ready. Add synchronized watch controls only as a separate feature.
