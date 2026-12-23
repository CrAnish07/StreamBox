from sqlalchemy import select
from sqlalchemy.orm import Session

from streambox.domain.models import Video, VideoStatus


def get_ready_playback(session: Session, public_id: str) -> tuple[str, str, bool] | None:
    video = session.scalar(
        select(Video).where(
            Video.public_id == public_id,
            Video.status.in_([VideoStatus.STREAMING.value, VideoStatus.READY.value]),
            Video.hls_prefix.is_not(None),
        )
    )
    if video is None or video.hls_prefix is None:
        return None
    return video.title, video.hls_prefix, video.status == VideoStatus.STREAMING.value
