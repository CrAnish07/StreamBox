import { useEffect, useRef, useState, type FormEvent } from "react";
import VideoPlayer, { type RoomPlayback } from "./VideoPlayer";

type Message = { id: string; email: string; body: string; created_at: string };
type RoomInfo = {
  id: string;
  title: string;
  public_id: string;
  is_open: boolean;
  member_count: number;
  is_owner: boolean;
  position: number;
  is_playing: boolean;
  updated_at: string;
  sequence: number;
  messages: Message[];
};

export default function WatchRoomPage({ inviteToken }: { inviteToken: string }) {
  const [room, setRoom] = useState<RoomInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [closed, setClosed] = useState(false);
  const [connected, setConnected] = useState(false);
  const [connectionNotice, setConnectionNotice] = useState<string | null>(null);
  const socketRef = useRef<WebSocket | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let stopped = false;
    let socket: WebSocket | null = null;
    async function connect() {
      try {
        const joined = await fetch("/api/rooms/join", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ invite_token: inviteToken }),
        });
        if (!joined.ok) throw new Error(await readError(joined, "Couldn't join this room."));
        const { room_id: roomId } = await joined.json() as { room_id: string };
        const response = await fetch(`/api/rooms/${roomId}`);
        if (!response.ok) throw new Error(await readError(response, "Couldn't load this room."));
        const initial = await response.json() as RoomInfo;
        if (stopped) return;
        setRoom(initial);
        socket = new WebSocket(`${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}/api/rooms/${roomId}/socket`);
        socketRef.current = socket;
        socket.onopen = () => { if (!stopped) setConnected(true); };
        socket.onmessage = (event) => {
          const payload = JSON.parse(event.data) as Record<string, unknown>;
          if (payload.type === "snapshot") {
            setRoom(payload.room as RoomInfo);
          } else if (payload.type === "playback") {
            const playback = payload as unknown as RoomPlayback & { is_playing: boolean };
            setRoom((current) => current ? {
              ...current,
              position: playback.position,
              is_playing: playback.is_playing,
              updated_at: playback.updated_at,
              sequence: playback.sequence,
            } : current);
          } else if (payload.type === "chat") {
            setRoom((current) => current ? { ...current, messages: [...current.messages, payload as unknown as Message].slice(-100) } : current);
          } else if (payload.type === "error") {
            setError(String(payload.message));
          } else if (payload.type === "closed") {
            setClosed(true);
          }
        };
        socket.onclose = (event) => {
          if (!stopped) setConnected(false);
          if (!stopped && event.code === 4403) setError("Your room access has ended. Ask the owner for a new invitation.");
        };
        socket.onerror = () => {
          if (!stopped) setConnectionNotice("Live socket unavailable; using HTTP room sync.");
        };
      } catch (reason) {
        if (!stopped) setError(reason instanceof Error ? reason.message : "Couldn't join this room.");
      }
    }
    void connect();
    return () => {
      stopped = true;
      socket?.close();
      socketRef.current = null;
    };
  }, [inviteToken]);

  useEffect(() => {
    if (!room || connected || closed) return;
    const refresh = async () => {
      try {
        const response = await fetch(`/api/rooms/${room.id}`);
        if (!response.ok) return;
        const latest = await response.json() as RoomInfo;
        if (!latest.is_open) setClosed(true);
        setRoom((current) => {
          if (!current) return latest;
          const messages = [...current.messages, ...latest.messages]
            .filter((message, index, all) => all.findIndex((candidate) => candidate.id === message.id) === index)
            .slice(-100);
          return latest.sequence < current.sequence
            ? { ...latest, position: current.position, is_playing: current.is_playing, updated_at: current.updated_at, sequence: current.sequence, messages }
            : { ...latest, messages };
        });
      } catch {
        setConnectionNotice("Room connection is unavailable; retrying.");
      }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 1000);
    return () => window.clearInterval(timer);
  }, [room?.id, connected, closed]);

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth" }); }, [room?.messages.length]);

  async function control(action: "play" | "pause" | "seek", position?: number) {
    const socket = socketRef.current;
    if (socket?.readyState === WebSocket.OPEN) {
      try {
        socket.send(JSON.stringify({ type: "control", action, ...(position === undefined ? {} : { position }) }));
        return;
      } catch { setConnected(false); }
    }
    if (!room) return;
    try {
      const response = await fetch(`/api/rooms/${room.id}/control`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, ...(position === undefined ? {} : { position }) }),
      });
      if (!response.ok) throw new Error(await readError(response, "Playback control failed."));
      const payload = await response.json() as { position: number; is_playing: boolean; sequence: number; updated_at: string };
      setRoom((current) => current ? { ...current, ...payload } : current);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Playback control failed.");
    }
  }

  async function sendChat(event: FormEvent) {
    event.preventDefault();
    const body = draft.trim();
    const socket = socketRef.current;
    if (!body || !room) return;
    if (socket?.readyState === WebSocket.OPEN) {
      try {
        socket.send(JSON.stringify({ type: "chat", body }));
        setDraft("");
        return;
      } catch { setConnected(false); }
    }
    try {
      const response = await fetch(`/api/rooms/${room.id}/messages`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ body }),
      });
      if (!response.ok) throw new Error(await readError(response, "Couldn't send the message."));
      const message = await response.json() as Message;
      setRoom((current) => current ? { ...current, messages: [...current.messages.filter((item) => item.id !== message.id), message].slice(-100) } : current);
      setDraft("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Couldn't send the message.");
    }
  }

  async function closeRoom() {
    if (!room) return;
    const response = await fetch(`/api/rooms/${room.id}/close`, { method: "POST" });
    if (response.ok) {
      setClosed(true);
      socketRef.current?.close();
    } else setError(await readError(response, "Couldn't close the room."));
  }

  async function leaveRoom() {
    if (!room) return;
    await fetch(`/api/rooms/${room.id}/leave`, { method: "POST" });
    socketRef.current?.close();
    window.location.href = "/";
  }

  async function copyInvite() {
    await navigator.clipboard.writeText(window.location.href);
  }

  return (
    <main className="shell">
      <header className="topbar">
        <a className="brand" href="/"><span className="brand-mark" aria-hidden="true">S</span><span>StreamBox</span></a>
        <span className="status">{room ? `${room.member_count} of 4 in room` : "Watch room"}</span>
      </header>
      <section className="watch-content">
        <h1 className="watch-heading">{room?.title ?? "Watch together"}</h1>
        {error && <p className="error-message" role="alert">{error}</p>}
        {closed && <p className="muted-message">The owner closed this room.</p>}
        {room && !closed && (
          <>
            <p className="muted-message">{connected ? "Live connection is active. Everyone can control playback and chat." : connectionNotice ?? "Connecting to the room. HTTP sync will retry if needed."} The 5-second buttons and player seek are shared with the room.</p>
            <VideoPlayer
              publicId={room.public_id}
              roomPlayback={{ position: room.position, is_playing: room.is_playing, sequence: room.sequence, updated_at: room.updated_at }}
              onRoomControl={control}
            />
            <div className="room-layout">
              <section className="room-chat" aria-label="Room chat">
                <h2>Room chat</h2>
                <div className="room-messages" aria-live="polite">
                  {room.messages.length === 0 && <p className="room-empty">No messages yet.</p>}
                  {room.messages.map((message) => (
                    <p className="room-message" key={message.id}><strong>{message.email}</strong><span>{message.body}</span></p>
                  ))}
                  <div ref={endRef} />
                </div>
                <form className="room-chat-form" onSubmit={sendChat}>
                  <input className="title-input" maxLength={1000} value={draft} onChange={(event) => setDraft(event.target.value)} placeholder="Message the room" aria-label="Chat message" />
                  <button type="submit" disabled={!draft.trim()}>Send</button>
                </form>
              </section>
              <div className="room-actions">
                {room.is_owner ? (
                  <>
                    <button className="secondary-button" type="button" onClick={() => void copyInvite()}>Copy invite link</button>
                    <button className="secondary-button" type="button" onClick={() => void closeRoom()}>Close room</button>
                  </>
                ) : <button className="secondary-button" type="button" onClick={() => void leaveRoom()}>Leave room</button>}
              </div>
            </div>
          </>
        )}
        {!room && !error && <p className="muted-message" role="status">Joining room…</p>}
      </section>
    </main>
  );
}

async function readError(response: Response, fallback: string): Promise<string> {
  try {
    const payload = await response.json() as { detail?: string };
    return payload.detail ?? fallback;
  } catch { return fallback; }
}
