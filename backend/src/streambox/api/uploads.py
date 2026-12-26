import uuid
from datetime import UTC, datetime

from anyio import to_thread
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from streambox.api.auth import current_user, get_db
from streambox.core.config import get_settings
from streambox.domain.models import User, Video
from streambox.services.resumable_uploads import (
    UploadSessionError,
    append_upload_chunk,
    complete_upload_session,
    create_upload_session,
    get_upload_offset,
)
from streambox.transcoding.probe import InvalidMediaError, ProbeTimeoutError

router = APIRouter(prefix="/api/uploads", tags=["uploads"])


class CreateUploadRequest(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    expected_bytes: int = Field(gt=0)


class UploadSessionResponse(BaseModel):
    video_id: uuid.UUID
    upload_id: uuid.UUID
    chunk_size: int
    offset: int
    expected_bytes: int
    status: str


class UploadCompleteResponse(BaseModel):
    id: uuid.UUID
    status: str


def _http_error(exc: UploadSessionError) -> HTTPException:
    if exc.code == "not_found":
        return HTTPException(status_code=404, detail=str(exc))
    if exc.code == "upload_too_large":
        return HTTPException(status_code=413, detail=str(exc))
    if exc.code in {"offset_conflict", "incomplete_upload", "session_closed", "size_mismatch"}:
        headers = {"Upload-Offset": str(exc.offset)} if exc.offset is not None else None
        return HTTPException(status_code=409, detail=str(exc), headers=headers)
    if exc.code == "chunk_too_large":
        return HTTPException(status_code=413, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


@router.post("", response_model=UploadSessionResponse, status_code=status.HTTP_201_CREATED)
def start_upload(
    payload: CreateUploadRequest,
    session: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> UploadSessionResponse:
    settings = get_settings()
    try:
        video, upload = create_upload_session(
            session,
            user=user,
            title=payload.title,
            expected_bytes=payload.expected_bytes,
            settings=settings,
        )
    except UploadSessionError as exc:
        raise _http_error(exc) from exc
    return UploadSessionResponse(
        video_id=video.id,
        upload_id=upload.id,
        chunk_size=settings.upload_chunk_bytes,
        offset=upload.committed_bytes,
        expected_bytes=upload.expected_bytes,
        status=video.status,
    )


@router.patch("/{upload_id}", response_model=UploadSessionResponse)
async def write_upload_chunk(
    upload_id: uuid.UUID,
    request: Request,
    session: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> UploadSessionResponse:
    settings = get_settings()
    offset_header = request.headers.get("upload-offset")
    try:
        offset = int(offset_header) if offset_header is not None else -1
    except ValueError:
        offset = -1
    if offset < 0:
        raise HTTPException(status_code=400, detail="A valid Upload-Offset header is required.")

    body = bytearray()
    async for part in request.stream():
        if len(body) + len(part) > settings.upload_chunk_bytes:
            raise HTTPException(
                status_code=413,
                detail="The upload chunk exceeds the configured size limit.",
            )
        body.extend(part)
    owner_id = user.id

    def append_and_read() -> UploadSessionResponse:
        upload = append_upload_chunk(
            session,
            upload_id=upload_id,
            owner_id=owner_id,
            offset=offset,
            data=bytes(body),
            settings=settings,
        )
        video = session.get(Video, upload.video_id)
        return UploadSessionResponse(
            video_id=upload.video_id,
            upload_id=upload.id,
            chunk_size=settings.upload_chunk_bytes,
            offset=upload.committed_bytes,
            expected_bytes=upload.expected_bytes,
            status=video.status if video is not None else "uploading",
        )

    try:
        return await to_thread.run_sync(append_and_read)
    except UploadSessionError as exc:
        raise _http_error(exc) from exc


@router.head("/{upload_id}", status_code=status.HTTP_200_OK)
def read_upload_offset(
    upload_id: uuid.UUID,
    response: Response,
    session: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> None:
    try:
        upload = get_upload_offset(session, upload_id, user.id)
    except UploadSessionError as exc:
        raise _http_error(exc) from exc
    response.headers["Upload-Offset"] = str(upload.committed_bytes)
    response.headers["Upload-Length"] = str(upload.expected_bytes)
    is_expired = upload.state == "open" and upload.expires_at <= datetime.now(UTC)
    response.headers["Upload-State"] = "expired" if is_expired else upload.state


@router.post("/{upload_id}/complete", response_model=UploadCompleteResponse)
def finish_upload(
    upload_id: uuid.UUID,
    session: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> UploadCompleteResponse:
    settings = get_settings()
    try:
        video: Video = complete_upload_session(
            session,
            upload_id=upload_id,
            owner_id=user.id,
            settings=settings,
        )
    except UploadSessionError as exc:
        raise _http_error(exc) from exc
    except InvalidMediaError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ProbeTimeoutError as exc:
        raise HTTPException(status_code=422, detail="The video took too long to inspect.") from exc
    return UploadCompleteResponse(id=video.id, status=video.status)
