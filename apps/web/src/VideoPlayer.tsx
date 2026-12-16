import Hls from "hls.js";
import { useEffect, useRef, useState } from "react";

type PlaybackInfo = { title: string; hls_url: string };

export default function VideoPlayer({ publicId }: { publicId: string }) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const [playback, setPlayback] = useState<PlaybackInfo | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let stopped = false;
    fetch(`/api/playback/${encodeURIComponent(publicId)}`)
      .then(async (response) => {
        if (!response.ok) throw new Error("This video is unavailable or still processing.");
        return (await response.json()) as PlaybackInfo;
      })
      .then((data) => {
        if (!stopped) setPlayback(data);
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
    const element = videoRef.current;
    if (!playback || !element) return;

    if (element.canPlayType("application/vnd.apple.mpegurl")) {
      element.src = playback.hls_url;
      return () => {
        element.removeAttribute("src");
        element.load();
      };
    }

    if (!Hls.isSupported()) {
      setError("This browser can't play HLS video.");
      return;
    }

    const player = new Hls();
    player.loadSource(playback.hls_url);
    player.attachMedia(element);
    player.on(Hls.Events.ERROR, (_event, data) => {
      if (data.fatal) setError("The video couldn't be played. Please try reloading the page.");
    });
    return () => player.destroy();
  }, [playback]);

  return (
    <div className="player-shell">
      {error ? (
        <p className="error-message" role="alert">{error}</p>
      ) : playback ? (
        <video ref={videoRef} controls playsInline preload="metadata" aria-label={playback.title} />
      ) : (
        <p className="muted-message">Loading video…</p>
      )}
    </div>
  );
}
