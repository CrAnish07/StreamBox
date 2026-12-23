import Hls from "hls.js";
import { useEffect, useRef, useState } from "react";

type PlaybackInfo = { title: string; hls_url: string; is_live: boolean };
export type RoomPlayback = { position: number; is_playing: boolean; sequence: number; updated_at: string };

function formatTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
  const wholeSeconds = Math.floor(seconds);
  const hours = Math.floor(wholeSeconds / 3600);
  const minutes = Math.floor((wholeSeconds % 3600) / 60);
  const remainder = wholeSeconds % 60;
  return hours > 0
    ? `${hours}:${String(minutes).padStart(2, "0")}:${String(remainder).padStart(2, "0")}`
    : `${minutes}:${String(remainder).padStart(2, "0")}`;
}

async function readPlaylistDuration(masterUrl: string): Promise<number> {
  const masterResponse = await fetch(masterUrl, { cache: "no-store" });
  if (!masterResponse.ok) return 0;
  const masterText = await masterResponse.text();
  const variantPath = masterText.split(/\r?\n/).find((line) => line.trim() && !line.startsWith("#"));
  if (!variantPath) return 0;

  const variantUrl = new URL(variantPath.trim(), masterUrl).toString();
  const playlistResponse = await fetch(variantUrl, { cache: "no-store" });
  if (!playlistResponse.ok) return 0;
  const playlist = await playlistResponse.text();
  return playlist.split(/\r?\n/).reduce((duration, line) => {
    if (!line.startsWith("#EXTINF:")) return duration;
    const segmentDuration = Number.parseFloat(line.slice("#EXTINF:".length).split(",", 1)[0]);
    return Number.isFinite(segmentDuration) ? duration + segmentDuration : duration;
  }, 0);
}

export default function VideoPlayer({
  publicId,
  roomPlayback,
  onRoomControl,
}: {
  publicId: string;
  roomPlayback?: RoomPlayback;
  onRoomControl?: (action: "play" | "pause" | "seek", position?: number) => void;
}) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const hlsRef = useRef<Hls | null>(null);
  const wasPlayingRef = useRef(false);
  const resumeAfterBufferRef = useRef(false);
  const applyingRemoteRef = useRef(false);
  const latestSequenceRef = useRef(0);
  const [playback, setPlayback] = useState<PlaybackInfo | null>(null);
  const [isLive, setIsLive] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [timeDisplay, setTimeDisplay] = useState("0:00 / 0:00");
  const [playhead, setPlayhead] = useState(0);
  const [timelineEnd, setTimelineEnd] = useState(0);

  useEffect(() => {
    let stopped = false;
    fetch(`/api/playback/${encodeURIComponent(publicId)}`)
      .then(async (response) => {
        if (!response.ok) throw new Error("This video is unavailable or still processing.");
        return (await response.json()) as PlaybackInfo;
      })
      .then((data) => {
        if (!stopped) {
          setPlayback(data);
          setIsLive(data.is_live);
        }
      })
      .catch((reason: unknown) => {
        if (!stopped) {
          setError(reason instanceof Error ? reason.message : "Couldn't load this video.");
        }
      });
    return () => {
      stopped = true;
    };
  }, [publicId]);

  useEffect(() => {
    if (!playback || !isLive) return;
    const updateDuration = () => {
      void readPlaylistDuration(playback.hls_url).then((duration) => {
        if (duration > 0) {
          setTimelineEnd(duration);
          const current = videoRef.current?.currentTime ?? 0;
          setTimeDisplay(`${formatTime(current)} / ${formatTime(duration)}`);
        }
      }).catch(() => undefined);
    };
    updateDuration();
    const timer = window.setInterval(() => {
      updateDuration();
      fetch(`/api/playback/${encodeURIComponent(publicId)}`)
        .then((response) => response.ok ? response.json() as Promise<PlaybackInfo> : null)
        .then((data) => {
          if (data) setIsLive(data.is_live);
        })
        .catch(() => undefined);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [isLive, playback, publicId]);

  useEffect(() => {
    const element = videoRef.current;
    if (!playback || !element) return;

    if (element.canPlayType("application/vnd.apple.mpegurl")) {
      element.src = playback.hls_url;
      const startFromBeginning = () => {
        element.currentTime = 0;
      };
      element.addEventListener("loadedmetadata", startFromBeginning, { once: true });
      return () => {
        element.removeEventListener("loadedmetadata", startFromBeginning);
        element.removeAttribute("src");
        element.load();
      };
    }

    if (!Hls.isSupported()) {
      setError("This browser can't play HLS video.");
      return;
    }

    const player = new Hls({
      startPosition: 0,
      liveDurationInfinity: false,
      liveSyncDurationCount: 3,
      liveMaxLatencyDurationCount: 10,
    });
    hlsRef.current = player;
    player.loadSource(playback.hls_url);
    player.attachMedia(element);
    player.on(Hls.Events.ERROR, (_event, data) => {
      if (data.fatal) setError("The video couldn't be played. Please try reloading the page.");
    });
    return () => {
      player.destroy();
      if (hlsRef.current === player) hlsRef.current = null;
    };
  }, [playback]);

  useEffect(() => {
    const element = videoRef.current;
    if (!element || !onRoomControl) return;
    const play = () => { if (!applyingRemoteRef.current) onRoomControl("play", element.currentTime); };
    const pause = () => { if (!applyingRemoteRef.current) onRoomControl("pause", element.currentTime); };
    const seek = () => { if (!applyingRemoteRef.current) onRoomControl("seek", element.currentTime); };
    element.addEventListener("play", play);
    element.addEventListener("pause", pause);
    element.addEventListener("seeked", seek);
    return () => {
      element.removeEventListener("play", play);
      element.removeEventListener("pause", pause);
      element.removeEventListener("seeked", seek);
    };
  }, [onRoomControl, playback]);

  useEffect(() => {
    const element = videoRef.current;
    if (!element || !roomPlayback || !playback) return;
    if (roomPlayback.sequence < latestSequenceRef.current) return;
    latestSequenceRef.current = roomPlayback.sequence;
    const elapsed = roomPlayback.is_playing
      ? Math.max(0, (Date.now() - Date.parse(roomPlayback.updated_at)) / 1000)
      : 0;
    const target = roomPlayback.position + elapsed;
    applyingRemoteRef.current = true;
    if (Math.abs(element.currentTime - target) > 1.2) element.currentTime = target;
    if (roomPlayback.is_playing) void element.play().catch(() => undefined);
    else element.pause();
    window.setTimeout(() => { applyingRemoteRef.current = false; }, 250);
  }, [playback, roomPlayback]);

  useEffect(() => {
    const element = videoRef.current;
    if (!playback || !element) return;

    const onPlaying = () => {
      wasPlayingRef.current = true;
      resumeAfterBufferRef.current = false;
    };
    const onPause = () => {
      if (!resumeAfterBufferRef.current) wasPlayingRef.current = false;
    };
    const onWaiting = () => {
      if (!wasPlayingRef.current) return;
      resumeAfterBufferRef.current = true;
      hlsRef.current?.startLoad(element.currentTime);
    };
    const onCanPlay = () => {
      if (!resumeAfterBufferRef.current) return;
      resumeAfterBufferRef.current = false;
      void element.play().catch(() => undefined);
    };

    element.addEventListener("playing", onPlaying);
    element.addEventListener("pause", onPause);
    element.addEventListener("waiting", onWaiting);
    element.addEventListener("canplay", onCanPlay);
    return () => {
      element.removeEventListener("playing", onPlaying);
      element.removeEventListener("pause", onPause);
      element.removeEventListener("waiting", onWaiting);
      element.removeEventListener("canplay", onCanPlay);
    };
  }, [playback]);

  useEffect(() => {
    const element = videoRef.current;
    if (!playback || !element) return;

    const updateTime = () => {
      let duration = element.duration;
      if ((!Number.isFinite(duration) || duration <= 0) && element.seekable.length > 0) {
        duration = element.seekable.end(element.seekable.length - 1);
      }
      const playlistDuration = hlsRef.current?.latestLevelDetails?.totalduration ?? 0;
      if ((!Number.isFinite(duration) || duration <= 0) && playlistDuration > 0) {
        duration = playlistDuration;
      }
      setPlayhead(element.currentTime);
      setTimelineEnd(Number.isFinite(duration) ? Math.max(0, duration) : 0);
      setTimeDisplay(`${formatTime(element.currentTime)} / ${formatTime(duration)}`);
    };
    const hls = hlsRef.current;

    element.addEventListener("timeupdate", updateTime);
    element.addEventListener("durationchange", updateTime);
    element.addEventListener("progress", updateTime);
    element.addEventListener("loadedmetadata", updateTime);
    hls?.on(Hls.Events.LEVEL_LOADED, updateTime);
    updateTime();
    return () => {
      hls?.off(Hls.Events.LEVEL_LOADED, updateTime);
      element.removeEventListener("timeupdate", updateTime);
      element.removeEventListener("durationchange", updateTime);
      element.removeEventListener("progress", updateTime);
      element.removeEventListener("loadedmetadata", updateTime);
    };
  }, [playback]);

  function goLive() {
    const element = videoRef.current;
    if (!element) return;
    const hlsPosition = hlsRef.current?.liveSyncPosition;
    const lastSeekable = element.seekable.length - 1;
    const seekableEnd = lastSeekable >= 0 ? element.seekable.end(lastSeekable) : 0;
    const target = hlsPosition !== undefined && hlsPosition !== null && Number.isFinite(hlsPosition)
      ? hlsPosition
      : Math.max(0, (timelineEnd || seekableEnd) - 5);
    resumeAfterBufferRef.current = false;
    wasPlayingRef.current = true;
    element.currentTime = target;
    hlsRef.current?.startLoad(target);
    void element.play().catch(() => undefined);
  }

  function seekTo(value: string) {
    const element = videoRef.current;
    const target = Number(value);
    if (element && Number.isFinite(target)) element.currentTime = target;
  }

  return (
    <div className="player-shell">
      {error ? (
        <p className="error-message" role="alert">{error}</p>
      ) : playback ? (
        <>
          <video ref={videoRef} controls playsInline preload="metadata" aria-label={playback.title} />
          <div className="player-timeline">
            {onRoomControl && (
              <div className="room-skip-controls">
                <button type="button" onClick={() => onRoomControl("seek", Math.max(0, playhead - 5))}>−5 sec</button>
                <button type="button" onClick={() => onRoomControl("seek", Math.min(timelineEnd || playhead + 5, playhead + 5))}>+5 sec</button>
              </div>
            )}
            <label className="timeline-control">
              <span className="player-time" aria-live="off">{timeDisplay}</span>
              <input
                type="range"
                min="0"
                max={Math.max(timelineEnd, 0.1)}
                step="0.1"
                value={Math.min(playhead, timelineEnd)}
                onChange={(event) => seekTo(event.currentTarget.value)}
                aria-label="Seek through available video"
              />
            </label>
            {isLive && <button type="button" className="go-live" onClick={goLive}>Go live</button>}
          </div>
        </>
      ) : (
        <p className="muted-message" role="status">Loading video…</p>
      )}
    </div>
  );
}
