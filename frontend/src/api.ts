import { useCallback, useEffect, useRef, useState } from "react";

/* eslint-disable @typescript-eslint/no-explicit-any */
export type Row = Record<string, any>;

export class ApiError extends Error {}

export async function call<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers: { "X-Winchester": "1", ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError("Winchester is not running. Start it with ./winch start.");
  }
  const text = await res.text();
  const json = res.headers.get("content-type")?.includes("json");
  if (!res.ok) {
    const detail = json ? JSON.parse(text).detail : "";
    throw new ApiError(typeof detail === "string" && detail ? detail : `Something went wrong (${res.status}).`);
  }
  return (json ? JSON.parse(text) : text) as T;
}

type Listener = (e: Row) => void;
const listeners = new Set<Listener>();
const stateListeners = new Set<(up: boolean) => void>();
let source: EventSource | null = null;
let connected = true;

function setConnected(up: boolean) {
  connected = up;
  stateListeners.forEach((f) => f(up));
}

/* Browsers allow about six connections per site, so a hidden tab gives its live connection back and catches up when shown. */
let resting = false;
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    source?.close();
    source = null;
    resting = true;
  } else if (listeners.size) connect();
});

function connect() {
  if (source || document.hidden) return;
  source = new EventSource("/api/events/stream");
  source.onopen = () => {
    if (!connected || resting) listeners.forEach((f) => f({ type: "reconnected" }));
    resting = false;
    setConnected(true);
  };
  source.onmessage = (m) => {
    const e = JSON.parse(m.data);
    listeners.forEach((f) => f(e));
  };
  source.onerror = () => {
    setConnected(false);
    if (source?.readyState === EventSource.CLOSED) {
      source = null;
      setTimeout(connect, 2000);
    }
  };
}

export function useEvents(fn: Listener) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    connect();
    const l: Listener = (e) => ref.current(e);
    listeners.add(l);
    return () => void listeners.delete(l);
  }, []);
}

export function useConnected() {
  const [up, setUp] = useState(connected);
  useEffect(() => {
    stateListeners.add(setUp);
    return () => void stateListeners.delete(setUp);
  }, []);
  return up;
}

/** Load a resource and reload it when a matching event arrives. */
export function useData<T = any>(path: string | null, watch?: RegExp | ((e: Row) => boolean)) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const seq = useRef(0);
  const timer = useRef<number | undefined>(undefined);
  const load = useCallback(async () => {
    if (!path) return;
    const n = ++seq.current;
    try {
      const d = await call<T>("GET", path);
      if (n === seq.current) {
        setData(d);
        setError("");
      }
    } catch (e) {
      if (n === seq.current) setError((e as Error).message);
    }
  }, [path]);
  useEffect(() => {
    setData(null);
    void load();
    return () => {
      seq.current++;
      clearTimeout(timer.current);
    };
  }, [load]);
  useEvents((e) => {
    const hit = e.type === "reconnected" || (watch && (typeof watch === "function" ? watch(e) : watch.test(e.type)));
    if (hit) {
      clearTimeout(timer.current);
      timer.current = window.setTimeout(load, 120);
    }
  });
  return { data, error, reload: load };
}

/** Run a user action, tracking progress and showing the server's own explanation on failure. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = useCallback(async <T,>(fn: () => Promise<T>): Promise<T | undefined> => {
    setBusy(true);
    setError("");
    try {
      return await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }, []);
  return { busy, error, run, setError };
}

export const money = (n: number, unit = "USD") =>
  unit === "USD" ? n.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: n % 1 ? 2 : 0 }) : `${n.toLocaleString()} ${unit}`;
export const day = (iso?: string | null) =>
  iso ? new Date(iso.length === 10 ? `${iso}T12:00` : iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "";
export const time = (iso?: string | null) =>
  iso ? new Date(iso).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : "";
export function ago(iso: string) {
  const s = (Date.now() - +new Date(iso)) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return day(iso);
}
export function lasted(a?: string | null, b?: string | null) {
  if (!a) return "";
  const s = Math.max(0, Math.round((+(b ? new Date(b) : new Date()) - +new Date(a)) / 1000));
  return s < 60 ? `${s} s` : s < 3600 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
}
export const today = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};
