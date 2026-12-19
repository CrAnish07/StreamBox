import os
import shutil
import time
import uuid
from pathlib import Path

from fastapi import UploadFile


class UploadTooLargeError(ValueError):
    pass


def resolve_storage_key(root: Path, storage_key: str) -> Path:
    resolved_root = root.resolve()
    path = (resolved_root / storage_key).resolve()
    if not path.is_relative_to(resolved_root):
        raise ValueError("Invalid storage key")
    return path


def new_staging_directory(root: Path, job_id: uuid.UUID) -> Path:
    return resolve_storage_key(root, f"staging/{job_id.hex}-{uuid.uuid4().hex}")


def publish_hls_directory(root: Path, staged_dir: Path, video_id: uuid.UUID) -> str:
    final_key = f"hls/{video_id.hex}"
    final_dir = resolve_storage_key(root, final_key)
    final_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(final_dir, ignore_errors=True)
    staged_dir.replace(final_dir)
    return final_key


def delete_storage_key(root: Path, storage_key: str | None) -> None:
    if not storage_key:
        return
    path = resolve_storage_key(root, storage_key)
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def delete_job_staging(root: Path, job_id: uuid.UUID) -> None:
    staging_root = resolve_storage_key(root, "staging")
    if not staging_root.is_dir():
        return
    for entry in staging_root.glob(f"{job_id.hex}-*"):
        if entry.is_symlink():
            entry.unlink(missing_ok=True)
        elif entry.is_dir():
            shutil.rmtree(entry)


def hls_root(root: Path) -> Path:
    return resolve_storage_key(root, "hls")


def cleanup_stale_staging(root: Path, lease_seconds: int) -> None:
    staging_root = resolve_storage_key(root, "staging")
    if not staging_root.is_dir():
        return
    cutoff = time.time() - lease_seconds
    for entry in staging_root.iterdir():
        try:
            if entry.is_symlink():
                entry.unlink(missing_ok=True)
            elif entry.is_dir() and entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry)
        except OSError:
            pass


async def store_upload(upload: UploadFile, root: Path, max_bytes: int) -> tuple[str, Path, int]:
    storage_key = f"originals/{uuid.uuid4().hex}"
    destination = root / storage_key
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".uploading")
    total = 0
    try:
        with temporary.open("xb") as output:
            while chunk := await upload.read(1024 * 1024):
                total += len(chunk)
                if total > max_bytes:
                    raise UploadTooLargeError
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
        if total == 0:
            raise ValueError("The uploaded file is empty.")
        temporary.replace(destination)
        return storage_key, destination, total
    except Exception:
        temporary.unlink(missing_ok=True)
        destination.unlink(missing_ok=True)
        raise
