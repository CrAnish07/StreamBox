from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from streambox.api.videos import get_db
from streambox.core.config import get_settings
from streambox.services.playback import get_ready_playback

router = APIRouter(prefix="/api/playback", tags=["playback"])


class PlaybackResponse(BaseModel):
    title: str
    hls_url: str
    is_live: bool


@router.get("/{public_id}", response_model=PlaybackResponse)
def read_playback(public_id: str, session: Session = Depends(get_db)) -> PlaybackResponse:
    result = get_ready_playback(session, public_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Video not found or not ready.")
    title, storage_prefix, is_live = result
    media_base_url = get_settings().media_base_url.rstrip("/")
    relative_path = storage_prefix.removeprefix("hls/")
    return PlaybackResponse(
        title=title,
        hls_url=f"{media_base_url}/{relative_path}/master.m3u8",
        is_live=is_live,
    )
