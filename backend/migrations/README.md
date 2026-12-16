# Database migrations

Schema changes are tracked with Alembic. From `backend/`, run `alembic upgrade head` after installing the backend package and starting PostgreSQL. The connection URL comes from `DATABASE_URL` (or `.env`).

The initial migration creates video metadata and one durable processing job per video. Its lease fields support PostgreSQL row-lock claims and recovery of jobs after a worker lease expires.
