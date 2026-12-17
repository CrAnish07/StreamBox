import base64
import hashlib
import hmac
import secrets
import time
import uuid
from collections.abc import Generator

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from streambox.core.config import get_settings
from streambox.core.database import SessionLocal
from streambox.domain.models import User

router = APIRouter(prefix="/api/auth", tags=["auth"])
COOKIE_NAME = "streambox_session"


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=12, max_length=256)
    invite_code: str | None = None


class UserResponse(BaseModel):
    id: uuid.UUID
    email: str


def get_db() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _secret() -> bytes:
    secret = get_settings().session_secret_key
    if len(secret) < 32:
        raise HTTPException(status_code=503, detail="Authentication is not configured.")
    return secret.encode()


def _hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return base64.urlsafe_b64encode(salt + digest).decode()


def _password_matches(password: str, stored: str) -> bool:
    try:
        raw = base64.urlsafe_b64decode(stored.encode())
        salt, expected = raw[:16], raw[16:]
        actual = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def _make_session(user_id: uuid.UUID) -> str:
    expiry = int(time.time()) + get_settings().session_max_age_seconds
    payload = f"{user_id}.{expiry}"
    signature = hmac.new(_secret(), payload.encode(), hashlib.sha256).digest()
    encoded = base64.urlsafe_b64encode(signature).decode().rstrip("=")
    return f"{payload}.{encoded}"


def _session_user_id(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        user_text, expiry_text, signature = value.split(".", 2)
        user_id = uuid.UUID(user_text)
        expiry = int(expiry_text)
        payload = f"{user_id}.{expiry}"
        expected = base64.urlsafe_b64encode(
            hmac.new(_secret(), payload.encode(), hashlib.sha256).digest()
        ).decode().rstrip("=")
        if expiry < int(time.time()) or not hmac.compare_digest(signature, expected):
            return None
        return user_id
    except ValueError:
        return None


def current_user(request: Request, session: Session = Depends(get_db)) -> User:
    user_id = _session_user_id(request.cookies.get(COOKIE_NAME))
    user = session.get(User, user_id) if user_id else None
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sign in to continue.")
    return user


def _set_session(response: Response, user: User) -> None:
    settings = get_settings()
    response.set_cookie(
        COOKIE_NAME,
        _make_session(user.id),
        max_age=settings.session_max_age_seconds,
        httponly=True,
        secure=settings.app_env != "development",
        samesite="lax",
        path="/api",
    )


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def register(
    credentials: Credentials,
    response: Response,
    session: Session = Depends(get_db),
) -> UserResponse:
    settings = get_settings()
    if not settings.auth_invite_code or not credentials.invite_code or not hmac.compare_digest(
        credentials.invite_code, settings.auth_invite_code
    ):
        raise HTTPException(status_code=403, detail="A valid invite code is required.")
    email = credentials.email.strip().lower()
    if "@" not in email or email.startswith("@") or email.endswith("@"):
        raise HTTPException(status_code=422, detail="Enter a valid email address.")
    if session.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    user = User(email=email, password_hash=_hash_password(credentials.password))
    session.add(user)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=409, detail="An account with this email already exists.") from exc
    session.refresh(user)
    _set_session(response, user)
    return UserResponse(id=user.id, email=user.email)


@router.post("/login", response_model=UserResponse)
def login(credentials: Credentials, response: Response, session: Session = Depends(get_db)) -> UserResponse:
    email = credentials.email.strip().lower()
    user = session.scalar(select(User).where(User.email == email))
    if user is None or not _password_matches(credentials.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Email or password is incorrect.")
    _set_session(response, user)
    return UserResponse(id=user.id, email=user.email)


@router.get("/me", response_model=UserResponse)
def read_me(user: User = Depends(current_user)) -> UserResponse:
    return UserResponse(id=user.id, email=user.email)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response) -> Response:
    response.delete_cookie(
        COOKIE_NAME,
        path="/api",
        httponly=True,
        secure=get_settings().app_env != "development",
        samesite="lax",
    )
    return response
