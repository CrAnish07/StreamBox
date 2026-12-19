# Progressive upload and playback design

## Status

This document is a proposed design for [issue #3](https://github.com/CrAnish07/StreamBox/issues/3). It is not implemented. The current flow still waits for an upload to finish before queuing FFmpeg processing, and playback metadata is available only after processing completes.

## Goal and scope

Let an uploader share a watch link while a supported source is still uploading. A viewer can start after the first complete HLS segments are published. The same HLS presentation grows as upload and encoding continue, then ends as a normal completed VOD presentation.

The first release covers one uploader, one video, one bearer watch link, and multiple viewers. It does not synchronize play/pause/seek, provide chat or watch rooms, support live cameras, or promise progressive playback for every MP4, MOV, and MKV file.

## Key design decisions

1. Keep FastAPI, PostgreSQL, the separate Python worker, FFmpeg, and the existing static media process. Do not add a broker for this feature.
2. Add an authenticated, resumable upload session. Persist chunks before acknowledging them and track a committed byte offset.
3. Keep FFmpeg out of the API request process. A worker reads durable chunks in order and feeds the source to FFmpeg as a stream.
4. Progressive mode is limited to media that can be demuxed from a forward-only input. Validate the actual container and codec from bytes. If the file is not suitable for progressive input, keep it upload-first and process it after upload completion.
5. Publish a live HLS event playlist and finalized segments as they become available. Do not expose a segment until FFmpeg has closed it.
6. Preserve the current public-ID bearer-link model. The watch URL becomes available when the video first becomes playable; playback metadata remains unavailable before then.

The format gate is essential: chunked HTTP transfer alone does not make an arbitrary media file streamable. The first implementation should select and test a narrow set of forward-readable input formats before advertising progressive mode.

## Proposed component flow

```mermaid
sequenceDiagram
  participant U as Uploader browser
  participant A as FastAPI
  participant D as PostgreSQL
  participant S as Durable upload staging
  participant W as Worker
  participant F as FFmpeg
  participant H as HLS storage
  participant M as Static media server
  participant V as Viewer browser

  U->>A: Create upload session (authenticated)
  A->>D: Create video + session (uploading)
  A-->>U: video ID, upload ID, chunk size, upload URL
  loop Upload continues while processing runs
    U->>A: PATCH chunk at committed offset
    A->>S: Persist chunk atomically
    A->>D: Advance committed offset
    A-->>U: New committed offset
    opt First eligible prefix (worker starts once and tails this session)
      W->>D: Claim progressive job
      W->>S: Read acknowledged chunks in order
      W->>F: Feed forward-only input; wait for more chunks
      F->>H: Publish completed segments + event playlists
    end
  end
  U->>A: Poll upload/video status
  A-->>U: uploading / streaming / ready / failed
  V->>A: GET playback metadata by public ID
  A-->>V: HLS URL once first segment is ready
  V->>M: Fetch playlist and completed segments
  U->>A: Complete upload
  A->>D: Mark input complete
  F->>H: Final segments and ENDLIST
  W->>D: Mark video ready
```

### Responsibilities

- **Web app:** create a session, send bounded sequential chunks, recover from a lost response by reading the server's committed offset, show upload/processing state, and reveal the share link when playback is available.
- **API:** authenticate session creation and chunk writes; enforce ownership, offset, size, expiry, and rate limits; persist chunks; expose upload and video status. It does not run FFmpeg or serve media bytes.
- **PostgreSQL:** store video state, upload-session state and committed offset, processing-job state/lease, and the active HLS attempt identifier. The offset is the source of truth for acknowledged bytes.
- **Upload staging:** store generated-key chunk objects or files outside the public media root. Acknowledged chunks must survive an API restart. Local files are suitable for development; production needs durable storage with readable committed chunks while the upload session remains open.
- **Worker:** claim eligible sessions through the existing database queue, read only acknowledged chunks in order, feed a forward-only input to FFmpeg, heartbeat its lease, and record safe failure codes.
- **FFmpeg:** probe/validate the supported input, then encode and package HLS with bounded duration, dimensions, time, CPU/thread use, and output paths. Run with argument arrays and without shell interpolation.
- **HLS storage and media server:** store progressive output under a separate generated attempt prefix. Serve only that prefix, with playlist no-store/no-cache headers and immutable caching for finalized segment files. Never place source chunks under the static media document root.
- **Viewer:** fetch public playback metadata only after the first playable playlist and segment are present, then use the existing native-HLS/hls.js player.

## Upload and processing lifecycle

Proposed video states:

| State | Meaning | Owner can see | Public playback |
| --- | --- | --- | --- |
| `uploading` | Chunks are being accepted; no playable HLS yet | Offset/progress | Not available |
| `processing` | Worker has claimed the session and is validating/encoding | Processing state | Not available yet |
| `streaming` | At least one complete segment and valid playlist are published | Progress and share link | Available |
| `ready` | Upload completed, FFmpeg finalized the playlists, and output passed checks | Complete | Available |
| `failed` | Upload or processing ended unsuccessfully | Safe failure message | Unavailable |

Only allow these transitions:

```text
uploading -> processing -> streaming -> ready
uploading -> failed
processing -> failed
streaming -> failed
```

The API marks upload completion explicitly. Reaching the expected byte count is not enough unless the client also finalizes the session and the server verifies the final size. A worker may begin progressive processing only after the input has enough bytes to identify a supported streamable format. Unsupported files stay on the existing upload-first path or receive a clear unsupported-progressive-mode response; the product decision between these behaviors should be made before implementation.

## HLS publication behavior

- Generate an opaque public ID and HLS attempt prefix on the server. Keep storage paths independent of the user-supplied filename.
- Write to an attempt-specific staging prefix. Publish a segment only after FFmpeg has closed it; update each variant playlist via temporary file plus atomic rename on local storage.
- Use an event-style playlist while encoding: append completed segments, omit `#EXT-X-ENDLIST`, and do not cache the playlist. Once FFmpeg exits successfully and output checks pass, append `#EXT-X-ENDLIST` and transition to `ready`.
- Expose the master playlist only after the required rendition playlists and their first complete segments are readable. Ensure playlist segment references point to the same attempt prefix.
- Never expose partial `.ts` or fragmented-MP4 segment files. Do not mark the video `ready` until the final playlists and all referenced output have been checked.
- On worker retry, use a new attempt prefix and update the active attempt only after the new output is playable. Do not overwrite segments that an existing viewer may have cached. Retain the previous attempt briefly for in-flight viewers, then clean it up.

## Proposed API contract

These are design endpoints; they do not exist yet.

- `POST /api/uploads` — authenticated; accepts title and expected size, creates an `uploading` video/session, and returns `{video_id, upload_id, chunk_size, offset, status}`.
- `PATCH /api/uploads/{upload_id}` — authenticated owner; accepts one bounded chunk with `Upload-Offset` (or an equivalent content-range contract). Persist it before returning the new offset. Reject gaps and conflicting retries. Repeating a previously committed chunk must be detectable and idempotent.
- `HEAD /api/uploads/{upload_id}` — authenticated owner; returns the committed offset and expiry so the client can resume after network loss.
- `POST /api/uploads/{upload_id}/complete` — authenticated owner; finalizes input, verifies total size, and returns current video state.
- `GET /api/videos/{id}` — retain the owner-scoped status endpoint, adding committed/expected bytes and a safe progress state where appropriate.
- `GET /api/playback/{public_id}` — public bearer endpoint; return playback metadata in `streaming` or `ready` state only. Return unavailable before a playable playlist exists and after failure.
- `DELETE /api/videos/{id}` — retain owner-only deletion; reject or stop active ingestion/processing safely, then remove staging chunks and HLS attempts.

Chunk size, total upload limit, expiry, and request rate limits should be configuration values with conservative defaults. Do not trust client MIME type or filename. The backend validates actual bytes and enforces the existing maximum input size/duration/dimensions.

## Recovery and concurrency

- Serialize writes per upload session with a database row lock or equivalent compare-and-swap on the committed offset. Persist a chunk to a temporary generated key, fsync/complete it, then commit the offset. Reconcile an unreferenced chunk left by a crash before accepting the next offset.
- A worker claims only one processing job per video using the existing PostgreSQL lease pattern. Upload sessions have a separate expiry/heartbeat policy; do not hold a worker lease while waiting indefinitely for the first upload byte.
- If the worker crashes, a replacement may replay the acknowledged source from byte zero into a new HLS attempt. Use bounded retries and limits. A viewer may need to reload if an attempt fails; the API must never return an incomplete playlist as a successful ready stream.
- A disconnected uploader can resume from the committed offset until the session expires. An expired or abandoned session is failed and its chunks are cleaned by a bounded background cleanup task.
- Apply per-account active-upload and active-transcode limits, storage quotas, upload timeouts, FFmpeg timeouts, and cleanup limits before exposing the endpoint publicly.

## Security and operational requirements

- Upload and management endpoints require the current authenticated session and check owner ID on every request. Public playback remains a bearer link and returns no owner or source-upload metadata.
- Use generated IDs and storage keys. Keep original chunks private and outside the media server's document root.
- Keep the media server read-only. It serves HLS output only; uploads and source data never pass through viewer routes.
- Configure CORS for the web origin, correct HLS MIME types, short/no cache on changing playlists, and long immutable cache on attempt-scoped segment files.
- Record structured state changes, upload bytes, processing duration, retry count, and categorized failures. Do not log file contents, credentials, local paths, raw FFmpeg commands, or raw FFmpeg output.
- Monitor active upload count, stale sessions, queue age, worker leases, disk/object-storage usage, and HLS output bytes.

## Implementation sequence

1. **Format spike:** validate FFmpeg probing and continuous input for candidate formats, with slow uploads, pauses, truncation, and finalization. Select the initial progressive format and segment/container settings. Keep the feature blocked until this succeeds.
2. **Upload sessions:** add session persistence, bounded sequential chunks, offset/resume semantics, ownership, limits, expiry, and cleanup. Initially finalize into the existing upload-first worker flow.
3. **Progressive worker:** consume durable acknowledged chunks through a forward-only source, produce attempt-scoped event HLS, and expose safe lifecycle state.
4. **Playback:** expose playback metadata at `streaming`, verify playlist refresh and segment availability in native HLS and hls.js, then finalize with `ENDLIST`.
5. **Hardening:** crash/retry behavior, concurrent viewers, cancellation/deletion races, quotas, observability, and production storage semantics.

Do not add synchronized watch rooms, chat, or multiple concurrent source streams until this vertical slice is stable. They require a separate session/presence/control-plane design.

## Open decisions before coding

- Which progressive input container(s) can be supported reliably in the first release?
- For unsupported-but-valid media, should StreamBox fall back to upload-first processing or reject the progressive upload request?
- What upload chunk size, session expiry, and maximum concurrent uploads are appropriate for the initial deployment?
- Should a failed progressive attempt keep the share link unavailable until retry, or allow a viewer to follow a replacement attempt?
- What storage target will production use, and can workers read committed chunks while the multipart upload is still open?
