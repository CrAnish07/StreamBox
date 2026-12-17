# StreamBox AI coding harness

This repository uses `AGENTS.md` as the shared instruction format for coding agents. The root file defines project-wide behavior; `backend/AGENTS.md` and `apps/web/AGENTS.md` add local conventions for their respective codebases.

## What an agent should load

1. `AGENTS.md` for project intent, current-state boundaries, architecture, and safety rules.
2. `README.md` for setup and repository layout.
3. `docs/architecture.md` for system design and requirements.
4. The closest scoped `AGENTS.md` before editing backend or frontend code.

## Suggested task brief

Use this shape when assigning a feature:

```text
Goal:
User-visible behavior:
API or data contract:
Constraints:
Out of scope:
Acceptance criteria:
```

## Change expectations

- Keep changes aligned with the upload → asynchronous processing → HLS playback flow.
- Make implementation status explicit. A directory, placeholder, or proposed API is not an implemented feature.
- Record durable architecture and API decisions in `docs/architecture.md`; keep transient task details in the change description.
- State the files changed and verification performed. If no verification was requested or performed, say so plainly.
- Do not introduce new queues, cloud vendors, auth providers, or deployment platforms without an explicit product need.

## Current scaffold limits

The app currently implements uploads, PostgreSQL video/job records, a separate processing worker, local HLS delivery, public bearer playback links, and invite-only accounts with owner-scoped video management. Keep this guide aligned with the implemented state and architecture document.
