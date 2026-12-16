# StreamBox

StreamBox is an MVP for uploading a video, processing it into adaptive-bitrate HLS, and sharing a browser playback link.

## Architecture at a glance

- `apps/web`: React + TypeScript upload, dashboard, and watch page.
- `backend/src/streambox/api`: HTTP API for uploads, video metadata, status, and playback metadata.
- `backend/src/streambox/worker`: separate process for probing, FFmpeg transcoding, HLS packaging, and job updates.
- PostgreSQL stores application metadata and the initial durable job queue.
- Local filesystem storage is used during development. Production should use object storage and a CDN/static delivery layer.
- HLS is the VOD playback format. RTSP is a possible later live-ingest feature, not part of the upload flow.

See [the architecture and system design](docs/architecture.md) for the flow, requirements, and design decisions.
Coding agent instructions are in [AGENTS.md](AGENTS.md); see [the AI harness guide](docs/ai-harness.md) for how to use them.

## Repository layout

```text
apps/
  web/                         React + Vite frontend
backend/
  src/streambox/
    api/                       HTTP routes and app setup
    core/                      Configuration and shared infrastructure
    domain/                    Video and processing-job models/rules
    services/                  Upload and playback use cases
    storage/                   Local/object storage adapters
    transcoding/               FFmpeg command construction and probing
    worker/                    Background worker entry point and job loop
  migrations/                  Database migration history
docs/                          Architecture and product decisions
infra/                         Local and deployment infrastructure
```

## Local development

Prerequisites: Python 3.12+, Node.js 20+, Docker Compose, and FFmpeg. From the repository root:

1. Copy `.env.example` to `.env` and adjust values as needed.
2. Start the local database with `docker compose up -d postgres`.
3. Install the backend package with `python -m pip install -e ./backend`.
4. Apply the database schema with `cd backend && alembic upgrade head`.
5. Run the API with `uvicorn streambox.api.main:app --reload --app-dir backend/src`.
6. In another terminal, install and run the web app with `cd apps/web && npm install && npm run dev`.
7. Start the worker in a separate terminal with `cd backend && python -m streambox.worker`.
8. Start local HLS delivery in a separate terminal with `cd backend && python -m streambox.media`.

The API and worker are intentionally separate processes. They share configuration, domain models, and storage adapters from the same Python package. Relative storage paths and `.env` are resolved from the repository root, regardless of the process working directory.

## Current scaffold status

Video and processing-job persistence, multipart upload intake, a separate polling worker, local HLS delivery, and the web upload/status/watch flow are implemented. The worker claims jobs from PostgreSQL, retries failures, and writes HLS output to local storage. Authentication and owner listing are not wired up yet.
