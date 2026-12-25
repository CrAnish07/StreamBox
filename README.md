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
See [CONTRIBUTING.md](CONTRIBUTING.md) to install the development dependencies and run StreamBox locally. Coding agent instructions are in [AGENTS.md](AGENTS.md); see [the AI harness guide](docs/ai-harness.md) for how to use them.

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
3. Install the backend package and its Python dependencies with `python -m pip install -r requirements.txt`.
4. Apply the database schema with `cd backend && alembic upgrade head`.
5. Start the API, worker, and media server together from the repository root with `python -m streambox.dev`.
6. In another terminal, install and run the web app with `cd apps/web && npm install && npm run dev`.


The API, worker, and media server can be started together using `python -m streambox.dev`. The worker continuously polls the database for new processing jobs, so newly uploaded videos are processed automatically without restarting it. All services share configuration, domain models, and storage adapters from the same Python package. Relative storage paths and `.env` are resolved from the repository root, regardless of the process working directory.
### Accounts and access

The API uses invite-only email/password accounts. Set `AUTH_INVITE_CODE` to a high-entropy invite shared with the people allowed to register, and `SESSION_SECRET_KEY` to a separate random value of at least 32 characters before starting the API. For example, generate each value with `openssl rand -hex 32`. Apply the latest Alembic migration before starting. Sessions use an HttpOnly, SameSite=Lax cookie; production cookies require HTTPS because they are marked Secure outside `APP_ENV=development`.

Uploads and status/list endpoints require a signed-in account and return only that account's videos. Public watch links remain bearer links: anyone who has a ready video's link can watch it. The invite code is shared and does not expire, account recovery and email verification are not implemented, and a reverse proxy should add rate limits before public deployment. Existing videos from before the ownership migration have no owner and are therefore hidden from account libraries; assign them explicitly before using those records as an account.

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

The watch link uses `PUBLIC_WEB_BASE_URL`, and the HLS playlist URL uses `MEDIA_BASE_URL`. Keep LAN testing on a trusted network and use HTTPS for any public deployment. Do not port-forward the development servers directly to the internet.

Uploads also work over plain HTTP on the LAN. Browsers that disable Web Crypto on that origin cannot save a fingerprint for resuming an interrupted upload; use HTTPS or localhost for resume support.

## Current scaffold status

Video and processing-job persistence, multipart upload intake, a separate polling worker, local HLS delivery, and the web upload/status/watch flow are implemented. Invite-only account registration, cookie sessions, owner-scoped upload/status/listing, and the account library are also implemented. Invite-only watch rooms support up to four account members, shared playback controls, and persisted text chat; room membership does not make existing bearer HLS links private. Password recovery, email verification, and private playback are not implemented.
