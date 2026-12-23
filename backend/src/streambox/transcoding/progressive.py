import shutil
import subprocess
from pathlib import Path


RENDITIONS = (("480p", 480, 450_000), ("720p", 720, 1_200_000))
SEGMENT_SECONDS = 5
PLAYBACK_START_SEGMENTS = 2


def start_progressive_hls(
    output_dir: Path,
    *,
    max_pixels: int,
) -> subprocess.Popen[bytes]:
    shutil.rmtree(output_dir, ignore_errors=True)
    output_dir.mkdir(parents=True)
    for name, _height, _bitrate in RENDITIONS:
        (output_dir / name).mkdir()

    filters = (
        "[0:v:0]split=2[v480src][v720src];"
        "[v480src]scale=-2:min(480\\,ih)[v480];"
        "[v720src]scale=-2:min(720\\,ih)[v720]"
    )
    command = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-y",
        "-protocol_whitelist",
        "pipe,file,crypto,data",
        "-max_pixels",
        str(max_pixels),
        "-filter_complex_threads",
        "2",
        "-threads",
        "2",
        "-i",
        "pipe:0",
        "-filter_complex",
        filters,
    ]
    for index, (name, _height, bitrate) in enumerate(RENDITIONS):
        command.extend(
            [
                "-map",
                f"[v{_height}]",
                "-map",
                "0:a:0?",
                "-sn",
                "-dn",
                "-c:v",
                "libx264",
                "-profile:v",
                "main",
                "-preset",
                "veryfast",
                "-threads",
                "2",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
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
                "-force_key_frames",
                f"expr:gte(t,n_forced*{SEGMENT_SECONDS})",
                "-hls_time",
                str(SEGMENT_SECONDS),
                "-hls_playlist_type",
                "event",
                "-hls_flags",
                "independent_segments+temp_file",
                "-hls_segment_filename",
                f"{name}/segment_%05d.ts",
                "-f",
                "hls",
                f"{name}/index.m3u8",
            ]
        )

    master_lines = ["#EXTM3U", "#EXT-X-VERSION:3"]
    for name, _height, bitrate in RENDITIONS:
        master_lines.extend(
            [f"#EXT-X-STREAM-INF:BANDWIDTH={int(bitrate * 1.1) + 128_000}", f"{name}/index.m3u8"]
        )
    (output_dir / "master.m3u8").write_text("\n".join(master_lines) + "\n", encoding="utf-8")

    return subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=output_dir,
    )


def has_playable_hls(output_dir: Path) -> bool:
    if not (output_dir / "master.m3u8").is_file():
        return False
    for name, _height, _bitrate in RENDITIONS:
        playlist = output_dir / name / "index.m3u8"
        if not playlist.is_file():
            return False
        entries = _segment_entries(playlist)
        if len(entries) < PLAYBACK_START_SEGMENTS or not all(
            (playlist.parent / entry).is_file() for entry in entries
        ):
            return False
    return True


def has_complete_hls(output_dir: Path) -> bool:
    for name, _height, _bitrate in RENDITIONS:
        playlist = output_dir / name / "index.m3u8"
        if not playlist.is_file() or "#EXT-X-ENDLIST" not in playlist.read_text(encoding="utf-8"):
            return False
        entries = _segment_entries(playlist)
        if not entries or not all((playlist.parent / entry).is_file() for entry in entries):
            return False
    return (output_dir / "master.m3u8").is_file()


def playlist_duration_seconds(output_dir: Path) -> float:
    maximum = 0.0
    for name, _height, _bitrate in RENDITIONS:
        playlist = output_dir / name / "index.m3u8"
        if not playlist.is_file():
            continue
        duration = 0.0
        for line in playlist.read_text(encoding="utf-8").splitlines():
            if line.startswith("#EXTINF:"):
                try:
                    duration += float(line.removeprefix("#EXTINF:").split(",", 1)[0])
                except ValueError:
                    continue
        maximum = max(maximum, duration)
    return maximum


def _segment_entries(playlist: Path) -> list[str]:
    return [
        line.strip()
        for line in playlist.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
