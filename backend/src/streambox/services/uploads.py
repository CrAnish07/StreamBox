import secrets
import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from streambox.domain.models import JobStatus, ProcessingJob, Video, VideoStatus
from streambox.storage.local import store_upload
from streambox.transcoding.probe import validate_video


async def create_video_upload(
    *,
    session: Session,
    upload,
    title: str | None,
    storage_root: Path,
    max_upload_bytes: int,
    probe_timeout_seconds: int,
    owner_id: uuid.UUID,
) -> Video:
    storage_key, stored_path, _size = await store_upload(upload, storage_root, max_upload_bytes)
    try:
        validate_video(stored_path, probe_timeout_seconds)
        clean_title = (title or Path(upload.filename or "video").stem).strip()[:255] or "Untitled video"
        video = Video(
            id=uuid.uuid4(),
            owner_id=owner_id,
            public_id=secrets.token_urlsafe(16),
            title=clean_title,
            status=VideoStatus.QUEUED.value,
            original_key=storage_key,
        )
        video.job = ProcessingJob(status=JobStatus.PENDING.value)
        session.add(video)
        session.commit()
        session.refresh(video)
        return video
    except Exception:
        session.rollback()
        stored_path.unlink(missing_ok=True)
        raise
