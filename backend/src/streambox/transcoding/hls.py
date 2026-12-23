import shutil
import subprocess
import time
from pathlib import Path

from streambox.transcoding.probe import MediaInfo


class TranscodingError(RuntimeError):
    pass


SEGMENT_SECONDS = 5


def _renditions(info: MediaInfo) -> list[tuple[str, int, int, int]]:
    tiers = [(480, 800_000), (720, 2_500_000)]
    available = [tier for tier in tiers if tier[0] <= info.height]
    if not available:
        available = [(min(480, info.height), 600_000)]

    outputs = []
    for target_height, bitrate in available:
        height = min(info.height, target_height) // 2 * 2
        width = min(info.width, int(info.width * height / info.height)) // 2 * 2
        outputs.append((f"{target_height}p", max(width, 2), max(height, 2), bitrate))
    return outputs


def create_hls(
    source: Path,
    output_dir: Path,
    info: MediaInfo,
    *,
    timeout_seconds: int,
    max_duration_seconds: int,
    max_height: int,
) -> None:
    if info.duration_seconds > max_duration_seconds or info.height > max_height:
        raise TranscodingError("input_limits_exceeded")

    shutil.rmtree(output_dir, ignore_errors=True)
    output_dir.mkdir(parents=True)
    renditions = _renditions(info)
    deadline = time.monotonic() + timeout_seconds
    try:
        for name, _width, _height, _bitrate in renditions:
            variant_dir = output_dir / name
            variant_dir.mkdir()

        filter_parts = []
        if len(renditions) > 1:
            split_outputs = "".join(f"[v{index}]" for index in range(len(renditions)))
            filter_parts.append(f"[0:v:0]split={len(renditions)}{split_outputs}")
        for index, (_name, width, height, _bitrate) in enumerate(renditions):
            input_label = f"[v{index}]" if len(renditions) > 1 else "[0:v:0]"
            filter_parts.append(
                f"{input_label}scale={width}:{height}:flags=lanczos[vout{index}]"
            )

        command = [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-protocol_whitelist",
            "file,crypto,data",
            "-filter_complex_threads",
            "2",
            "-threads",
            "2",
            "-i",
            str(source),
            "-filter_complex",
            ";".join(filter_parts),
        ]
        for index, (name, _width, height, bitrate) in enumerate(renditions):
            command.extend(["-map", f"[vout{index}]"])
            if info.has_audio:
                command.extend(["-map", "0:a:0?"])
            command.extend(
                [
                    "-sn",
                    "-dn",
                    "-c:v",
                    "libx264",
                    "-profile:v",
                    "main",
                    "-level:v",
                    "3.1",
                    "-preset",
                    "veryfast",
                    "-threads",
                    "2",
                    "-pix_fmt",
                    "yuv420p",
                    "-fpsmax",
                    "30",
                    "-b:v",
                    str(bitrate),
                    "-maxrate",
                    str(int(bitrate * 1.1)),
                    "-bufsize",
                    str(bitrate * 2),
                ]
            )
            if info.has_audio:
                command.extend(["-c:a", "aac", "-b:a", "128k"])
            command.extend(
                [
                    "-force_key_frames",
                    f"expr:gte(t,n_forced*{SEGMENT_SECONDS})",
                    "-hls_time",
                    str(SEGMENT_SECONDS),
                    "-hls_playlist_type",
                    "vod",
                    "-hls_flags",
                    "independent_segments",
                    "-hls_segment_filename",
                    f"{name}/segment_%05d.ts",
                    "-f",
                    "hls",
                    f"{name}/index.m3u8",
                ]
            )

        remaining_seconds = deadline - time.monotonic()
        if remaining_seconds <= 0:
            raise TranscodingError("transcode_timeout")
        subprocess.run(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=remaining_seconds,
            cwd=output_dir,
        )

        _write_master_playlist(output_dir, renditions, info.has_audio)
        if not _has_complete_hls(output_dir, renditions):
            raise TranscodingError("hls_output_incomplete")
    except FileNotFoundError as exc:
        shutil.rmtree(output_dir, ignore_errors=True)
        raise TranscodingError("ffmpeg_unavailable") from exc
    except subprocess.TimeoutExpired as exc:
        shutil.rmtree(output_dir, ignore_errors=True)
        raise TranscodingError("transcode_timeout") from exc
    except subprocess.CalledProcessError as exc:
        shutil.rmtree(output_dir, ignore_errors=True)
        raise TranscodingError("transcode_failed") from exc
    except Exception:
        shutil.rmtree(output_dir, ignore_errors=True)
        raise


def _write_master_playlist(
    output_dir: Path, renditions: list[tuple[str, int, int, int]], has_audio: bool
) -> None:
    codecs = "avc1.4d401f,mp4a.40.2" if has_audio else "avc1.4d401f"
    lines = ["#EXTM3U", "#EXT-X-VERSION:3"]
    for name, width, height, bitrate in renditions:
        audio_bitrate = 128_000 if has_audio else 0
        bandwidth = int(bitrate * 1.1) + audio_bitrate
        lines.extend(
            [
                f"#EXT-X-STREAM-INF:BANDWIDTH={bandwidth},RESOLUTION={width}x{height},CODECS=\"{codecs}\"",
                f"{name}/index.m3u8",
            ]
        )
    (output_dir / "master.m3u8").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _has_complete_hls(
    output_dir: Path, renditions: list[tuple[str, int, int, int]]
) -> bool:
    master = output_dir / "master.m3u8"
    if not master.is_file():
        return False
    for name, _width, _height, _bitrate in renditions:
        variant_dir = output_dir / name
        playlist = variant_dir / "index.m3u8"
        if not playlist.is_file() or not list(variant_dir.glob("segment_*.ts")):
            return False
        if "#EXT-X-ENDLIST" not in playlist.read_text(encoding="utf-8"):
            return False
    return True
