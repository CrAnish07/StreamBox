import hashlib
import os
import shutil
import uuid
from collections.abc import Iterable
from pathlib import Path

from streambox.storage.local import resolve_storage_key


def chunk_storage_key(upload_id: uuid.UUID, start_offset: int) -> str:
    return f"uploads/{upload_id.hex}/chunks/{start_offset:016x}"


def persist_chunk(root: Path, upload_id: uuid.UUID, start_offset: int, data: bytes) -> str:
    key = chunk_storage_key(upload_id, start_offset)
    destination = resolve_storage_key(root, key)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return key


def assemble_upload(root: Path, chunk_keys: Iterable[str], destination_key: str) -> Path:
    destination = resolve_storage_key(root, destination_key)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.uploading")
    try:
        with temporary.open("xb") as output:
            for key in chunk_keys:
                with resolve_storage_key(root, key).open("rb") as chunk:
                    shutil.copyfileobj(chunk, output, length=1024 * 1024)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


def remove_upload_chunks(root: Path, upload_id: uuid.UUID) -> None:
    upload_dir = resolve_storage_key(root, f"uploads/{upload_id.hex}")
    if upload_dir.is_dir() and not upload_dir.is_symlink():
        shutil.rmtree(upload_dir)
    elif upload_dir.exists() or upload_dir.is_symlink():
        upload_dir.unlink(missing_ok=True)


def hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_upload_prefix(
    root: Path,
    upload_id: uuid.UUID,
    chunk_offsets: Iterable[int],
    limit: int,
) -> bytes:
    prefix = bytearray()
    for offset in chunk_offsets:
        if len(prefix) >= limit:
            break
        path = resolve_storage_key(root, chunk_storage_key(upload_id, offset))
        with path.open("rb") as chunk:
            prefix.extend(chunk.read(limit - len(prefix)))
    return bytes(prefix)


def is_progressive_input_prefix(data: bytes) -> bool:
    """Recognize MPEG-TS and fragmented MP4 layouts that can be read forward-only."""
    packet_size = 188
    if len(data) >= packet_size * 3 and all(
        data[index] == 0x47 for index in range(0, packet_size * 3, packet_size)
    ):
        return True

    cursor = 0
    saw_ftyp = False
    saw_moov = False
    while cursor + 8 <= len(data):
        size = int.from_bytes(data[cursor : cursor + 4], "big")
        box_type = data[cursor + 4 : cursor + 8]
        header_size = 8
        if size == 1:
            if cursor + 16 > len(data):
                break
            size = int.from_bytes(data[cursor + 8 : cursor + 16], "big")
            header_size = 16
        elif size == 0:
            break
        if size < header_size:
            break
        if box_type == b"ftyp":
            saw_ftyp = True
        elif box_type == b"moov":
            saw_moov = True
        elif box_type == b"moof" and saw_ftyp and saw_moov:
            return True
        if size > len(data) - cursor:
            break
        cursor += size
    return False
