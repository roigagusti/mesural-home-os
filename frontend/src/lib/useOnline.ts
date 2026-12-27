import { useEffect, useState } from "react";

// Live updates: Server-Sent Events from /api/events; falls back to polling when the stream drops.
export function useLiveRefresh(onTick: () => void) {
  const [online, setOnline] = useState(navigator.onLine);
  useEffect(() => {
    const goOnline = () => setOnline(true);
    const goOffline = () => setOnline(false);
    window.addEventListener("online", goOnline);
    window.addEventListener("offline", goOffline);
    let es: EventSource | null = null;
    try {
      es = new EventSource("/api/events");
      es.addEventListener("reading", () => onTick());
      es.onerror = () => setOnline(false);
      es.onopen = () => setOnline(true);
    } catch {
      setOnline(false);
    }
    const poll = window.setInterval(onTick, 60_000);
    return () => {
      window.removeEventListener("online", goOnline);
      window.removeEventListener("offline", goOffline);
      es?.close();
      window.clearInterval(poll);
    };
  }, [onTick]);
  return online;
}
