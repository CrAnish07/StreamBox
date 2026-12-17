import { useEffect, useRef, useState, type FormEvent } from "react";
import VideoPlayer from "./VideoPlayer";

type VideoStatus = "uploading" | "queued" | "processing" | "ready" | "failed";

type VideoInfo = {
  id: string;
  title: string;
  status: VideoStatus;
  public_id: string | null;
  watch_url: string | null;
  error_message: string | null;
};

function WatchPage({ publicId }: { publicId: string }) {
  return (
    <main className="shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="StreamBox home">
          <span className="brand-mark" aria-hidden="true">S</span>
          <span>StreamBox</span>
        </a>
        <span className="status">Shared video</span>
      </header>
      <section className="watch-content">
        <p className="eyebrow">STREAMBOX VIDEO</p>
        <h1 className="watch-heading">Watch video</h1>
        <VideoPlayer publicId={publicId} />
      </section>
    </main>
  );
}

function errorFromResponse(responseText: string): string {
  try {
    const payload = JSON.parse(responseText) as { detail?: string };
    return payload.detail ?? "The upload could not be completed.";
  } catch {
    return "The upload could not be completed.";
  }
}

export default function App() {
  const watchMatch = window.location.pathname.match(/^\/watch\/([^/]+)\/?$/);
  return watchMatch ? <WatchPage publicId={decodeURIComponent(watchMatch[1])} /> : <AccountGate />;
}

type UserInfo = { id: string; email: string };

function AccountGate() {
  const [user, setUser] = useState<UserInfo | null>(null);
  const [checking, setChecking] = useState(true);
  useEffect(() => {
    fetch("/api/auth/me")
      .then(async (response) => {
        if (response.ok) setUser((await response.json()) as UserInfo);
        setChecking(false);
      })
      .catch(() => setChecking(false));
  }, []);
  if (checking) {
    return <main className="shell"><p className="muted-message">Checking your session…</p></main>;
  }
  return user ? (
    <UploadPage user={user} onLogout={() => setUser(null)} />
  ) : (
    <AuthPage onAuthenticated={setUser} />
  );
}

function AuthPage({ onAuthenticated }: { onAuthenticated: (user: UserInfo) => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [invite, setInvite] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const response = await fetch(`/api/auth/${mode}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password, ...(mode === "register" ? { invite_code: invite } : {}) }),
      });
      if (!response.ok) throw new Error(errorFromResponse(await response.text()));
      onAuthenticated((await response.json()) as UserInfo);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Couldn't sign in.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="shell auth-shell">
      <header className="topbar">
        <a className="brand" href="/">
          <span className="brand-mark">S</span>
          <span>StreamBox</span>
        </a>
        <span className="status">Private library</span>
      </header>
      <div className="auth-content">
        <section className="intro">
          <p className="eyebrow">STREAMBOX ACCOUNT</p>
          <h1>{mode === "login" ? "Sign in to your library." : "Create your account."}</h1>
          <p className="lede">
            Your uploads and processing status are visible only to your account. Watch links remain shareable.
          </p>
        </section>
        <form className="upload-card auth-card" onSubmit={(event) => void submit(event)}>
          <label className="field-label" htmlFor="account-email">Email</label>
          <input
            id="account-email"
            className="title-input"
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
          <label className="field-label" htmlFor="account-password">Password</label>
          <input
            id="account-password"
            className="title-input"
            type="password"
            autoComplete={mode === "login" ? "current-password" : "new-password"}
            minLength={12}
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          {mode === "register" && (
            <>
              <label className="field-label" htmlFor="account-invite">Invite code</label>
              <input
                id="account-invite"
                className="title-input"
                required
                value={invite}
                onChange={(event) => setInvite(event.target.value)}
              />
            </>
          )}
          {error && <p className="error-message" role="alert">{error}</p>}
          <button type="submit" disabled={busy}>
            {busy ? "Please wait…" : mode === "login" ? "Sign in" : "Create account"}
          </button>
          <button
            type="button"
            className="secondary-button"
            onClick={() => {
              setError(null);
              setMode(mode === "login" ? "register" : "login");
            }}
          >
            {mode === "login" ? "Have an invite? Create an account" : "Back to sign in"}
          </button>
        </form>
      </div>
    </main>
  );
}

function UploadPage({ user, onLogout }: { user: UserInfo; onLogout: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState(0);
  const [video, setVideo] = useState<VideoInfo | null>(null);
  const [videoId, setVideoId] = useState<string | null>(null);
  const [library, setLibrary] = useState<VideoInfo[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const requestRef = useRef<XMLHttpRequest | null>(null);

  useEffect(() => {
    let stopped = false;
    const refreshLibrary = async () => {
      const response = await fetch("/api/videos");
      if (response.ok && !stopped) setLibrary((await response.json()) as VideoInfo[]);
    };
    void refreshLibrary();
    const timer = window.setInterval(() => void refreshLibrary(), 5000);
    return () => { stopped = true; window.clearInterval(timer); };
  }, []);

  useEffect(() => {
    if (!videoId || video?.status === "ready" || video?.status === "failed") return;
    let stopped = false;

    const refresh = async () => {
      try {
        const response = await fetch(`/api/videos/${videoId}`);
        if (!response.ok) throw new Error("Couldn't check processing status. Retrying…");
        const latest = (await response.json()) as VideoInfo;
        if (!stopped) {
          setVideo(latest);
          setLibrary((items) => [latest, ...items.filter((item) => item.id !== latest.id)]);
          setPollError(null);
        }
      } catch {
        if (!stopped) setPollError("Couldn't check processing status. Retrying…");
      }
    };

    void refresh();
    const timer = window.setInterval(() => void refresh(), 2000);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [videoId, video?.status]);

  function uploadVideo() {
    if (!file || uploading) return;
    setError(null);
    setVideo(null);
    setVideoId(null);
    setProgress(0);
    setUploading(true);

    const body = new FormData();
    body.append("file", file);
    if (title.trim()) body.append("title", title.trim());

    const request = new XMLHttpRequest();
    requestRef.current = request;
    request.open("POST", "/api/videos");
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) setProgress(Math.round((event.loaded / event.total) * 100));
    };
    request.onerror = () => {
      setError("The server couldn't be reached. Check that the API is running and try again.");
      setUploading(false);
    };
    request.onload = () => {
      setUploading(false);
      if (request.status !== 202) {
        setError(errorFromResponse(request.responseText));
        return;
      }
      try {
        const result = JSON.parse(request.responseText) as { id: string; status: VideoStatus };
        setVideoId(result.id);
        setVideo({
          id: result.id,
          title: title.trim() || file.name.replace(/\.[^.]+$/, ""),
          status: result.status,
          public_id: null,
          watch_url: null,
          error_message: null,
        });
      } catch {
        setError("The server returned an unexpected response. Refresh and check your video status.");
      }
    };
    request.send(body);
  }

  function resetUpload() {
    requestRef.current?.abort();
    requestRef.current = null;
    setVideoId(null);
    setVideo(null);
    setFile(null);
    setTitle("");
    setError(null);
    setCopied(false);
    setProgress(0);
    setUploading(false);
  }

  async function copyShareLink(watchUrl: string) {
    setError(null);
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(watchUrl);
      } else if (!copyWithLegacyClipboard(watchUrl)) {
        throw new Error("Clipboard access is unavailable");
      }
      setCopied(true);
    } catch {
      if (copyWithLegacyClipboard(watchUrl)) {
        setCopied(true);
        return;
      }
      setError("Couldn't copy the link. Open the watch page and copy its address, or use HTTPS for clipboard access.");
    }
  }

  function copyWithLegacyClipboard(value: string): boolean {
    const input = document.createElement("textarea");
    input.value = value;
    input.setAttribute("readonly", "");
    input.style.position = "fixed";
    input.style.opacity = "0";
    input.style.pointerEvents = "none";
    document.body.appendChild(input);
    input.select();
    input.setSelectionRange(0, input.value.length);
    let copied = false;
    try {
      copied = document.execCommand("copy");
    } finally {
      document.body.removeChild(input);
    }
    return copied;
  }

  const statusText: Record<VideoStatus, string> = {
    uploading: "Uploading video…",
    queued: "Waiting for processing",
    processing: "Preparing your video for streaming…",
    ready: "Video processing complete",
    failed: "Processing failed",
  };

  return (
    <main className="shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="StreamBox home">
          <span className="brand-mark" aria-hidden="true">S</span>
          <span>StreamBox</span>
        </a>
        <span className="status">
          {user.email}
          <button
            className="text-button"
            type="button"
            onClick={() => {
              void fetch("/api/auth/logout", { method: "POST" }).finally(onLogout);
            }}
          >
            Sign out
          </button>
        </span>
      </header>

      <section className="intro">
        <p className="eyebrow">UPLOAD · PROCESS · SHARE</p>
        <h1>Your videos, ready to stream.</h1>
        <p className="lede">
          Upload an MP4 or MOV video and StreamBox will prepare it for adaptive streaming.
        </p>
      </section>

      <section className="upload-card" aria-labelledby="upload-heading">
        {!videoId && !uploading && (
          <>
            <div className="upload-icon" aria-hidden="true">↑</div>
            <h2 id="upload-heading">Upload a video</h2>
            <p>MP4 or MOV, up to 2 GiB. Videos are processed locally by this MVP.</p>
            <label className="field-label" htmlFor="video-title">Title <span>(optional)</span></label>
            <input
              id="video-title"
              className="title-input"
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              maxLength={255}
              placeholder="Give your video a title"
            />
            <label className="file-picker">
              <span>{file ? file.name : "Choose a video"}</span>
              <input
                type="file"
                accept=".mp4,.mov,video/mp4,video/quicktime"
                onChange={(event) => setFile(event.target.files?.[0] ?? null)}
              />
            </label>
            <button type="button" disabled={!file} onClick={uploadVideo}>Upload video</button>
          </>
        )}

        {uploading && (
          <div className="progress-panel" aria-live="polite">
            <div className="upload-icon" aria-hidden="true">↑</div>
            <h2 id="upload-heading">Uploading video</h2>
            <p>{progress < 100 ? `${progress}% uploaded` : "Checking the uploaded video…"}</p>
            <progress value={progress} max="100" aria-label="Upload progress" />
          </div>
        )}

        {videoId && !uploading && (
          <div className="progress-panel" aria-live="polite">
            <div className={`state-icon ${video?.status ?? "queued"}`} aria-hidden="true">
              {video?.status === "ready" ? "✓" : video?.status === "failed" ? "!" : "…"}
            </div>
            <h2 id="upload-heading">{video?.title ?? "Your video"}</h2>
            <p className="video-state">{video ? statusText[video.status] : "Checking video status…"}</p>
            {video?.status === "processing" && <progress aria-label="Video processing" />}
            {(video?.error_message || pollError) && (
              <p className={video?.error_message ? "error-message" : "muted-message"}>
                {video?.error_message ?? pollError}
              </p>
            )}
            {video?.status === "ready" && video.watch_url && (
              <div className="share-actions">
                <a className="watch-link" href={video.watch_url}>Open watch page</a>
                <button
                  className="secondary-button"
                  type="button"
                  onClick={() => void copyShareLink(video.watch_url!)}
                >
                  {copied ? "Link copied" : "Copy share link"}
                </button>
              </div>
            )}
            <button className="secondary-button" type="button" onClick={resetUpload}>
              Upload another video
            </button>
          </div>
        )}
        {error && <p className="error-message" role="alert">{error}</p>}
      </section>
      <section className="library" aria-labelledby="library-heading">
        <h2 id="library-heading">Your videos</h2>
        {library.length === 0 ? (
          <p className="muted-message">Your library is empty.</p>
        ) : (
          library.map((item) => (
            <div className="library-row" key={item.id}>
              <button
                className="library-title"
                type="button"
                onClick={() => {
                  setVideoId(item.id);
                  setVideo(item);
                }}
              >
                {item.title}
              </button>
              <span className="library-status">
                {item.status === "ready" && item.watch_url ? (
                  <a href={item.watch_url}>Watch</a>
                ) : (
                  item.status
                )}
              </span>
            </div>
          ))
        )}
      </section>
    </main>
  );
}
