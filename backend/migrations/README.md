# Database migrations

Schema changes are tracked with Alembic. From `backend/`, run `alembic upgrade head` after installing the backend package and starting PostgreSQL. The connection URL comes from `DATABASE_URL` (or `.env`).

The initial migration creates video metadata and one durable processing job per video. Job lease fields are present for the worker claim mechanism, which will be implemented in a later step.
