import os
import uuid
from pathlib import Path

from fastapi import UploadFile


class UploadTooLargeError(ValueError):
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
