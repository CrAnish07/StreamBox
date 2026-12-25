import uuid
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from streambox.domain.models import JobStatus, ProcessingJob, UploadSession, Video, VideoStatus
from streambox.storage.local import delete_job_staging, delete_storage_key
from streambox.storage.resumable import remove_upload_chunks


class ActiveProcessingError(ValueError):
    pass


class NotCancellableError(ValueError):
    pass


def get_video_status(
    session: Session, video_id: uuid.UUID, owner_id: uuid.UUID
) -> Video | None:
    return session.scalar(
        select(Video).where(Video.id == video_id, Video.owner_id == owner_id)
    )


def list_user_videos(session: Session, owner_id: uuid.UUID) -> list[Video]:
    statement = (
        select(Video)
        .where(Video.owner_id == owner_id)
        .order_by(Video.created_at.desc())
    )
    return list(session.scalars(statement))


def stop_abandoned_video(
    session: Session, video_id: uuid.UUID, owner_id: uuid.UUID, storage_root: Path
) -> Video | None:
    row = session.execute(
        select(Video, ProcessingJob)
        .join(ProcessingJob, ProcessingJob.video_id == Video.id)
        .where(Video.id == video_id, Video.owner_id == owner_id)
        .with_for_update(of=ProcessingJob)
    ).first()
    if row is None:
        return None

    video, job = row
    now = datetime.now(UTC)
    if (
        job.status == JobStatus.PROCESSING.value
        and job.lease_until is not None
        and job.lease_until > now
    ):
        raise ActiveProcessingError
    if job.status not in {JobStatus.PENDING.value, JobStatus.PROCESSING.value}:
        raise NotCancellableError

    job.status = JobStatus.FAILED.value
    job.lease_until = None
    job.locked_by = None
    job.updated_at = now
    video.status = VideoStatus.FAILED.value
    video.failure_code = "processing_cancelled"
    video.updated_at = now
    upload = session.scalar(
        select(UploadSession).where(UploadSession.video_id == video.id).with_for_update()
    )
    upload_id = None
    if upload is not None and upload.state == "open":
        upload.state = "failed"
        upload_id = upload.id
    session.commit()
    if upload_id is not None:
        remove_upload_chunks(storage_root, upload_id)
    session.refresh(video)
    return video


def delete_user_video(
    session: Session, video_id: uuid.UUID, owner_id: uuid.UUID, storage_root: Path
) -> bool:
    video = session.scalar(
        select(Video).where(Video.id == video_id, Video.owner_id == owner_id)
    )
    if video is None:
        return False

    job = session.scalar(
        select(ProcessingJob)
        .where(ProcessingJob.video_id == video.id)
        .with_for_update()
    )
    if (
        job is not None
        and job.status == JobStatus.PROCESSING.value
        and job.lease_until is not None
        and job.lease_until > datetime.now(UTC)
    ):
        raise ActiveProcessingError

    upload = session.scalar(
        select(UploadSession).where(UploadSession.video_id == video.id).with_for_update()
    )
    delete_storage_key(storage_root, video.original_key)
    delete_storage_key(storage_root, video.hls_prefix)
    delete_storage_key(storage_root, f"rendition-cache/{video.id.hex}")
    if upload is not None:
        remove_upload_chunks(storage_root, upload.id)
    if job is not None:
        delete_job_staging(storage_root, job.id)
        session.delete(job)
    session.delete(video)
    session.commit()
    return True


def safe_failure_message(video: Video) -> str | None:
    if video.status != VideoStatus.FAILED.value:
        return None
    if video.failure_code == "input_limits_exceeded":
        return "This video exceeds the processing limits."
    if video.failure_code == "input_duration_exceeded":
        return "This video is longer than the configured duration limit."
    if video.failure_code == "input_dimensions_exceeded":
        return "This video's resolution exceeds the configured limit."
    if video.failure_code == "processing_cancelled":
        return "Processing was stopped. Upload the video again when you're ready."
    if video.failure_code == "upload_expired":
        return "This upload session expired. Start the upload again."
    if video.failure_code == "source_invalid":
        return "We couldn't read this video. Try a different MP4, MOV, or MKV file."
    if video.failure_code == "probe_timeout":
        return "This video took too long to inspect. Try uploading it again."
    if video.failure_code == "transcode_timeout":
        return "Processing took too long for this video."
    return "Processing failed. Try uploading the video again."
