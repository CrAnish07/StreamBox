import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from streambox.core.config import get_settings


class InvalidMediaError(ValueError):
    def __init__(self, message: str, reason: str = "invalid_media") -> None:
        super().__init__(message)
        self.reason = reason


class ProbeTimeoutError(TimeoutError):
    pass


@dataclass(frozen=True)
class MediaInfo:
    width: int
    height: int
    duration_seconds: float
    has_audio: bool


def probe_video(path: Path, timeout_seconds: int = 30) -> MediaInfo:
    settings = get_settings()
    try:
        result = subprocess.run(
            [
                settings.ffprobe_binary,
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
    except subprocess.TimeoutExpired as exc:
        raise ProbeTimeoutError("Media probing timed out.") from exc
    except FileNotFoundError as exc:
        raise InvalidMediaError("The upload is not a readable video file.", "ffprobe_unavailable") from exc
    except subprocess.CalledProcessError as exc:
        raise InvalidMediaError("The upload is not a readable video file.", "ffprobe_rejected") from exc
    except subprocess.SubprocessError as exc:
        raise InvalidMediaError("The upload is not a readable video file.", "ffprobe_failed") from exc
    except json.JSONDecodeError as exc:
        raise InvalidMediaError("The upload is not a readable video file.", "ffprobe_invalid_response") from exc

    format_names = set(metadata.get("format", {}).get("format_name", "").split(","))
    streams = metadata.get("streams", [])
    video_stream = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
    if not format_names.intersection({"mov", "mp4", "m4a", "3gp", "3g2", "mj2", "matroska", "mpegts"}):
        raise InvalidMediaError("Upload a supported MP4, MOV, MKV, or MPEG-TS video.", "unsupported_container")
    if video_stream is None:
        raise InvalidMediaError("Upload a supported video file with a video stream.", "video_stream_missing")

    try:
        width = int(video_stream["width"])
        height = int(video_stream["height"])
        duration = float(metadata["format"]["duration"])
    except (KeyError, TypeError, ValueError) as exc:
        raise InvalidMediaError("The video is missing required media information.", "metadata_missing") from exc
    if width < 2 or height < 2 or duration <= 0:
        raise InvalidMediaError("The video is missing required media information.", "metadata_invalid")
    return MediaInfo(
        width=width,
        height=height,
        duration_seconds=duration,
        has_audio=any(stream.get("codec_type") == "audio" for stream in streams),
    )


def validate_video(path: Path, timeout_seconds: int = 30) -> None:
    probe_video(path, timeout_seconds)
