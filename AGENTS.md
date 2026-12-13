# StreamBox agent instructions

## Project intent

StreamBox is a video-on-demand MVP. A user uploads a source video, a background worker creates adaptive-bitrate HLS output, and a browser plays that output from a shareable watch page.

Read `README.md` for the current repository state and `docs/architecture.md` for system boundaries and product requirements before changing architecture or adding a dependency.

## Important current-state boundary

This repository is an initial scaffold. Only the FastAPI health endpoint and a static React starter page exist. Uploads, authentication, persistence, job claiming, FFmpeg processing, HLS delivery, and playback are not implemented yet. Do not describe planned behavior as working behavior.

## Architecture rules

- Keep the API and media worker as separate processes. Share domain rules, configuration, storage adapters, and database code through `backend/src/streambox`.
- Keep request handlers small. Put application use cases in `services`, persistence/domain rules in `domain`, media storage behind `storage`, and FFmpeg orchestration in `transcoding`.
- Treat PostgreSQL as the initial metadata store and durable job queue. Do not add Redis, Celery, Kafka, or a microservice without a concrete requirement.
- Keep media bytes and HLS segments off the API response path. Use local storage in development and plan for object storage plus static/CDN delivery in production.
- HLS is the VOD browser playback protocol. RTSP is outside the upload flow and should only be added for an explicit live-ingest requirement.
- Preserve a stable API contract between `apps/web` and `backend`. Update relevant docs when the contract or architecture changes.
- Generate storage keys and public IDs on the server. Never derive filesystem paths directly from user-supplied filenames.

## Security and reliability

- Never commit secrets, credentials, real user media, or generated HLS output.
- Do not log uploaded file contents, credentials, local storage paths, raw FFmpeg commands, or unfiltered FFmpeg output to user-facing responses.
- Validate uploaded content using actual media probing; do not trust only the filename or browser-provided MIME type.
- Run FFmpeg with argument arrays, timeouts, resource limits, and controlled input/output paths. Never interpolate user input into a shell command.
- Worker jobs must eventually be safe to retry and recover after a process crash. Use a durable claim/lease mechanism before adding multiple workers.
- Public playback IDs are bearer links. Do not expose owner-only metadata or management operations through public playback endpoints.

## Implementation workflow

1. Inspect the relevant code and documentation before editing.
2. State the concrete behavior being added and keep the change within the requested scope.
3. Make the smallest coherent change; avoid placeholder abstractions that have no current consumer.
4. Update the architecture or API documentation when a design decision or contract changes.
5. Report what changed, what remains unimplemented, and any verification performed. Do not claim verification that was not run.

Do not install packages, run migrations, delete data, or run broad commands without a clear need. Ask before destructive or externally visible actions. Add or run tests only when requested by the user.

## Repository conventions

- Backend: Python 3.12+, package under `backend/src/streambox`, Ruff configuration in `backend/pyproject.toml`.
- Frontend: React + TypeScript + Vite under `apps/web`; keep browser-specific playback code in the frontend.
- Local database: PostgreSQL via root `compose.yaml`; credentials there are for local development only.
- Configuration: `.env.example` is the documented template; never place secrets in tracked files.
- Keep this file and scoped `AGENTS.md` files concise and specific. If instructions conflict, follow the user's request and the higher-priority system/developer instructions.
