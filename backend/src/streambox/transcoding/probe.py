import json
import subprocess
from pathlib import Path


class InvalidMediaError(ValueError):
    pass


def validate_video(path: Path, timeout_seconds: int = 30) -> None:
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=format_name:stream=codec_type",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            check=True,
            timeout=timeout_seconds,
            text=True,
        )
        metadata = json.loads(result.stdout)
    except (FileNotFoundError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        raise InvalidMediaError("The upload is not a readable video file.") from exc

    format_names = set(metadata.get("format", {}).get("format_name", "").split(","))
    has_video = any(stream.get("codec_type") == "video" for stream in metadata.get("streams", []))
    if not format_names.intersection({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}) or not has_video:
        raise InvalidMediaError("Upload a valid MP4 or MOV video.")
