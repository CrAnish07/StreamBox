import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from streambox.domain.models import Video, VideoStatus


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


def safe_failure_message(video: Video) -> str | None:
    if video.status != VideoStatus.FAILED.value:
        return None
    if video.failure_code == "input_limits_exceeded":
        return "This video exceeds the processing limits."
    if video.failure_code == "source_invalid":
        return "We couldn't read this video. Try a different MP4, MOV, or MKV file."
    if video.failure_code == "probe_timeout":
        return "This video took too long to inspect. Try uploading it again."
    if video.failure_code == "transcode_timeout":
        return "Processing took too long for this video."
    return "Processing failed. Try uploading the video again."
