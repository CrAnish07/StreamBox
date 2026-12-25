import concurrent.futures
import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from streambox.transcoding.hls import (
    SEGMENT_SECONDS,
    TranscodingError,
    _renditions,
    _write_master_playlist,
)
from streambox.transcoding.probe import MediaInfo


@dataclass(frozen=True)
class EncodedRange:
    index: int
    start: float
    duration: float
    variants: dict[str, list[tuple[float, Path]]]


CACHE_FORMAT_VERSION = 1
ENCODER_PROFILE_VERSION = 1


def create_ranged_hls(
    source: Path,
    output_dir: Path,
    info: MediaInfo,
    *,
    timeout_seconds: int,
    max_duration_seconds: int,
    max_height: int,
    probe_timeout_seconds: int,
    range_seconds: int,
    worker_count: int,
    staging_root: Path,
    cache_root: Path,
    cache_namespace: str,
    source_identity: str,
    cache_enabled: bool = True,
    on_progress: Callable[[float], None] | None = None,
) -> None:
    if info.duration_seconds > max_duration_seconds or info.height > max_height:
        raise TranscodingError("input_limits_exceeded")
    if range_seconds < SEGMENT_SECONDS or worker_count < 1:
        raise ValueError("Range duration and worker count must be positive and valid")

    shutil.rmtree(output_dir, ignore_errors=True)
    output_dir.mkdir(parents=True)
    renditions = _renditions(info)
    for name, _width, _height, _bitrate in renditions:
        (output_dir / name).mkdir()
    _write_master_playlist(output_dir, renditions, info.has_audio)

    deadline = time.monotonic() + timeout_seconds
    work_dir = Path(tempfile.mkdtemp(prefix="hls-ranges-", dir=staging_root))
    try:
        ranges = _keyframe_aligned_ranges(
            source,
            info.duration_seconds,
            range_seconds,
            probe_timeout_seconds,
        )
        if not ranges:
            raise TranscodingError("keyframe_scan_failed")

        completed: dict[int, EncodedRange] = {}
        next_to_publish = 0
        segment_number = {name: 0 for name, _width, _height, _bitrate in renditions}
        playlist_entries: dict[str, list[tuple[float, str, bool]]] = {
            name: [] for name, _width, _height, _bitrate in renditions
        }
        available_duration = 0.0
        callback_sent = False
        stop_workers = threading.Event()
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=min(worker_count, len(ranges)),
            thread_name_prefix="ffmpeg-range",
        ) as executor:
            futures = {
                executor.submit(
                    _encode_range,
                    source,
                    work_dir,
                    index,
                    start,
                    end,
                    renditions,
                    info.has_audio,
                    deadline,
                    stop_workers,
                    cache_root,
                    cache_namespace,
                    source_identity,
                    cache_enabled,
                ): index
                for index, (start, end) in enumerate(ranges)
            }
            try:
                for future in concurrent.futures.as_completed(futures):
                    encoded = future.result()
                    completed[encoded.index] = encoded
                    while next_to_publish in completed:
                        ready = completed.pop(next_to_publish)
                        for name, segments in ready.variants.items():
                            variant_dir = output_dir / name
                            for segment_index, (duration, segment_path) in enumerate(segments):
                                target_name = f"segment_{segment_number[name]:05d}.ts"
                                _link_or_copy(segment_path, variant_dir / target_name)
                                playlist_entries[name].append(
                                    (
                                        duration,
                                        target_name,
                                        next_to_publish > 0 and segment_index == 0,
                                    )
                                )
                                segment_number[name] += 1
                        available_duration += ready.duration
                        _write_event_playlists(output_dir, playlist_entries, ended=False)
                        if (
                            on_progress is not None
                            and not callback_sent
                            and available_duration >= SEGMENT_SECONDS * 2
                        ):
                            on_progress(available_duration)
                            callback_sent = True
                        next_to_publish += 1
            except Exception:
                stop_workers.set()
                for future in futures:
                    future.cancel()
                raise

        _write_event_playlists(output_dir, playlist_entries, ended=True)
        if not all(segment_number.values()):
            raise TranscodingError("hls_output_incomplete")
    except FileNotFoundError as exc:
        raise TranscodingError("ffmpeg_unavailable") from exc
    except subprocess.TimeoutExpired as exc:
        raise TranscodingError("transcode_timeout") from exc
    except subprocess.CalledProcessError as exc:
        raise TranscodingError("transcode_failed") from exc
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _keyframe_aligned_ranges(
    source: Path, duration: float, range_seconds: int, timeout_seconds: int
) -> list[tuple[float, float]]:
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-skip_frame",
                "nokey",
                "-show_entries",
                "frame=best_effort_timestamp_time",
                "-of",
                "csv=p=0",
                str(source),
            ],
            capture_output=True,
            check=True,
            timeout=timeout_seconds,
            text=True,
        )
    except FileNotFoundError as exc:
        raise TranscodingError("ffprobe_unavailable") from exc
    except subprocess.TimeoutExpired as exc:
        raise TranscodingError("probe_timeout") from exc
    except subprocess.CalledProcessError as exc:
        raise TranscodingError("keyframe_scan_failed") from exc

    keyframes = sorted(
        {
            timestamp
            for line in result.stdout.splitlines()
            if _valid_timestamp(line.strip())
            for timestamp in [float(line.strip())]
            if 0 <= timestamp < duration
        }
    )
    if not keyframes:
        return []
    boundaries = [0.0]
    target = float(min(range_seconds, SEGMENT_SECONDS * 2))
    while target < duration:
        boundary = next((point for point in keyframes if point >= target), None)
        if boundary is None:
            break
        if boundary - boundaries[-1] < SEGMENT_SECONDS:
            target = boundary + range_seconds
            continue
        boundaries.append(boundary)
        target = boundary + range_seconds
    boundaries.append(duration)
    return [
        (start, end)
        for start, end in zip(boundaries, boundaries[1:])
        if end - start >= 0.5
    ]


def _valid_timestamp(value: str) -> bool:
    try:
        return math.isfinite(float(value))
    except ValueError:
        return False


def _encode_range(
    source: Path,
    work_dir: Path,
    index: int,
    start: float,
    end: float,
    renditions: list[tuple[str, int, int, int]],
    has_audio: bool,
    deadline: float,
    stop_workers: threading.Event,
    cache_root: Path,
    cache_namespace: str,
    source_identity: str,
    cache_enabled: bool,
) -> EncodedRange:
    cache_key = _range_cache_key(
        source,
        source_identity,
        start,
        end,
        renditions,
        has_audio,
    )
    cache_dir = cache_root / cache_namespace / cache_key
    if cache_enabled:
        cached = _load_cached_range(cache_dir, index, start, end, renditions)
        if cached is not None:
            return cached

    range_dir = work_dir / f"range_{index:05d}"
    range_dir.mkdir()
    for name, _width, _height, _bitrate in renditions:
        (range_dir / name).mkdir()

    filter_parts = []
    if len(renditions) > 1:
        outputs = "".join(f"[v{index}]" for index in range(len(renditions)))
        filter_parts.append(f"[0:v:0]split={len(renditions)}{outputs}")
    for rendition_index, (_name, width, height, _bitrate) in enumerate(renditions):
        input_label = f"[v{rendition_index}]" if len(renditions) > 1 else "[0:v:0]"
        filter_parts.append(
            f"{input_label}scale={width}:{height}:flags=lanczos[vout{rendition_index}]"
        )

    command = [
        "ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y",
        "-protocol_whitelist", "file,crypto,data",
        "-ss", f"{start:.6f}", "-i", str(source), "-t", f"{end - start:.6f}",
        "-filter_complex_threads", "1", "-threads", "1",
        "-filter_complex", ";".join(filter_parts),
    ]
    for rendition_index, (name, _width, height, bitrate) in enumerate(renditions):
        command.extend(["-map", f"[vout{rendition_index}]"])
        if has_audio:
            command.extend(["-map", "0:a:0?"])
        command.extend([
            "-sn", "-dn", "-c:v", "libx264", "-profile:v", "main", "-level:v", "3.1",
            "-preset", "veryfast", "-threads", "1", "-pix_fmt", "yuv420p", "-fpsmax", "30",
            "-b:v", str(bitrate), "-maxrate", str(int(bitrate * 1.1)), "-bufsize", str(bitrate * 2),
            "-force_key_frames", f"expr:gte(t,n_forced*{SEGMENT_SECONDS})",
            "-hls_time", str(SEGMENT_SECONDS), "-hls_playlist_type", "vod",
            "-hls_flags", "independent_segments+temp_file",
            "-hls_segment_filename", f"{name}/segment_%05d.ts", "-f", "hls", f"{name}/index.m3u8",
        ])

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TranscodingError("transcode_timeout")
    process = subprocess.Popen(
        command,
        cwd=range_dir,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    while True:
        if stop_workers.is_set():
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            raise TranscodingError("range_processing_stopped")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            raise TranscodingError("transcode_timeout")
        try:
            return_code = process.wait(timeout=min(0.25, remaining))
            break
        except subprocess.TimeoutExpired:
            continue
    if return_code != 0:
        raise subprocess.CalledProcessError(return_code, command)
    variants: dict[str, list[tuple[float, Path]]] = {}
    for name, _width, _height, _bitrate in renditions:
        playlist = range_dir / name / "index.m3u8"
        segments: list[tuple[float, Path]] = []
        current_duration: float | None = None
        for line in playlist.read_text(encoding="utf-8").splitlines():
            if line.startswith("#EXTINF:"):
                current_duration = float(line[8:].split(",", 1)[0])
            elif line and not line.startswith("#") and current_duration is not None:
                segment = (playlist.parent / line).resolve()
                if not segment.is_file():
                    raise TranscodingError("hls_output_incomplete")
                segments.append((current_duration, segment))
                current_duration = None
        if not segments:
            raise TranscodingError("hls_output_incomplete")
        variants[name] = segments
    encoded = EncodedRange(index, start, end - start, variants)
    if cache_enabled:
        cached = _store_cached_range(cache_dir, encoded)
        if cached is not None:
            return cached
    return encoded


def _range_cache_key(
    source: Path,
    source_identity: str,
    start: float,
    end: float,
    renditions: list[tuple[str, int, int, int]],
    has_audio: bool,
) -> str:
    source_stat = source.stat()
    profile = {
        "encoding_profile_version": ENCODER_PROFILE_VERSION,
        "source_identity": source_identity,
        "source_size": source_stat.st_size,
        "source_mtime_ns": source_stat.st_mtime_ns,
        "range_start": round(start, 6),
        "range_end": round(end, 6),
        "renditions": renditions,
        "has_audio": has_audio,
        "segment_seconds": SEGMENT_SECONDS,
        "video_codec": "libx264-main-veryfast-yuv420p-fps30",
        "scale_filter": "lanczos",
        "audio_codec": "aac-128k" if has_audio else None,
    }
    serialized = json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(serialized).hexdigest()


def _link_or_copy(source: Path, destination: Path) -> None:
    try:
        os.link(source, destination)
    except OSError:
        shutil.copyfile(source, destination)


def _load_cached_range(
    cache_dir: Path,
    index: int,
    start: float,
    end: float,
    renditions: list[tuple[str, int, int, int]],
) -> EncodedRange | None:
    metadata_path = cache_dir / "complete.json"
    try:
        if cache_dir.is_symlink() or metadata_path.is_symlink():
            return None
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if not isinstance(metadata, dict) or not isinstance(metadata.get("variants"), dict):
            return None
        if (
            metadata.get("version") != CACHE_FORMAT_VERSION
            or abs(float(metadata["start"]) - start) > 0.000001
            or abs(float(metadata["duration"]) - (end - start)) > 0.000001
        ):
            return None
        variants: dict[str, list[tuple[float, Path]]] = {}
        expected_names = {name for name, _width, _height, _bitrate in renditions}
        if set(metadata["variants"]) != expected_names:
            return None
        for name, rows in metadata["variants"].items():
            variant_dir = cache_dir / name
            if variant_dir.is_symlink() or not variant_dir.is_dir():
                return None
            segments: list[tuple[float, Path]] = []
            for row in rows:
                if not isinstance(row, dict):
                    return None
                filename = row["file"]
                if Path(filename).name != filename or not filename.endswith(".ts"):
                    return None
                segment = variant_dir / filename
                if segment.is_symlink() or not segment.is_file() or segment.stat().st_size == 0:
                    return None
                duration = float(row["duration"])
                if not math.isfinite(duration) or duration <= 0:
                    return None
                segments.append((duration, segment))
            if not segments:
                return None
            variants[name] = segments
        now = time.time()
        os.utime(cache_dir, (now, now))
        os.utime(cache_dir.parent, (now, now))
        return EncodedRange(index, start, end - start, variants)
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


def _store_cached_range(cache_dir: Path, encoded: EncodedRange) -> EncodedRange | None:
    namespace = cache_dir.parent
    namespace.mkdir(parents=True, exist_ok=True)
    temporary = Path(
        tempfile.mkdtemp(
            prefix=f".{cache_dir.name}.{uuid.uuid4().hex}.",
            suffix=".tmp",
            dir=namespace,
        )
    )
    try:
        metadata: dict[str, object] = {
            "version": CACHE_FORMAT_VERSION,
            "start": encoded.start,
            "duration": encoded.duration,
            "variants": {},
        }
        variants: dict[str, list[dict[str, object]]] = {}
        for name, segments in encoded.variants.items():
            variant_dir = temporary / name
            variant_dir.mkdir()
            rows = []
            for segment_index, (duration, source) in enumerate(segments):
                filename = f"segment_{segment_index:05d}.ts"
                shutil.copyfile(source, variant_dir / filename)
                rows.append({"duration": duration, "file": filename})
            variants[name] = rows
        metadata["variants"] = variants
        (temporary / "complete.json").write_text(
            json.dumps(metadata, separators=(",", ":")),
            encoding="utf-8",
        )
        try:
            temporary.rename(cache_dir)
        except OSError:
            # Another attempt may have published the same deterministic range.
            if not cache_dir.is_dir():
                return None
        now = time.time()
        os.utime(cache_dir, (now, now))
        os.utime(namespace, (now, now))
        return _load_cached_range(
            cache_dir,
            encoded.index,
            encoded.start,
            encoded.start + encoded.duration,
            [(name, 0, 0, 0) for name in encoded.variants],
        )
    except OSError:
        return None
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


def cleanup_rendition_cache(cache_root: Path, ttl_seconds: int) -> None:
    if ttl_seconds <= 0 or not cache_root.is_dir():
        return
    cutoff = time.time() - ttl_seconds
    for namespace in cache_root.iterdir():
        if namespace.is_symlink() or not namespace.is_dir():
            continue
        try:
            if namespace.stat().st_mtime < cutoff:
                shutil.rmtree(namespace)
        except OSError:
            continue


def _write_event_playlists(
    output_dir: Path,
    entries: dict[str, list[tuple[float, str, bool]]],
    *,
    ended: bool,
) -> None:
    for name, segments in entries.items():
        longest_segment = max(
            (duration for duration, _file, _disc in segments), default=1
        )
        target_duration = max(1, math.ceil(longest_segment))
        lines = [
            "#EXTM3U",
            "#EXT-X-VERSION:3",
            "#EXT-X-INDEPENDENT-SEGMENTS",
            f"#EXT-X-TARGETDURATION:{target_duration}",
            "#EXT-X-MEDIA-SEQUENCE:0",
            "#EXT-X-PLAYLIST-TYPE:EVENT",
        ]
        for duration, filename, discontinuity in segments:
            if discontinuity:
                lines.append("#EXT-X-DISCONTINUITY")
            lines.extend([f"#EXTINF:{duration:.6f},", filename])
        if ended:
            lines.append("#EXT-X-ENDLIST")
        playlist = output_dir / name / "index.m3u8"
        temporary = playlist.with_suffix(".m3u8.tmp")
        temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
        temporary.replace(playlist)
