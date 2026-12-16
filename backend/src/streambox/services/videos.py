import uuid

from sqlalchemy.orm import Session

from streambox.domain.models import Video, VideoStatus


def get_video_status(session: Session, video_id: uuid.UUID) -> Video | None:
    return session.get(Video, video_id)


def safe_failure_message(video: Video) -> str | None:
    if video.status != VideoStatus.FAILED.value:
        return None
    if video.failure_code == "input_limits_exceeded":
        return "This video exceeds the processing limits."
    if video.failure_code == "source_invalid":
        return "We couldn't read this video. Try a different MP4 or MOV file."
    if video.failure_code == "transcode_timeout":
        return "Processing took too long for this video."
    return "Processing failed. Try uploading the video again."
