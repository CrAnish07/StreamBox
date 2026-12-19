import logging
import os
import secrets
import shutil
import socket
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from streambox.core.config import Settings
from streambox.core.database import SessionLocal
from streambox.domain.models import JobStatus, ProcessingJob, Video, VideoStatus
from streambox.storage.local import (
    cleanup_stale_staging,
    new_staging_directory,
    publish_hls_directory,
    resolve_storage_key,
)
from streambox.transcoding.hls import TranscodingError, create_hls
from streambox.transcoding.probe import InvalidMediaError, ProbeTimeoutError, probe_video

logger = logging.getLogger(__name__)
NON_RETRYABLE_FAILURES = {
    "input_duration_exceeded",
    "input_dimensions_exceeded",
    "input_limits_exceeded",
}


@dataclass(frozen=True)
class JobClaim:
    job_id: uuid.UUID
    video_id: uuid.UUID
    original_key: str
    locked_by: str
    attempts: int


def make_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{secrets.token_hex(8)}"


def claim_next_job(session: Session, worker_id: str, settings: Settings) -> JobClaim | None:
    now = datetime.now(UTC)
    claim: JobClaim | None = None
    with session.begin():
        expired_exhausted = session.scalars(
            select(ProcessingJob)
            .where(
                ProcessingJob.status == JobStatus.PROCESSING.value,
                ProcessingJob.lease_until <= now,
                ProcessingJob.attempts >= settings.worker_max_attempts,
            )
            .with_for_update(skip_locked=True)
        ).all()
        for job in expired_exhausted:
            job.status = JobStatus.FAILED.value
            job.lease_until = None
            job.locked_by = None
            job.updated_at = now
            video = session.get(Video, job.video_id)
            if video is not None:
                video.status = VideoStatus.FAILED.value
                video.failure_code = "processing_failed"
                video.updated_at = now

        row = session.execute(
            select(ProcessingJob, Video)
            .join(Video, Video.id == ProcessingJob.video_id)
            .where(
                ProcessingJob.attempts < settings.worker_max_attempts,
                or_(
                    (ProcessingJob.status == JobStatus.PENDING.value)
                    & (ProcessingJob.available_at <= now),
                    (ProcessingJob.status == JobStatus.PROCESSING.value)
                    & (ProcessingJob.lease_until <= now),
                ),
            )
            .order_by(ProcessingJob.created_at)
            .with_for_update(of=ProcessingJob, skip_locked=True)
            .limit(1)
        ).first()
        if row is not None:
            job, video = row
            job.status = JobStatus.PROCESSING.value
            job.attempts += 1
            job.locked_by = worker_id
            job.lease_until = now + timedelta(seconds=settings.worker_lease_seconds)
            job.updated_at = now
            video.status = VideoStatus.PROCESSING.value
            video.failure_code = None
            video.updated_at = now
            claim = JobClaim(job.id, video.id, video.original_key, worker_id, job.attempts)
    return claim


def process_claim(claim: JobClaim, settings: Settings, worker_id: str) -> str:
    storage_root = settings.storage_root.resolve()
    stage_dir = new_staging_directory(storage_root, claim.job_id)
    failure_code = "worker_error"
    try:
        source = resolve_storage_key(storage_root, claim.original_key)
        info = probe_video(source, settings.probe_timeout_seconds)
        if info.duration_seconds > settings.max_input_duration_seconds:
            raise TranscodingError("input_duration_exceeded")
        if info.width > settings.max_input_width or info.height > settings.max_input_height:
            raise TranscodingError("input_dimensions_exceeded")
        create_hls(
            source,
            stage_dir,
            info,
            timeout_seconds=settings.transcode_timeout_seconds,
            max_duration_seconds=settings.max_input_duration_seconds,
            max_height=settings.max_input_height,
        )
        if _publish_output(claim, worker_id, stage_dir, storage_root):
            return "ready"
        return "stale"
    except InvalidMediaError as exc:
        failure_code = "source_invalid"
        logger.info("job_probe_failed reason=%s", exc.reason)
    except ProbeTimeoutError:
        failure_code = "probe_timeout"
    except TranscodingError as exc:
        failure_code = str(exc)
    except Exception:
        failure_code = "worker_error"
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)

    _record_failure(claim, worker_id, failure_code, settings)
    return failure_code


def renew_job_lease(claim: JobClaim, settings: Settings, worker_id: str) -> bool:
    now = datetime.now(UTC)
    with SessionLocal() as session, session.begin():
        result = session.execute(
            update(ProcessingJob)
            .where(
                ProcessingJob.id == claim.job_id,
                ProcessingJob.status == JobStatus.PROCESSING.value,
                ProcessingJob.locked_by == worker_id,
                ProcessingJob.lease_until > now,
            )
            .values(
                lease_until=now + timedelta(seconds=settings.worker_lease_seconds),
                updated_at=now,
            )
        )
        return result.rowcount == 1


def _heartbeat_claim(
    claim: JobClaim, settings: Settings, worker_id: str, stop: threading.Event
) -> None:
    while not stop.wait(settings.worker_heartbeat_seconds):
        try:
            if not renew_job_lease(claim, settings, worker_id):
                logger.warning("job_lease_lost job_id=%s", claim.job_id)
                return
        except Exception:
            logger.exception("job_lease_renewal_failed job_id=%s", claim.job_id)


def _publish_output(
    claim: JobClaim, worker_id: str, stage_dir: Path, storage_root: Path
) -> bool:
    now = datetime.now(UTC)
    with SessionLocal() as session:
        with session.begin():
            job = session.scalar(
                select(ProcessingJob)
                .where(ProcessingJob.id == claim.job_id)
                .with_for_update()
            )
            if (
                job is None
                or job.status != JobStatus.PROCESSING.value
                or job.locked_by != worker_id
            ):
                return False
            video = session.get(Video, claim.video_id)
            if video is None:
                return False
            video.hls_prefix = publish_hls_directory(storage_root, stage_dir, claim.video_id)
            video.status = VideoStatus.READY.value
            video.failure_code = None
            video.updated_at = now
            job.status = JobStatus.COMPLETE.value
            job.lease_until = None
            job.locked_by = None
            job.updated_at = now
    return True


def _record_failure(
    claim: JobClaim, worker_id: str, failure_code: str, settings: Settings
) -> None:
    now = datetime.now(UTC)
    with SessionLocal() as session:
        with session.begin():
            job = session.scalar(
                select(ProcessingJob)
                .where(ProcessingJob.id == claim.job_id)
                .with_for_update()
            )
            if (
                job is None
                or job.status != JobStatus.PROCESSING.value
                or job.locked_by != worker_id
            ):
                return
            video = session.get(Video, claim.video_id)
            job.lease_until = None
            job.locked_by = None
            job.updated_at = now
            if (
                claim.attempts < settings.worker_max_attempts
                and failure_code not in NON_RETRYABLE_FAILURES
            ):
                delay = min(30 * (2 ** (claim.attempts - 1)), 300)
                job.status = JobStatus.PENDING.value
                job.available_at = now + timedelta(seconds=delay)
                if video is not None:
                    video.status = VideoStatus.QUEUED.value
            else:
                job.status = JobStatus.FAILED.value
                if video is not None:
                    video.status = VideoStatus.FAILED.value
                    video.failure_code = failure_code
            if video is not None:
                video.updated_at = now


def run_worker() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    from streambox.core.config import get_settings

    settings = get_settings()
    if settings.worker_heartbeat_seconds <= 0 or settings.worker_lease_seconds < (
        settings.worker_heartbeat_seconds * 3
    ):
        raise ValueError("WORKER_LEASE_SECONDS must be at least three heartbeat intervals")
    if settings.worker_max_attempts < 1 or settings.worker_poll_seconds <= 0:
        raise ValueError("Worker attempts and poll interval must be positive")
    worker_id = make_worker_id()
    cleanup_stale_staging(
        settings.storage_root,
        settings.worker_lease_seconds + settings.transcode_timeout_seconds,
    )
    logger.info("worker_started")
    while True:
        session = SessionLocal()
        try:
            claim = claim_next_job(session, worker_id, settings)
        finally:
            session.close()
        if claim is None:
            time.sleep(settings.worker_poll_seconds)
            continue
        stop_heartbeat = threading.Event()
        heartbeat = threading.Thread(
            target=_heartbeat_claim,
            args=(claim, settings, worker_id, stop_heartbeat),
            daemon=True,
        )
        heartbeat.start()
        try:
            outcome = process_claim(claim, settings, worker_id)
        finally:
            stop_heartbeat.set()
            heartbeat.join()
        logger.info("job_finished outcome=%s", outcome)
