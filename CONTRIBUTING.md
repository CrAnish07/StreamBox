# Contributing to StreamBox

This guide covers the tools and dependencies needed to work on StreamBox locally. Read [the architecture guide](docs/architecture.md) and [the agent instructions](AGENTS.md) before changing system boundaries or behavior.

## Required tools

- **Python 3.12 or newer** with `pip` for the FastAPI backend, database migrations, and worker.
- **Node.js 20 or newer** with `npm` for the React, TypeScript, and Vite web app.
- **Docker with Docker Compose v2** to run the local PostgreSQL database.
- **FFmpeg**, including both `ffmpeg` and `ffprobe` on `PATH`. The worker uses these for media inspection and HLS transcoding.
- **Git** to clone the repository and manage changes.

PostgreSQL 16 is provided by the repository's Compose configuration, so a separate local PostgreSQL installation is not needed for the default setup.

## Install project dependencies

From the repository root, create and activate a virtual environment, then install the backend package and its dependencies:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

The Python dependency source of truth is `backend/pyproject.toml`. The root `requirements.txt` installs that package in editable mode.

Install the frontend dependencies from the web app directory:

```sh
cd apps/web
npm install
cd ../..
```

The frontend stack is React 18, TypeScript 5, Vite 6, and hls.js. Exact dependency ranges are declared in `apps/web/package.json`.

## Configure and start local services

1. Copy `.env.example` to `.env`. Set `AUTH_INVITE_CODE` and `SESSION_SECRET_KEY` to long random values before registering accounts; the README has account and LAN setup details.
2. Start PostgreSQL from the repository root:

   ```sh
   docker compose up -d postgres
   ```

3. Apply database migrations:

   ```sh
   cd backend
   alembic upgrade head
   cd ..
   ```

4. Start the API, web app, worker, and local media server in separate terminals:

   ```sh
   uvicorn streambox.api.main:app --reload --app-dir backend/src
   ```

   ```sh
   cd apps/web && npm run dev
   ```

   ```sh
   cd backend && python -m streambox.worker
   ```

   ```sh
   cd backend && python -m streambox.media
   ```

The API, worker, and media server share the installed backend package and `.env` configuration. The worker and media server are separate processes from the API.

## Dependency changes

- Add or update backend runtime dependencies in `backend/pyproject.toml`; do not duplicate the dependency list in `requirements.txt`.
- Add or update frontend dependencies in `apps/web/package.json` and commit the corresponding npm lockfile when present.
- Keep external system requirements such as FFmpeg and Docker documented here and in the relevant operational docs. Do not try to install them through pip or npm.
- Avoid adding a new service or framework unless there is a concrete project requirement. See `AGENTS.md` and `docs/architecture.md` for the current architecture constraints.

## Before submitting a change

- Keep API and worker responsibilities separate and preserve the API contract used by `apps/web`.
- Update relevant docs when a contract, setup requirement, or architecture decision changes.
- Do not commit `.env`, credentials, real media, or generated HLS output.
- Report checks you ran accurately. Tests are not required unless the change request or maintainer asks for them.
