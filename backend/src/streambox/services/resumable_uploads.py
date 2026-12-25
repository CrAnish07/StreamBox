import secrets
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from streambox.core.config import Settings
from streambox.domain.models import (
    JobStatus,
    ProcessingJob,
    UploadChunk,
    UploadSession,
    User,
    Video,
    VideoStatus,
)
from streambox.storage.resumable import (
    assemble_upload,
    hash_bytes,
    is_progressive_input_prefix,
    persist_chunk,
    read_upload_prefix,
    remove_upload_chunks,
)
from streambox.storage.local import resolve_storage_key
from streambox.transcoding.probe import InvalidMediaError, validate_video


class UploadSessionError(ValueError):
    def __init__(self, code: str, message: str, *, offset: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.offset = offset


def create_upload_session(
    session: Session,
    *,
    user: User,
    title: str | None,
    expected_bytes: int,
    settings: Settings,
) -> tuple[Video, UploadSession]:
    if expected_bytes <= 0:
        raise UploadSessionError("empty_upload", "The uploaded file is empty.")
    if expected_bytes > settings.max_upload_bytes:
        raise UploadSessionError(
            "upload_too_large", "The upload exceeds the configured size limit."
        )
    clean_title = (title or "video").strip()[:255] or "Untitled video"
    video_id = uuid.uuid4()
    now = datetime.now(UTC)
    video = Video(
        id=video_id,
        owner_id=user.id,
        public_id=secrets.token_urlsafe(16),
        title=clean_title,
        status=VideoStatus.UPLOADING.value,
        original_key=f"originals/{video_id.hex}",
    )
    video.job = ProcessingJob(status=JobStatus.PENDING.value)
    upload = UploadSession(
        id=uuid.uuid4(),
        video_id=video_id,
        expected_bytes=expected_bytes,
        committed_bytes=0,
        state="open",
        expires_at=now + timedelta(seconds=settings.upload_session_ttl_seconds),
    )
    session.add(video)
    session.flush()
    session.add(upload)
    session.commit()
    session.refresh(video)
    session.refresh(upload)
    return video, upload


def _get_owned_upload(
    session: Session,
    upload_id: uuid.UUID,
    owner_id: uuid.UUID,
    *,
    lock: bool,
) -> tuple[UploadSession, Video]:
    query = select(UploadSession).where(UploadSession.id == upload_id)
    if lock:
        query = query.with_for_update()
    upload = session.scalar(query)
    if upload is None:
        raise UploadSessionError("not_found", "Upload session not found.")
    video = session.get(Video, upload.video_id)
    if video is None or video.owner_id != owner_id:
        raise UploadSessionError("not_found", "Upload session not found.")
    return upload, video


def get_upload_offset(session: Session, upload_id: uuid.UUID, owner_id: uuid.UUID) -> UploadSession:
    upload, _video = _get_owned_upload(session, upload_id, owner_id, lock=False)
    return upload


def append_upload_chunk(
    session: Session,
    *,
    upload_id: uuid.UUID,
    owner_id: uuid.UUID,
    offset: int,
    data: bytes,
    settings: Settings,
) -> UploadSession:
    if not data:
        raise UploadSessionError("empty_chunk", "Upload chunks cannot be empty.")
    if len(data) > settings.upload_chunk_bytes:
        raise UploadSessionError(
            "chunk_too_large", "The upload chunk exceeds the configured size limit."
        )

    upload, _video = _get_owned_upload(session, upload_id, owner_id, lock=True)
    now = datetime.now(UTC)
    if upload.state != "open" or upload.expires_at <= now:
        raise UploadSessionError(
            "session_closed",
            "This upload session is closed or expired.",
            offset=upload.committed_bytes,
        )
    digest = hash_bytes(data)
    if offset < upload.committed_bytes:
        prior = session.scalar(
            select(UploadChunk).where(
                UploadChunk.upload_id == upload.id,
                UploadChunk.start_offset == offset,
            )
        )
        if prior is not None and prior.byte_length == len(data) and prior.sha256 == digest:
            return upload
        raise UploadSessionError(
            "offset_conflict",
            "This chunk does not match the previously committed data.",
            offset=upload.committed_bytes,
        )
    if offset != upload.committed_bytes:
        raise UploadSessionError(
            "offset_conflict", "Upload chunks must be sent in order.", offset=upload.committed_bytes
        )
    if offset + len(data) > upload.expected_bytes:
        raise UploadSessionError(
            "size_mismatch",
            "The chunk would exceed the declared upload size.",
            offset=upload.committed_bytes,
        )

    # Write the chunk durably before advancing the database offset. If the DB
    # commit fails, a retry may safely replace this uncommitted deterministic key.
    persist_chunk(settings.storage_root, upload.id, offset, data)
    session.add(
        UploadChunk(
            upload_id=upload.id,
            start_offset=offset,
            byte_length=len(data),
            sha256=digest,
        )
    )
    upload.committed_bytes += len(data)
    upload.updated_at = now
    session.flush()
    probe_target = min(settings.progressive_probe_bytes, upload.expected_bytes)
    if not upload.progressive_checked and upload.committed_bytes >= probe_target:
        chunks = session.scalars(
            select(UploadChunk)
            .where(UploadChunk.upload_id == upload.id)
            .order_by(UploadChunk.start_offset)
        ).all()
        prefix = read_upload_prefix(
            settings.storage_root,
            upload.id,
            (chunk.start_offset for chunk in chunks),
            settings.progressive_probe_bytes,
        )
        upload.progressive_checked = True
        upload.progressive_eligible = is_progressive_input_prefix(prefix)
    session.commit()
    session.refresh(upload)
    return upload


def complete_upload_session(
    session: Session,
    *,
    upload_id: uuid.UUID,
    owner_id: uuid.UUID,
    settings: Settings,
) -> Video:
    upload, video = _get_owned_upload(session, upload_id, owner_id, lock=True)
    now = datetime.now(UTC)
    if upload.state == "complete":
        return video
    if upload.state != "open" or upload.expires_at <= now:
        raise UploadSessionError(
            "session_closed",
            "This upload session is closed or expired.",
            offset=upload.committed_bytes,
        )
    if upload.committed_bytes != upload.expected_bytes:
        raise UploadSessionError(
            "incomplete_upload", "The upload is incomplete.", offset=upload.committed_bytes
        )

    chunks = session.scalars(
        select(UploadChunk)
        .where(UploadChunk.upload_id == upload.id)
        .order_by(UploadChunk.start_offset)
    ).all()
    cursor = 0
    for chunk in chunks:
        if chunk.start_offset != cursor:
            raise UploadSessionError("chunk_gap", "The upload is missing data.", offset=cursor)
        cursor += chunk.byte_length
    if cursor != upload.expected_bytes:
        raise UploadSessionError("chunk_gap", "The upload is missing data.", offset=cursor)

    source_path = resolve_storage_key(settings.storage_root, video.original_key)
    try:
        assemble_upload(
            settings.storage_root,
            (f"uploads/{upload.id.hex}/chunks/{chunk.start_offset:016x}" for chunk in chunks),
            video.original_key,
        )
        validate_video(source_path, settings.probe_timeout_seconds)
    except InvalidMediaError as exc:
        if exc.reason in {"ffprobe_unavailable", "ffprobe_failed", "ffprobe_invalid_response"}:
            session.rollback()
            source_path.unlink(missing_ok=True)
            raise
        session.rollback()
        video = session.get(Video, upload.video_id)
        upload = session.scalar(select(UploadSession).where(UploadSession.id == upload_id))
        if video is not None:
            video.status = VideoStatus.FAILED.value
            video.failure_code = "source_invalid"
        if upload is not None:
            upload.state = "failed"
        job = (
            session.scalar(select(ProcessingJob).where(ProcessingJob.video_id == video.id))
            if video is not None
            else None
        )
        if job is not None:
            job.status = JobStatus.FAILED.value
            job.lease_until = None
            job.locked_by = None
        session.commit()
        source_path.unlink(missing_ok=True)
        remove_upload_chunks(settings.storage_root, upload_id)
        raise
    except Exception:
        session.rollback()
        source_path.unlink(missing_ok=True)
        raise

    upload.state = "complete"
    upload.updated_at = now
    job = session.scalar(select(ProcessingJob).where(ProcessingJob.video_id == video.id))
    if job is None:
        video.job = ProcessingJob(status=JobStatus.PENDING.value)
        video.status = VideoStatus.QUEUED.value
    elif job.status == JobStatus.PENDING.value:
        video.status = VideoStatus.QUEUED.value
    video.failure_code = None
    session.commit()
    session.refresh(video)
    return video
