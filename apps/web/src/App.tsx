import { useEffect, useState, type FormEvent } from "react";
import VideoPlayer from "./VideoPlayer";
import WatchRoomPage from "./WatchRoomPage";

type VideoStatus = "uploading" | "queued" | "processing" | "streaming" | "ready" | "failed";

type VideoInfo = {
  id: string;
  title: string;
  status: VideoStatus;
  public_id: string | null;
  watch_url: string | null;
  error_message: string | null;
};

type PendingUpload = {
  video_id: string;
  upload_id: string;
  chunk_size: number;
  expected_bytes: number;
  file_name: string;
  last_modified: number;
  fingerprint: string;
  title: string;
};

async function fingerprintFile(file: File): Promise<string | null> {
  if (!globalThis.crypto?.subtle) {
    return null;
  }
  const sampleSize = 64 * 1024;
  const first = new Uint8Array(await file.slice(0, sampleSize).arrayBuffer());
  const last = new Uint8Array(
    await file.slice(Math.max(0, file.size - sampleSize), file.size).arrayBuffer(),
  );
  const samples = new Uint8Array(first.length + last.length);
  samples.set(first);
  samples.set(last, first.length);
  try {
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", samples));
    return Array.from(digest, (value) => value.toString(16).padStart(2, "0")).join("");
  } catch {
    return null;
  }
}

function pendingMatchesFile(pending: PendingUpload | null, file: File): boolean {
  return pending !== null
    && pending.file_name === file.name
    && pending.expected_bytes === file.size
    && pending.last_modified === file.lastModified;
}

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
        <h1 className="watch-heading">Watch video</h1>
        <VideoPlayer publicId={publicId} />
      </section>
    </main>
  );
}

function errorFromResponse(responseText: string, fallback = "The upload could not be completed."): string {
  try {
    const payload = JSON.parse(responseText) as { detail?: string };
    return payload.detail ?? fallback;
  } catch {
    return fallback;
  }
}

export default function App() {
  const watchMatch = window.location.pathname.match(/^\/watch\/([^/]+)\/?$/);
  const roomMatch = window.location.pathname.match(/^\/room\/([^/]+)\/?$/);
  if (roomMatch) return <WatchRoomPage inviteToken={decodeURIComponent(roomMatch[1])} />;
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
  const pendingStorageKey = `streambox_pending_upload_${user.id}`;
  const [pendingUpload, setPendingUpload] = useState<PendingUpload | null>(() => {
    try {
      const saved = localStorage.getItem(pendingStorageKey);
      return saved ? (JSON.parse(saved) as PendingUpload) : null;
    } catch {
      return null;
    }
  });
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState(0);
  const [video, setVideo] = useState<VideoInfo | null>(null);
  const [videoId, setVideoId] = useState<string | null>(null);
  const [library, setLibrary] = useState<VideoInfo[]>([]);
  const [libraryLoading, setLibraryLoading] = useState(true);
  const [libraryError, setLibraryError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [copiedVideoId, setCopiedVideoId] = useState<string | null>(null);
  const [copyError, setCopyError] = useState<string | null>(null);
  const [copyErrorVideoId, setCopyErrorVideoId] = useState<string | null>(null);
  const [rowActionError, setRowActionError] = useState<string | null>(null);
  const [rowActionErrorVideoId, setRowActionErrorVideoId] = useState<string | null>(null);
  const [cancellingVideoId, setCancellingVideoId] = useState<string | null>(null);
  const [deletingVideoId, setDeletingVideoId] = useState<string | null>(null);

  useEffect(() => {
    try {
      if (pendingUpload) localStorage.setItem(pendingStorageKey, JSON.stringify(pendingUpload));
      else localStorage.removeItem(pendingStorageKey);
    } catch {
      // Upload continues for this page; persistence is best effort if storage is disabled.
    }
  }, [pendingStorageKey, pendingUpload]);

  useEffect(() => {
    let stopped = false;
    const refreshLibrary = async () => {
      try {
        const response = await fetch("/api/videos");
        if (!response.ok) throw new Error("Couldn't load your videos.");
        if (!stopped) {
          setLibrary((await response.json()) as VideoInfo[]);
          setLibraryError(null);
          setLibraryLoading(false);
        }
      } catch {
        if (!stopped) {
          setLibraryError("Couldn't load your videos. Check your connection and try again.");
          setLibraryLoading(false);
        }
      }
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

  async function uploadVideo() {
    if (!file || uploading) return;
    setError(null);
    setVideo(null);
    setVideoId(null);
    setProgress(0);
    setUploading(true);

    const fileTitle = title.trim() || file.name.replace(/\.[^.]+$/, "");
    try {
      const fingerprint = await fingerprintFile(file);
      if (
        pendingUpload
        && pendingMatchesFile(pendingUpload, file)
        && fingerprint !== null
        && pendingUpload.fingerprint !== fingerprint
      ) {
        setPendingUpload(null);
        throw new Error(
          "This file doesn't match the interrupted upload. Click Upload video again to start a new upload.",
        );
      }
      let upload: {
        video_id: string;
        upload_id: string;
        chunk_size: number;
        offset: number;
      } | null = null;
      let activeTitle = fileTitle;
      if (
        pendingUpload
        && pendingMatchesFile(pendingUpload, file)
        && pendingUpload.fingerprint === fingerprint
      ) {
        const head = await fetch(`/api/uploads/${pendingUpload.upload_id}`, { method: "HEAD" });
        if (head.ok) {
          const serverState = head.headers.get("Upload-State");
          const serverLength = Number(head.headers.get("Upload-Length"));
          const serverOffset = Number(head.headers.get("Upload-Offset"));
          if (
            serverLength === file.size
            && Number.isFinite(serverOffset)
            && ["open", "complete"].includes(serverState ?? "")
          ) {
            upload = {
              video_id: pendingUpload.video_id,
              upload_id: pendingUpload.upload_id,
              chunk_size: pendingUpload.chunk_size,
              offset: serverOffset,
            };
            activeTitle = pendingUpload.title;
          }
        } else if (head.status !== 404 && head.status !== 410) {
          throw new Error(
            errorFromResponse(await head.text(), `Couldn't resume upload (HTTP ${head.status}).`),
          );
        }
      }
      if (!upload) {
        const created = await fetch("/api/uploads", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title: fileTitle, expected_bytes: file.size }),
        });
        if (!created.ok) {
          throw new Error(
            errorFromResponse(
              await created.text(),
              `Upload session creation failed (HTTP ${created.status}). Check that the API is running and migrations are applied.`,
            ),
          );
        }
        const createdUpload = (await created.json()) as {
          video_id: string;
          upload_id: string;
          chunk_size: number;
          offset: number;
        };
        upload = createdUpload;
        setPendingUpload(fingerprint === null ? null : {
          ...createdUpload,
          expected_bytes: file.size,
          file_name: file.name,
          last_modified: file.lastModified,
          fingerprint,
          title: fileTitle,
        });
      }
      let offset = upload.offset;
      setProgress(Math.round((offset / file.size) * 100));
      while (offset < file.size) {
        const end = Math.min(offset + upload.chunk_size, file.size);
        const chunk = file.slice(offset, end);
        let response: Response;
        try {
          response = await fetch(`/api/uploads/${upload.upload_id}`, {
            method: "PATCH",
            headers: {
              "Content-Type": "application/octet-stream",
              "Upload-Offset": String(offset),
            },
            body: chunk,
          });
        } catch {
          const head = await fetch(`/api/uploads/${upload.upload_id}`, { method: "HEAD" });
          if (!head.ok) {
            throw new Error(
              "The upload connection was lost. Check that the API is running, then retry the upload.",
            );
          }
          offset = Number(head.headers.get("Upload-Offset") ?? offset);
          continue;
        }
        if (!response.ok) {
          const recoveredOffset = Number(response.headers.get("Upload-Offset"));
          if (response.status === 409 && Number.isFinite(recoveredOffset) && recoveredOffset > offset) {
            offset = recoveredOffset;
            setProgress(Math.round((offset / file.size) * 100));
            continue;
          }
          throw new Error(
            errorFromResponse(
              await response.text(),
              `Chunk upload failed (HTTP ${response.status}). Check the API logs and upload settings.`,
            ),
          );
        }
        const updated = (await response.json()) as { offset: number };
        offset = updated.offset;
        setProgress(Math.round((offset / file.size) * 100));
      }

      const completed = await fetch(`/api/uploads/${upload.upload_id}/complete`, { method: "POST" });
      if (!completed.ok) {
        throw new Error(
          errorFromResponse(
            await completed.text(),
            `Upload finalization failed (HTTP ${completed.status}). Check the API logs.`,
          ),
        );
      }
      const result = (await completed.json()) as { id: string; status: VideoStatus };
      setPendingUpload(null);
      setVideoId(result.id);
      setVideo({
        id: result.id,
        title: activeTitle,
        // Fetch the full status before treating a completed retry as terminal.
        status: "queued",
        public_id: null,
        watch_url: null,
        error_message: null,
      });
    } catch (caught) {
      setError(
        caught instanceof TypeError
          ? "Couldn't reach the StreamBox API. Start the API server and make sure PostgreSQL is available."
          : caught instanceof Error
            ? caught.message
            : "The upload could not be completed. Check the API server and try again.",
      );
    } finally {
      setUploading(false);
    }
  }

  function resetUpload() {
    setVideoId(null);
    setVideo(null);
    setFile(null);
    setTitle("");
    setError(null);
    setCopied(false);
    setProgress(0);
    setUploading(false);
  }

  async function copyShareLink(watchUrl: string, videoKey?: string) {
    setError(null);
    setCopyError(null);
    setCopyErrorVideoId(null);
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(watchUrl);
      } else if (!copyWithLegacyClipboard(watchUrl)) {
        throw new Error("Clipboard access is unavailable");
      }
      if (videoKey) setCopiedVideoId(videoKey);
      else setCopied(true);
    } catch {
      if (copyWithLegacyClipboard(watchUrl)) {
        if (videoKey) setCopiedVideoId(videoKey);
        else setCopied(true);
        return;
      }
      const message = "Couldn't copy the link. Open the watch page and copy its address, or use HTTPS for clipboard access.";
      if (videoKey) {
        setCopyError(message);
        setCopyErrorVideoId(videoKey);
      }
      else setError(message);
    }
  }

  async function createWatchRoom(videoKey: string) {
    try {
      const response = await fetch("/api/rooms", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ video_id: videoKey }),
      });
      if (!response.ok) throw new Error(errorFromResponse(await response.text(), "Couldn't create a watch room."));
      const result = await response.json() as { invite_token: string };
      window.location.href = `/room/${encodeURIComponent(result.invite_token)}`;
    } catch (caught) {
      setRowActionError(caught instanceof Error ? caught.message : "Couldn't create a watch room.");
      setRowActionErrorVideoId(videoKey);
    }
  }

  async function stopProcessingVideo(videoKey: string) {
    setRowActionError(null);
    setRowActionErrorVideoId(null);
    setCancellingVideoId(videoKey);
    try {
      const response = await fetch(`/api/videos/${videoKey}/cancel`, { method: "POST" });
      if (!response.ok) {
        throw new Error(errorFromResponse(await response.text(), "Couldn't stop this video."));
      }
      const stopped = (await response.json()) as VideoInfo;
      setLibrary((items) => items.map((item) => item.id === stopped.id ? stopped : item));
      if (videoId === stopped.id) setVideo(stopped);
    } catch (caught) {
      setRowActionError(caught instanceof Error ? caught.message : "Couldn't stop this video.");
      setRowActionErrorVideoId(videoKey);
    } finally {
      setCancellingVideoId(null);
    }
  }

  async function deleteVideo(videoKey: string, videoTitle: string) {
    if (!window.confirm(`Delete “${videoTitle}” and its stored video files? This cannot be undone.`)) return;
    setRowActionError(null);
    setRowActionErrorVideoId(null);
    setDeletingVideoId(videoKey);
    try {
      const response = await fetch(`/api/videos/${videoKey}`, { method: "DELETE" });
      if (!response.ok) {
        throw new Error(errorFromResponse(await response.text(), "Couldn't delete this video."));
      }
      setLibrary((items) => items.filter((item) => item.id !== videoKey));
      if (videoId === videoKey) {
        setVideoId(null);
        setVideo(null);
        setFile(null);
        setTitle("");
      }
      if (pendingUpload?.video_id === videoKey) setPendingUpload(null);
    } catch (caught) {
      setRowActionError(caught instanceof Error ? caught.message : "Couldn't delete this video.");
      setRowActionErrorVideoId(videoKey);
    } finally {
      setDeletingVideoId(null);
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
    streaming: "Streaming while processing continues",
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
        <h1>Your videos, ready to stream.</h1>
        <p className="lede">
          Upload an MP4, MOV, MKV, or MPEG-TS video. HLS segments become watchable as they are encoded. Fragmented MP4 and MPEG-TS can start before upload finishes; other files begin streaming after upload completes.
        </p>
      </section>

      <section className="upload-card" aria-labelledby="upload-heading">
        {!videoId && !uploading && (
          <>
            <div className="upload-icon" aria-hidden="true">↑</div>
            <h2 id="upload-heading">Upload a video</h2>
            <p>Up to 2 GiB. Compatible fragmented MP4 and MPEG-TS files can play before upload finishes. Videos are processed locally by this MVP.</p>
            {pendingUpload && (
              <p className="muted-message" role="status">
                An upload for {pendingUpload.file_name} is saved. Choose the same file to resume from the server’s last confirmed chunk.
              </p>
            )}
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
                accept=".mp4,.mov,.mkv,.ts,video/mp4,video/quicktime,video/x-matroska,video/mp2t"
                onChange={(event) => setFile(event.target.files?.[0] ?? null)}
              />
            </label>
            <button type="button" disabled={!file} onClick={uploadVideo}>
              {file && pendingMatchesFile(pendingUpload, file) ? "Resume upload" : "Upload video"}
            </button>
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
            {(video?.status === "processing" || video?.status === "streaming") && <progress aria-label="Video processing" />}
            {(video?.error_message || pollError) && (
              <p className={video?.error_message ? "error-message" : "muted-message"}>
                {video?.error_message ?? pollError}
              </p>
            )}
            {(video?.status === "streaming" || video?.status === "ready") && video.watch_url && (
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
            {(video?.status === "queued" || video?.status === "processing" || video?.status === "streaming") && (
              <button
                className="secondary-button"
                type="button"
                disabled={cancellingVideoId === video.id}
                onClick={() => void stopProcessingVideo(video.id)}
              >
                {cancellingVideoId === video.id ? "Stopping…" : "Stop processing"}
              </button>
            )}
            <button className="secondary-button" type="button" onClick={resetUpload}>
              Upload another video
            </button>
          </div>
        )}
        {error && <p className="error-message" role="alert">{error}</p>}
      </section>
      <section className="library" aria-labelledby="library-heading">
        <div className="library-heading">
          <div>
            <h2 id="library-heading">Video library</h2>
          </div>
          <span className="library-count">{library.length} {library.length === 1 ? "video" : "videos"}</span>
        </div>
        {libraryLoading ? (
          <div className="library-loading" role="status" aria-label="Loading your videos">
            <span>Loading your videos…</span>
            <i aria-hidden="true" />
            <i aria-hidden="true" />
            <i aria-hidden="true" />
          </div>
        ) : libraryError && library.length === 0 ? (
          <div className="library-empty"><p className="error-message" role="alert">{libraryError}</p></div>
        ) : library.length === 0 ? (
          <div className="library-empty">
            <p>Your library is empty.</p>
            <span>Videos you upload will appear here with their processing status and share links.</span>
          </div>
        ) : (
          <>
            {libraryError && <p className="muted-message" role="status">{libraryError} Showing the last loaded list.</p>}
            <div className="library-list">
              {library.map((item) => (
                <article className="library-row" key={item.id}>
                  <div className="library-video-info">
                    <h3 className="library-title">{item.title}</h3>
                    <span className={`status-pill ${item.status}`}>
                      <span className="status-dot" aria-hidden="true" />
                      {item.status === "queued" ? "Queued" : item.status === "processing" ? "Processing" : item.status === "streaming" ? "Streaming" : item.status === "ready" ? "Ready" : item.status === "failed" ? "Failed" : "Uploading"}
                    </span>
                    {item.status === "failed" && item.error_message && <p className="library-error">{item.error_message}</p>}
                  </div>
                  <div className="library-actions">
                    {(item.status === "streaming" || item.status === "ready") && item.watch_url && (
                      <>
                      <a className="library-watch" href={item.watch_url}>Open video</a>
                      <button className="library-copy" type="button" onClick={() => void createWatchRoom(item.id)}>Create watch room</button>
                      <button
                        className="library-copy"
                        type="button"
                        onClick={() => void copyShareLink(item.watch_url!, item.id)}
                      >
                        {copiedVideoId === item.id ? "Copied" : "Copy link"}
                      </button>
                      </>
                    )}
                    {(item.status === "queued" || item.status === "processing" || item.status === "streaming") && (
                      <button
                        className="library-cancel"
                        type="button"
                        disabled={cancellingVideoId === item.id}
                        onClick={() => void stopProcessingVideo(item.id)}
                      >
                        {cancellingVideoId === item.id ? "Stopping…" : "Stop processing"}
                      </button>
                    )}
                    <button
                      className="library-delete"
                      type="button"
                      disabled={deletingVideoId === item.id}
                      onClick={() => void deleteVideo(item.id, item.title)}
                    >
                      {deletingVideoId === item.id ? "Deleting…" : "Delete"}
                    </button>
                  </div>
                  {rowActionError && rowActionErrorVideoId === item.id && (
                    <p className="library-error" role="alert">{rowActionError}</p>
                  )}
                  {copyError && copyErrorVideoId === item.id && <p className="library-error" role="alert">{copyError}</p>}
                </article>
              ))}
            </div>
          </>
        )}
      </section>
    </main>
  );
}
