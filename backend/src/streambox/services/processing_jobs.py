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

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from streambox.core.config import Settings
from streambox.core.database import SessionLocal
from streambox.domain.models import (
    JobStatus,
    ProcessingJob,
    UploadChunk,
    UploadSession,
    Video,
    VideoStatus,
)
from streambox.storage.local import (
    cleanup_stale_staging,
    hls_root,
    resolve_storage_key,
)
from streambox.storage.resumable import remove_upload_chunks
from streambox.transcoding.hls import TranscodingError
from streambox.transcoding.probe import InvalidMediaError, ProbeTimeoutError, probe_video
from streambox.transcoding.progressive import (
    has_complete_hls,
    has_playable_hls,
    playlist_duration_seconds,
    start_progressive_hls,
)
from streambox.transcoding.ranged_hls import (
    cleanup_rendition_cache,
    create_ranged_hls,
)

logger = logging.getLogger(__name__)
NON_RETRYABLE_FAILURES = {
    "input_duration_exceeded",
    "input_dimensions_exceeded",
    "input_limits_exceeded",
}


class JobLeaseLost(RuntimeError):
    pass


@dataclass(frozen=True)
class JobClaim:
    job_id: uuid.UUID
    video_id: uuid.UUID
    original_key: str
    locked_by: str
    attempts: int
    upload_id: uuid.UUID | None = None
    progressive: bool = False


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
            select(ProcessingJob, Video, UploadSession)
            .join(Video, Video.id == ProcessingJob.video_id)
            .outerjoin(UploadSession, UploadSession.video_id == Video.id)
            .where(
                ProcessingJob.attempts < settings.worker_max_attempts,
                or_(
                    and_(
                        UploadSession.id.is_(None),
                        Video.status.in_([
                            VideoStatus.QUEUED.value,
                            VideoStatus.PROCESSING.value,
                            VideoStatus.STREAMING.value,
                        ]),
                    ),
                    and_(
                        UploadSession.state == "complete",
                        Video.status.in_([
                            VideoStatus.QUEUED.value,
                            VideoStatus.PROCESSING.value,
                            VideoStatus.STREAMING.value,
                        ]),
                    ),
                    and_(
                        UploadSession.state == "open",
                        UploadSession.progressive_eligible.is_(True),
                        Video.status.in_([
                            VideoStatus.UPLOADING.value,
                            VideoStatus.PROCESSING.value,
                            VideoStatus.STREAMING.value,
                        ]),
                    ),
                ),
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
            job, video, upload = row
            job.status = JobStatus.PROCESSING.value
            job.attempts += 1
            job.locked_by = worker_id
            job.lease_until = now + timedelta(seconds=settings.worker_lease_seconds)
            job.updated_at = now
            video.status = VideoStatus.PROCESSING.value
            video.failure_code = None
            video.updated_at = now
            progressive = (
                upload is not None
                and upload.state == "open"
                and upload.progressive_eligible
            )
            claim = JobClaim(
                job.id,
                video.id,
                video.original_key,
                worker_id,
                job.attempts,
                upload.id if upload is not None else None,
                progressive,
            )
    return claim


def process_claim(
    claim: JobClaim,
    settings: Settings,
    worker_id: str,
    lease_lost: threading.Event | None = None,
) -> str:
    if lease_lost is not None and lease_lost.is_set():
        return "stale"
    if claim.progressive and claim.upload_id is not None:
        return process_progressive_claim(claim, settings, worker_id, lease_lost)
    return process_ranged_claim(claim, settings, worker_id, lease_lost)


def process_ranged_claim(
    claim: JobClaim,
    settings: Settings,
    worker_id: str,
    lease_lost: threading.Event | None = None,
) -> str:
    storage_root = settings.storage_root.resolve()
    attempt_id = uuid.uuid4().hex
    output_key = f"hls/{claim.video_id.hex}/{attempt_id}"
    output_dir = resolve_storage_key(storage_root, output_key)
    staging_root = resolve_storage_key(storage_root, "staging")
    staging_root.mkdir(parents=True, exist_ok=True)
    failure_code = "ranged_transcode_failed"
    preserve_output = False
    try:
        source = resolve_storage_key(storage_root, claim.original_key)
        info = probe_video(source, settings.probe_timeout_seconds)
        if info.duration_seconds > settings.max_input_duration_seconds:
            raise TranscodingError("input_duration_exceeded")
        if info.width > settings.max_input_width or info.height > settings.max_input_height:
            raise TranscodingError("input_dimensions_exceeded")
        def publish_progress(_available_seconds: float) -> None:
            if lease_lost is not None and lease_lost.is_set():
                raise JobLeaseLost
            if not _publish_progressive_prefix(claim, worker_id, output_key):
                raise JobLeaseLost

        create_ranged_hls(
            source,
            output_dir,
            info,
            timeout_seconds=settings.transcode_timeout_seconds,
            max_duration_seconds=settings.max_input_duration_seconds,
            max_height=settings.max_input_height,
            probe_timeout_seconds=settings.probe_timeout_seconds,
            range_seconds=settings.transcode_range_seconds,
            worker_count=settings.transcode_workers,
            staging_root=staging_root,
            cache_root=resolve_storage_key(storage_root, "rendition-cache"),
            cache_namespace=claim.video_id.hex,
            source_identity=claim.original_key,
            cache_enabled=settings.rendition_cache_enabled,
            on_progress=publish_progress,
        )
        if lease_lost is not None and lease_lost.is_set():
            raise JobLeaseLost
        if _publish_progressive_output(claim, worker_id, output_key):
            preserve_output = True
            if claim.upload_id is not None:
                _cleanup_upload_chunks(storage_root, claim.upload_id)
            return "ready"
        raise JobLeaseLost
    except JobLeaseLost:
        _hide_stale_progressive_output(claim, worker_id)
        return "stale"
    except InvalidMediaError as exc:
        failure_code = "source_invalid"
        logger.info("job_probe_failed reason=%s", exc.reason)
    except ProbeTimeoutError:
        failure_code = "probe_timeout"
    except TranscodingError as exc:
        failure_code = str(exc)
    except Exception:
        failure_code = "ranged_transcode_failed"
    finally:
        if not preserve_output:
            shutil.rmtree(output_dir, ignore_errors=True)

    _record_failure(claim, worker_id, failure_code, settings)
    return failure_code


def process_progressive_claim(
    claim: JobClaim,
    settings: Settings,
    worker_id: str,
    lease_lost: threading.Event | None = None,
) -> str:
    storage_root = settings.storage_root.resolve()
    attempt_id = uuid.uuid4().hex
    output_key = f"hls/{claim.video_id.hex}/{attempt_id}"
    output_dir = resolve_storage_key(storage_root, output_key)
    process = None
    feeder_error: list[Exception] = []
    feeder_done = threading.Event()
    feeder_stop = threading.Event()
    failure_code = "progressive_failed"
    published = False
    preserve_output = False
    lease_lost_after_start = False
    try:
        process = start_progressive_hls(
            output_dir,
            max_pixels=settings.max_input_width * settings.max_input_height,
        )
        feeder = threading.Thread(
            target=_feed_upload_to_ffmpeg,
            args=(claim.upload_id, process, settings, feeder_error, feeder_done, feeder_stop),
            daemon=True,
        )
        feeder.start()
        deadline = time.monotonic() + settings.progressive_timeout_seconds
        last_duration_check = 0.0
        while process.poll() is None:
            if lease_lost is not None and lease_lost.is_set():
                raise JobLeaseLost
            if feeder_error:
                raise RuntimeError("progressive_input_failed")
            if time.monotonic() >= deadline:
                raise TimeoutError("progressive_timeout")
            now_monotonic = time.monotonic()
            if now_monotonic - last_duration_check >= 1.0:
                if playlist_duration_seconds(output_dir) > settings.max_input_duration_seconds:
                    raise TranscodingError("input_duration_exceeded")
                last_duration_check = now_monotonic
            if not published and has_playable_hls(output_dir):
                if not _publish_progressive_prefix(claim, worker_id, output_key):
                    raise JobLeaseLost
                published = True
            time.sleep(0.2)
        feeder.join(timeout=5)
        if feeder_error:
            raise RuntimeError("progressive_input_failed")
        if process.returncode != 0:
            raise RuntimeError("progressive_transcode_failed")
        if not feeder_done.is_set():
            raise RuntimeError("progressive_input_incomplete")
        source = resolve_storage_key(storage_root, claim.original_key)
        info = probe_video(source, settings.probe_timeout_seconds)
        if info.duration_seconds > settings.max_input_duration_seconds:
            raise TranscodingError("input_duration_exceeded")
        if info.width > settings.max_input_width or info.height > settings.max_input_height:
            raise TranscodingError("input_dimensions_exceeded")
        if not has_complete_hls(output_dir):
            raise TranscodingError("hls_output_incomplete")
        if lease_lost is not None and lease_lost.is_set():
            raise JobLeaseLost
        if _publish_progressive_output(claim, worker_id, output_key):
            preserve_output = True
            if claim.upload_id is not None:
                _cleanup_upload_chunks(storage_root, claim.upload_id)
            return "ready"
        raise JobLeaseLost
    except JobLeaseLost:
        lease_lost_after_start = True
    except InvalidMediaError as exc:
        failure_code = "source_invalid"
        logger.info("progressive_probe_failed reason=%s", exc.reason)
    except ProbeTimeoutError:
        failure_code = "probe_timeout"
    except TimeoutError:
        failure_code = "progressive_timeout"
    except TranscodingError as exc:
        failure_code = str(exc)
    except Exception:
        failure_code = "progressive_failed"
    finally:
        feeder_stop.set()
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except Exception:
                process.kill()
                process.wait()
        if "feeder" in locals():
            feeder.join(timeout=5)
        if not preserve_output:
            shutil.rmtree(output_dir, ignore_errors=True)

    if lease_lost_after_start:
        _hide_stale_progressive_output(claim, worker_id)
        return "stale"
    _record_failure(claim, worker_id, failure_code, settings)
    return failure_code


def _cleanup_upload_chunks(storage_root: Path, upload_id: uuid.UUID) -> None:
    try:
        remove_upload_chunks(storage_root, upload_id)
    except OSError:
        logger.warning("upload_chunk_cleanup_failed upload_id=%s", upload_id)


def cleanup_stale_progressive_outputs(storage_root: Path, stale_after_seconds: int) -> None:
    now = datetime.now(UTC)
    try:
        with SessionLocal() as session:
            rows = session.execute(
                select(Video.id, Video.hls_prefix, ProcessingJob.status, ProcessingJob.lease_until)
                .outerjoin(ProcessingJob, ProcessingJob.video_id == Video.id)
            ).all()
    except Exception:
        logger.exception("stale_progressive_output_scan_failed")
        return

    referenced_prefixes = {prefix for _video_id, prefix, _status, _lease in rows if prefix}
    active_video_ids = {
        video_id
        for video_id, _prefix, status, lease_until in rows
        if status == JobStatus.PROCESSING.value and lease_until is not None and lease_until > now
    }
    output_root = hls_root(storage_root)
    if not output_root.is_dir():
        return

    cutoff = time.time() - stale_after_seconds
    for video_dir in output_root.iterdir():
        if video_dir.is_symlink() or not video_dir.is_dir():
            continue
        try:
            video_id = uuid.UUID(hex=video_dir.name)
        except ValueError:
            continue
        if video_id in active_video_ids:
            continue
        for attempt_dir in video_dir.iterdir():
            if attempt_dir.is_symlink() or not attempt_dir.is_dir():
                continue
            try:
                uuid.UUID(hex=attempt_dir.name)
            except ValueError:
                continue
            prefix = f"hls/{video_dir.name}/{attempt_dir.name}"
            if prefix in referenced_prefixes:
                continue
            try:
                latest_update = attempt_dir.stat().st_mtime
                for entry in attempt_dir.iterdir():
                    if not entry.is_symlink():
                        latest_update = max(latest_update, entry.stat().st_mtime)
                if latest_update < cutoff:
                    shutil.rmtree(attempt_dir)
            except OSError:
                logger.warning("stale_progressive_output_cleanup_failed video_id=%s", video_id)


def _hide_stale_progressive_output(claim: JobClaim, worker_id: str) -> None:
    now = datetime.now(UTC)
    with SessionLocal() as session, session.begin():
        job = session.scalar(
            select(ProcessingJob).where(ProcessingJob.id == claim.job_id).with_for_update()
        )
        if (
            job is None
            or job.status != JobStatus.PROCESSING.value
            or job.locked_by != worker_id
        ):
            return
        video = session.get(Video, claim.video_id)
        if video is not None and video.status == VideoStatus.STREAMING.value:
            video.status = VideoStatus.PROCESSING.value
            video.updated_at = now


def _feed_upload_to_ffmpeg(
    upload_id: uuid.UUID | None,
    process,
    settings: Settings,
    errors: list[Exception],
    done: threading.Event,
    stop: threading.Event,
) -> None:
    if upload_id is None or process.stdin is None:
        errors.append(RuntimeError("missing_upload_input"))
        done.set()
        return
    offset = 0
    try:
        while not stop.is_set():
            with SessionLocal() as session:
                upload = session.get(UploadSession, upload_id)
                if upload is None:
                    raise RuntimeError("upload_session_missing")
                committed_bytes = upload.committed_bytes
                expected_bytes = upload.expected_bytes
                state = upload.state
                expires_at = upload.expires_at
                chunks = session.scalars(
                    select(UploadChunk)
                    .where(
                        UploadChunk.upload_id == upload_id,
                        UploadChunk.start_offset >= offset,
                        UploadChunk.start_offset + UploadChunk.byte_length <= committed_bytes,
                    )
                    .order_by(UploadChunk.start_offset)
                ).all()
            if state == "failed" or expires_at <= datetime.now(UTC):
                raise RuntimeError("upload_session_closed")
            for chunk in chunks:
                if chunk.start_offset != offset:
                    raise RuntimeError("upload_chunk_gap")
                source_chunk = resolve_storage_key(
                    settings.storage_root,
                    f"uploads/{upload_id.hex}/chunks/{chunk.start_offset:016x}",
                )
                with source_chunk.open("rb") as source:
                    written = 0
                    while data := source.read(1024 * 1024):
                        process.stdin.write(data)
                        written += len(data)
                if written != chunk.byte_length:
                    raise RuntimeError("upload_chunk_length_mismatch")
                offset += chunk.byte_length
            if state == "complete":
                if offset != expected_bytes or offset != committed_bytes:
                    raise RuntimeError("upload_size_mismatch")
                process.stdin.close()
                done.set()
                return
            if offset > committed_bytes:
                raise RuntimeError("upload_offset_mismatch")
            time.sleep(0.25)
        try:
            process.stdin.close()
        except Exception:
            pass
    except Exception as exc:
        errors.append(exc)
        try:
            process.stdin.close()
        except Exception:
            pass
    finally:
        done.set()


def _publish_progressive_prefix(
    claim: JobClaim, worker_id: str, output_key: str
) -> bool:
    now = datetime.now(UTC)
    with SessionLocal() as session, session.begin():
        job = session.scalar(
            select(ProcessingJob).where(ProcessingJob.id == claim.job_id).with_for_update()
        )
        if (
            job is None
            or job.status != JobStatus.PROCESSING.value
            or job.locked_by != worker_id
            or job.lease_until is None
            or job.lease_until <= now
        ):
            return False
        video = session.get(Video, claim.video_id)
        if video is None:
            return False
        video.hls_prefix = output_key
        video.status = VideoStatus.STREAMING.value
        video.failure_code = None
        video.updated_at = now
    return True


def _publish_progressive_output(
    claim: JobClaim, worker_id: str, output_key: str
) -> bool:
    now = datetime.now(UTC)
    with SessionLocal() as session, session.begin():
        job = session.scalar(
            select(ProcessingJob).where(ProcessingJob.id == claim.job_id).with_for_update()
        )
        if (
            job is None
            or job.status != JobStatus.PROCESSING.value
            or job.locked_by != worker_id
            or job.lease_until is None
            or job.lease_until <= now
        ):
            return False
        video = session.get(Video, claim.video_id)
        if video is None:
            return False
        video.hls_prefix = output_key
        video.status = VideoStatus.READY.value
        video.failure_code = None
        video.updated_at = now
        job.status = JobStatus.COMPLETE.value
        job.lease_until = None
        job.locked_by = None
        job.updated_at = now
    return True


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
    claim: JobClaim,
    settings: Settings,
    worker_id: str,
    stop: threading.Event,
    lease_lost: threading.Event,
) -> None:
    while not stop.wait(settings.worker_heartbeat_seconds):
        try:
            if not renew_job_lease(claim, settings, worker_id):
                logger.warning("job_lease_lost job_id=%s", claim.job_id)
                lease_lost.set()
                return
        except Exception:
            logger.exception("job_lease_renewal_failed job_id=%s", claim.job_id)


def _record_failure(
    claim: JobClaim, worker_id: str, failure_code: str, settings: Settings
) -> bool:
    now = datetime.now(UTC)
    terminal = False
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
                or job.lease_until is None
                or job.lease_until <= now
            ):
                return False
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
                    upload = (
                        session.get(UploadSession, claim.upload_id)
                        if claim.upload_id
                        else None
                    )
                    video.status = (
                        VideoStatus.UPLOADING.value
                        if claim.progressive and upload is not None and upload.state == "open"
                        else VideoStatus.QUEUED.value
                    )
            else:
                terminal = True
                job.status = JobStatus.FAILED.value
                if video is not None:
                    video.status = VideoStatus.FAILED.value
                    video.failure_code = failure_code
                if claim.upload_id is not None:
                    upload = session.scalar(
                        select(UploadSession)
                        .where(UploadSession.id == claim.upload_id)
                        .with_for_update()
                    )
                    if upload is not None and upload.state == "open":
                        upload.state = "failed"
            if video is not None:
                video.updated_at = now
    if terminal and claim.upload_id is not None:
        _cleanup_upload_chunks(settings.storage_root, claim.upload_id)
    return terminal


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
    if settings.transcode_workers < 1 or settings.transcode_range_seconds < 10:
        raise ValueError("Transcode workers must be positive and ranges at least 10 seconds")
    worker_id = make_worker_id()
    cleanup_stale_staging(
        settings.storage_root,
        settings.worker_lease_seconds + settings.transcode_timeout_seconds,
    )
    cleanup_stale_progressive_outputs(
        settings.storage_root,
        settings.worker_lease_seconds * 2 + 60,
    )
    cleanup_rendition_cache(
        resolve_storage_key(settings.storage_root, "rendition-cache"),
        settings.rendition_cache_ttl_seconds,
    )
    logger.info("worker_started")
    last_upload_cleanup = 0.0
    last_output_cleanup = time.monotonic()
    last_cache_cleanup = time.monotonic()
    while True:
        if time.monotonic() - last_upload_cleanup >= 60:
            cleanup_expired_upload_sessions(settings)
            last_upload_cleanup = time.monotonic()
        if time.monotonic() - last_output_cleanup >= 600:
            cleanup_stale_progressive_outputs(
                settings.storage_root,
                settings.worker_lease_seconds * 2 + 60,
            )
            last_output_cleanup = time.monotonic()
        if time.monotonic() - last_cache_cleanup >= 3_600:
            cleanup_rendition_cache(
                resolve_storage_key(settings.storage_root, "rendition-cache"),
                settings.rendition_cache_ttl_seconds,
            )
            last_cache_cleanup = time.monotonic()
        session = SessionLocal()
        try:
            claim = claim_next_job(session, worker_id, settings)
        finally:
            session.close()
        if claim is None:
            time.sleep(settings.worker_poll_seconds)
            continue
        stop_heartbeat = threading.Event()
        lease_lost = threading.Event()
        heartbeat = threading.Thread(
            target=_heartbeat_claim,
            args=(claim, settings, worker_id, stop_heartbeat, lease_lost),
            daemon=True,
        )
        heartbeat.start()
        try:
            outcome = process_claim(claim, settings, worker_id, lease_lost)
        finally:
            stop_heartbeat.set()
            heartbeat.join()
        logger.info("job_finished outcome=%s", outcome)


def cleanup_expired_upload_sessions(settings: Settings) -> None:
    now = datetime.now(UTC)
    with SessionLocal() as session, session.begin():
        candidates = session.execute(
            select(UploadSession.id, UploadSession.video_id)
            .where(
                UploadSession.state == "open",
                UploadSession.expires_at <= now,
            )
        ).all()
        for upload_id, video_id in candidates:
            job = session.scalar(
                select(ProcessingJob)
                .where(ProcessingJob.video_id == video_id)
                .with_for_update(skip_locked=True)
            )
            if job is None and session.scalar(
                select(ProcessingJob.id).where(ProcessingJob.video_id == video_id)
            ) is not None:
                continue  # Another transaction holds the job lock.
            upload = session.scalar(
                select(UploadSession)
                .where(
                    UploadSession.id == upload_id,
                    UploadSession.state == "open",
                    UploadSession.expires_at <= now,
                )
                .with_for_update(skip_locked=True)
            )
            if upload is None:
                continue
            video = session.get(Video, video_id)
            if video is None:
                continue
            if (
                job is not None
                and job.status == JobStatus.PROCESSING.value
                and job.lease_until is not None
                and job.lease_until > now
            ):
                continue
            upload.state = "failed"
            upload.updated_at = now
            video.status = VideoStatus.FAILED.value
            video.failure_code = "upload_expired"
            video.updated_at = now
            if job is not None and job.status == JobStatus.PENDING.value:
                job.status = JobStatus.FAILED.value
                job.updated_at = now
            elif job is not None and job.status == JobStatus.PROCESSING.value:
                job.status = JobStatus.FAILED.value
                job.lease_until = None
                job.locked_by = None
                job.updated_at = now
    # Retry cleanup of closed sessions if an earlier filesystem operation failed.
    with SessionLocal() as session:
        failed_ids = session.scalars(
            select(UploadSession.id).where(UploadSession.state == "failed")
        ).all()
    for upload_id in failed_ids:
        _cleanup_upload_chunks(settings.storage_root, upload_id)
