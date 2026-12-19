import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from streambox.api.auth import current_user, get_db
from streambox.core.config import get_settings
from streambox.domain.models import User, Video
from streambox.services.uploads import create_video_upload
from streambox.services.videos import (
    ActiveProcessingError,
    NotCancellableError,
    get_video_status,
    list_user_videos,
    safe_failure_message,
    delete_user_video,
    stop_abandoned_video,
)
from streambox.storage.local import UploadTooLargeError
from streambox.transcoding.probe import InvalidMediaError, ProbeTimeoutError

router = APIRouter(prefix="/api/videos", tags=["videos"])


class VideoStatusResponse(BaseModel):
    id: uuid.UUID
    title: str
    status: str
    public_id: str | None = None
    watch_url: str | None = None
    error_message: str | None = None


@router.get("/{video_id}", response_model=VideoStatusResponse)
def read_video_status(
    video_id: uuid.UUID,
    session: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> VideoStatusResponse:
    video = get_video_status(session, video_id, user.id)
    if video is None:
        raise HTTPException(status_code=404, detail="Video not found.")
    public_id = video.public_id if video.status in {"streaming", "ready"} else None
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


@router.post("/{video_id}/cancel", response_model=VideoStatusResponse)
def cancel_video_processing(
    video_id: uuid.UUID,
    session: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> VideoStatusResponse:
    try:
        video = stop_abandoned_video(
            session, video_id, user.id, get_settings().storage_root
        )
    except ActiveProcessingError as exc:
        raise HTTPException(
            status_code=409,
            detail="The worker still holds this job. Stop the worker and wait for its lease to expire before stopping the video.",
        ) from exc
    except NotCancellableError as exc:
        raise HTTPException(status_code=409, detail="This video is no longer queued or processing.") from exc
    if video is None:
        raise HTTPException(status_code=404, detail="Video not found.")
    return VideoStatusResponse(
        id=video.id,
        title=video.title,
        status=video.status,
        error_message=safe_failure_message(video),
    )


@router.delete("/{video_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_video(
    video_id: uuid.UUID,
    session: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> None:
    try:
        deleted = delete_user_video(
            session,
            video_id,
            user.id,
            get_settings().storage_root,
        )
    except ActiveProcessingError as exc:
        raise HTTPException(
            status_code=409,
            detail="The worker still holds this job. Stop the worker and wait for its lease to expire before deleting the video.",
        ) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Video not found.")


@router.get("", response_model=list[VideoStatusResponse])
def list_videos(
    session: Session = Depends(get_db), user: User = Depends(current_user)
) -> list[VideoStatusResponse]:
    results = []
    for video in list_user_videos(session, user.id):
        public_id = video.public_id if video.status in {"streaming", "ready"} else None
        watch_url = None
        if public_id is not None:
            base_url = get_settings().public_web_base_url.rstrip("/")
            watch_url = f"{base_url}/watch/{public_id}"
        results.append(
            VideoStatusResponse(
                id=video.id,
                title=video.title,
                status=video.status,
                public_id=public_id,
                watch_url=watch_url,
                error_message=safe_failure_message(video),
            )
        )
    return results


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def upload_video(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    session: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, str]:
    settings = get_settings()
    try:
        video: Video = await create_video_upload(
            session=session,
            upload=file,
            title=title,
            storage_root=settings.storage_root,
            max_upload_bytes=settings.max_upload_bytes,
            probe_timeout_seconds=settings.probe_timeout_seconds,
            owner_id=user.id,
        )
    except UploadTooLargeError as exc:
        raise HTTPException(status_code=413, detail="The upload exceeds the configured size limit.") from exc
    except InvalidMediaError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ProbeTimeoutError as exc:
        raise HTTPException(status_code=422, detail="The video took too long to inspect.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        await file.close()
    return {"id": str(video.id), "status": video.status}
