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

### Test from another device on your LAN

The default URLs use `localhost`, which works only on the computer running StreamBox. To test from another device on the same trusted network:

1. Find the host computer's LAN IP (on macOS Wi-Fi, run `ipconfig getifaddr en0`).
2. In `.env`, replace `192.168.1.23` below with that IP:

   ```dotenv
   WEB_ORIGIN=http://192.168.1.23:5173
   MEDIA_HOST=0.0.0.0
   MEDIA_BASE_URL=http://192.168.1.23:8001
   PUBLIC_WEB_BASE_URL=http://192.168.1.23:5173
   ```

3. Restart the API and media server so they reload `.env`. Start Vite with `cd apps/web && npm run dev -- --host 0.0.0.0`.
4. Allow inbound connections to ports `5173` and `8001` in the host firewall, then open `http://192.168.1.23:5173` on the other device.

The watch link uses `PUBLIC_WEB_BASE_URL`, and the HLS playlist URL uses `MEDIA_BASE_URL`. Keep this setup on a trusted LAN: uploads and status endpoints do not require authentication. For access over the public internet, deploy behind a domain with HTTPS and add authentication before exposing upload or management endpoints. Do not port-forward the development servers directly to the internet.

## Current scaffold status

Video and processing-job persistence, multipart upload intake, a separate polling worker, local HLS delivery, and the web upload/status/watch flow are implemented. The worker claims jobs from PostgreSQL, retries failures, and writes HLS output to local storage. Authentication and owner listing are not wired up yet.
