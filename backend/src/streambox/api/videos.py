import uuid
from collections.abc import Generator

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from streambox.core.config import get_settings
from streambox.core.database import SessionLocal
from streambox.domain.models import Video
from streambox.services.uploads import create_video_upload
from streambox.services.videos import get_video_status, safe_failure_message
from streambox.storage.local import UploadTooLargeError
from streambox.transcoding.probe import InvalidMediaError

router = APIRouter(prefix="/api/videos", tags=["videos"])


class VideoStatusResponse(BaseModel):
    id: uuid.UUID
    title: str
    status: str
    public_id: str | None = None
    watch_url: str | None = None
    error_message: str | None = None


def get_db() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@router.get("/{video_id}", response_model=VideoStatusResponse)
def read_video_status(video_id: uuid.UUID, session: Session = Depends(get_db)) -> VideoStatusResponse:
    video = get_video_status(session, video_id)
    if video is None:
        raise HTTPException(status_code=404, detail="Video not found.")
    public_id = video.public_id if video.status == "ready" else None
    watch_url = None
    if public_id is not None:
        base_url = get_settings().public_web_base_url.rstrip("/")
        watch_url = f"{base_url}/watch/{public_id}"
    return VideoStatusResponse(
        id=video.id,
        title=video.title,
        status=video.status,
        public_id=public_id,
        watch_url=watch_url,
        error_message=safe_failure_message(video),
    )


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def upload_video(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    session: Session = Depends(get_db),
) -> dict[str, str]:
    settings = get_settings()
    try:
        video: Video = await create_video_upload(
            session=session,
            upload=file,
            title=title,
            storage_root=settings.storage_root,
            max_upload_bytes=settings.max_upload_bytes,
        )
    except UploadTooLargeError as exc:
        raise HTTPException(status_code=413, detail="The upload exceeds the configured size limit.") from exc
    except InvalidMediaError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        await file.close()
    return {"id": str(video.id), "status": video.status}
