import asyncio
import secrets
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from streambox.api.auth import COOKIE_NAME, _session_user_id, current_user, get_db
from streambox.core.database import SessionLocal
from streambox.domain.models import (
    User,
    Video,
    VideoStatus,
    WatchRoom,
    WatchRoomMember,
    WatchRoomMessage,
)

router = APIRouter(prefix="/api/rooms", tags=["watch rooms"])
connections: dict[uuid.UUID, set[WebSocket]] = defaultdict(set)


class CreateRoom(BaseModel):
    video_id: uuid.UUID


class JoinRoom(BaseModel):
    invite_token: str = Field(min_length=30, max_length=64)


class RoomControl(BaseModel):
    action: str = Field(pattern="^(play|pause|seek)$")
    position: float | None = Field(default=None, ge=0, le=7200)


class RoomChat(BaseModel):
    body: str = Field(min_length=1, max_length=1000)


class RoomInfo(BaseModel):
    id: uuid.UUID
    title: str
    public_id: str
    is_open: bool
    member_count: int
    is_owner: bool
    position: float
    is_playing: bool
    updated_at: datetime
    sequence: int
    messages: list[dict[str, Any]]


def _member(session: Session, room_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    return session.scalar(
        select(WatchRoomMember.id).where(
            WatchRoomMember.room_id == room_id, WatchRoomMember.user_id == user_id
        )
    ) is not None


def _room_info(session: Session, room: WatchRoom, user_id: uuid.UUID) -> dict[str, Any]:
    video = session.get(Video, room.video_id)
    recent = session.execute(
        select(WatchRoomMessage, User.email)
        .join(User, User.id == WatchRoomMessage.user_id)
        .where(WatchRoomMessage.room_id == room.id)
        .order_by(WatchRoomMessage.created_at.desc())
        .limit(100)
    ).all()
    messages = [
        {"id": str(message.id), "email": email, "body": message.body,
         "created_at": message.created_at.isoformat()}
        for message, email in reversed(recent)
    ]
    return {
        "id": room.id,
        "title": video.title if video else "Video",
        "public_id": video.public_id if video else "",
        "is_open": room.is_open,
        "member_count": room.member_count,
        "is_owner": room.owner_id == user_id,
        "position": room.playback_position,
        "is_playing": room.is_playing,
        "updated_at": room.playback_updated_at,
        "sequence": room.sequence,
        "messages": messages,
    }


async def _broadcast(room_id: uuid.UUID, payload: dict[str, Any]) -> None:
    stale: list[WebSocket] = []
    for socket in tuple(connections.get(room_id, ())):
        try:
            await socket.send_json(payload)
        except Exception:
            stale.append(socket)
    for socket in stale:
        connections[room_id].discard(socket)


@router.post("", status_code=201)
def create_room(
    data: CreateRoom,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    video = session.scalar(
        select(Video).where(Video.id == data.video_id, Video.owner_id == user.id)
    )
    if video is None:
        raise HTTPException(status_code=404, detail="Video not found.")
    if video.status not in (VideoStatus.STREAMING.value, VideoStatus.READY.value):
        raise HTTPException(status_code=409, detail="The video must be streamable before creating a room.")
    room = WatchRoom(video_id=video.id, owner_id=user.id, invite_token=secrets.token_urlsafe(32))
    session.add(room)
    session.flush()
    session.add(WatchRoomMember(room_id=room.id, user_id=user.id))
    session.commit()
    return {
        "room_id": str(room.id),
        "invite_token": room.invite_token,
    }


@router.post("/join")
def join_room(
    data: JoinRoom,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> dict[str, str]:
    room = session.scalar(select(WatchRoom).where(WatchRoom.invite_token == data.invite_token))
    if room is None:
        raise HTTPException(status_code=404, detail="This room invitation is invalid.")
    room = session.scalar(
        select(WatchRoom).where(WatchRoom.id == room.id).with_for_update()
    )
    if room is None or not room.is_open:
        raise HTTPException(status_code=410, detail="This watch room is closed.")
    if not _member(session, room.id, user.id):
        if room.member_count >= 4:
            raise HTTPException(status_code=409, detail="This room already has four people.")
        session.add(WatchRoomMember(room_id=room.id, user_id=user.id))
        room.member_count += 1
        session.commit()
    return {"room_id": str(room.id)}


@router.get("/{room_id}", response_model=RoomInfo)
def read_room(
    room_id: uuid.UUID,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    room = session.get(WatchRoom, room_id)
    if room is None or not _member(session, room_id, user.id):
        raise HTTPException(status_code=404, detail="Room not found.")
    return _room_info(session, room, user.id)


@router.post("/{room_id}/control")
async def room_control(
    room_id: uuid.UUID,
    data: RoomControl,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    room = session.scalar(select(WatchRoom).where(WatchRoom.id == room_id).with_for_update())
    if room is None or not room.is_open or not _member(session, room_id, user.id):
        raise HTTPException(status_code=404, detail="Room not found or closed.")
    if data.action == "seek" and data.position is None:
        raise HTTPException(status_code=422, detail="A seek position is required.")
    if data.position is not None:
        room.playback_position = data.position
    if data.action in ("play", "pause"):
        room.is_playing = data.action == "play"
    room.playback_updated_at = datetime.now(timezone.utc)
    room.sequence += 1
    payload = {
        "type": "playback", "action": data.action,
        "position": room.playback_position, "is_playing": room.is_playing,
        "updated_at": room.playback_updated_at.isoformat(), "sequence": room.sequence,
        "user_id": str(user.id),
    }
    session.commit()
    await _broadcast(room_id, payload)
    return payload


@router.post("/{room_id}/messages", status_code=201)
async def post_room_message(
    room_id: uuid.UUID,
    data: RoomChat,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> dict[str, str]:
    room = session.get(WatchRoom, room_id)
    if room is None or not room.is_open or not _member(session, room_id, user.id):
        raise HTTPException(status_code=404, detail="Room not found or closed.")
    body = data.body.strip()
    if not body:
        raise HTTPException(status_code=422, detail="A message cannot be empty.")
    message = WatchRoomMessage(room_id=room_id, user_id=user.id, body=body)
    session.add(message)
    session.commit()
    session.refresh(message)
    payload = {
        "type": "chat", "id": str(message.id), "email": user.email,
        "body": message.body, "created_at": message.created_at.isoformat(),
    }
    await _broadcast(room_id, payload)
    return payload


@router.post("/{room_id}/leave", status_code=204)
def leave_room(
    room_id: uuid.UUID,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> None:
    room = session.scalar(select(WatchRoom).where(WatchRoom.id == room_id).with_for_update())
    member = session.scalar(
        select(WatchRoomMember).where(
            WatchRoomMember.room_id == room_id, WatchRoomMember.user_id == user.id
        )
    )
    if room is None or member is None or room.owner_id == user.id:
        raise HTTPException(status_code=404, detail="Room not found.")
    session.delete(member)
    room.member_count = max(1, room.member_count - 1)
    session.commit()


@router.post("/{room_id}/close", status_code=204)
async def close_room(
    room_id: uuid.UUID,
    user: User = Depends(current_user),
    session: Session = Depends(get_db),
) -> None:
    room = session.get(WatchRoom, room_id)
    if room is None or room.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Room not found.")
    room.is_open = False
    session.commit()
    await _broadcast(room_id, {"type": "closed"})


@router.websocket("/{room_id}/socket")
async def room_socket(websocket: WebSocket, room_id: uuid.UUID) -> None:
    user_id = _session_user_id(websocket.cookies.get(COOKIE_NAME))
    session = SessionLocal()
    try:
        room = session.get(WatchRoom, room_id)
        user = session.get(User, user_id) if user_id else None
        if room is None or user is None or not _member(session, room_id, user.id):
            await websocket.close(code=4403)
            return
        await websocket.accept()
        connections[room_id].add(websocket)
        await websocket.send_json({"type": "snapshot", "room": _room_info(session, room, user.id)})
        while True:
            data = await websocket.receive_json()
            if not isinstance(data, dict):
                continue
            session.expire_all()
            active_room = session.get(WatchRoom, room_id)
            if active_room is None or not active_room.is_open or not _member(session, room_id, user.id):
                await websocket.send_json({"type": "closed"})
                break
            kind = data.get("type")
            if kind == "control":
                room = session.scalar(select(WatchRoom).where(WatchRoom.id == room_id).with_for_update())
                if room is None or not room.is_open:
                    await websocket.send_json({"type": "error", "message": "This room is closed."})
                    continue
                action = data.get("action")
                if action == "seek":
                    try:
                        position = max(0.0, min(float(data.get("position", 0)), 7200.0))
                    except (TypeError, ValueError):
                        continue
                    room.playback_position = position
                elif action in ("back", "forward"):
                    room.playback_position = max(0.0, room.playback_position + (-5 if action == "back" else 5))
                elif action not in ("play", "pause"):
                    continue
                if action in ("play", "pause"):
                    if data.get("position") is not None:
                        try:
                            room.playback_position = max(0.0, min(float(data["position"]), 7200.0))
                        except (TypeError, ValueError):
                            continue
                    room.is_playing = action == "play"
                room.playback_updated_at = datetime.now(timezone.utc)
                room.sequence += 1
                payload = {
                    "type": "playback", "action": action,
                    "position": room.playback_position, "is_playing": room.is_playing,
                    "updated_at": room.playback_updated_at.isoformat(), "sequence": room.sequence,
                    "user_id": str(user.id),
                }
                session.commit()
                await _broadcast(room_id, payload)
            elif kind == "chat":
                body = str(data.get("body", "")).strip()
                if not body:
                    continue
                if len(body) > 1000:
                    body = body[:1000]
                message = WatchRoomMessage(room_id=room_id, user_id=user.id, body=body)
                session.add(message)
                session.commit()
                session.refresh(message)
                await _broadcast(room_id, {
                    "type": "chat", "id": str(message.id), "email": user.email,
                    "body": message.body, "created_at": message.created_at.isoformat(),
                })
    except WebSocketDisconnect:
        pass
    finally:
        connections[room_id].discard(websocket)
        session.close()
