# Backend agent instructions

Read the root `AGENTS.md` and `docs/architecture.md` first.

- Keep the API (`api`) and worker (`worker`) as separate entry points and processes.
- Keep HTTP parsing/response code in `api`; put use cases in `services` and persistent entities/rules in `domain`.
- Keep storage provider details behind `storage` interfaces/adapters. API code should not serve HLS media files.
- Keep FFmpeg probing, command construction, and packaging in `transcoding`. Use argument arrays, safe generated paths, timeouts, and bounded resource use.
- Treat processing state transitions and retry behavior as explicit domain behavior; never silently mark a partially written output as ready.
- Keep configuration in `core/config.py` and `.env.example`. Do not hardcode credentials or environment-specific paths.
- Add dependencies only when a concrete feature requires them, and document operationally significant choices.
- The worker is currently a stub. Do not imply it processes jobs until the processing loop is implemented.
