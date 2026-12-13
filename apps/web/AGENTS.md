# Web app agent instructions

Read the root `AGENTS.md` and `docs/architecture.md` first.

- Keep the app in React + TypeScript. Use the `/api` Vite proxy for local API calls.
- Treat upload, processing, ready, and failed states as distinct UI states when implementing the flow.
- Keep HLS playback in a dedicated player component. Prefer native HLS where supported and hls.js where needed; clean up media resources/listeners when a player unmounts.
- Never put server credentials, storage credentials, or private source-file URLs in frontend code.
- The share URL is public playback access; do not expose owner management actions from the watch page.
- The current page is a placeholder. Do not claim upload or playback works until connected to implemented API endpoints.
