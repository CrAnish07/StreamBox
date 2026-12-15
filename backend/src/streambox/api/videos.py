from collections.abc import Generator

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from streambox.core.config import get_settings
from streambox.core.database import SessionLocal
from streambox.domain.models import Video
from streambox.services.uploads import create_video_upload
from streambox.storage.local import UploadTooLargeError
from streambox.transcoding.probe import InvalidMediaError

router = APIRouter(prefix="/api/videos", tags=["videos"])


def get_db() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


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
