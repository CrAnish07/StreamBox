import json
import subprocess
from dataclasses import dataclass
from pathlib import Path


class InvalidMediaError(ValueError):
    pass


@dataclass(frozen=True)
class MediaInfo:
    width: int
    height: int
    duration_seconds: float
    has_audio: bool


def probe_video(path: Path, timeout_seconds: int = 30) -> MediaInfo:
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "file,crypto,data",
                "-show_entries",
                "format=format_name,duration:stream=codec_type,width,height",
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
    streams = metadata.get("streams", [])
    video_stream = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
    if not format_names.intersection({"mov", "mp4", "m4a", "3gp", "3g2", "mj2"}) or video_stream is None:
        raise InvalidMediaError("Upload a valid MP4 or MOV video.")

    try:
        width = int(video_stream["width"])
        height = int(video_stream["height"])
        duration = float(metadata["format"]["duration"])
    except (KeyError, TypeError, ValueError) as exc:
        raise InvalidMediaError("The video is missing required media information.") from exc
    if width < 2 or height < 2 or duration <= 0:
        raise InvalidMediaError("The video is missing required media information.")
    return MediaInfo(
        width=width,
        height=height,
        duration_seconds=duration,
        has_audio=any(stream.get("codec_type") == "audio" for stream in streams),
    )


def validate_video(path: Path, timeout_seconds: int = 30) -> None:
    probe_video(path, timeout_seconds)
