// A new version of the app (ADR-094): what the Rust side says about it, and the steps the user asks for.

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { friendly } from "../api/errors";
import { transport } from "../ipc/transport";

export interface UpdateStatus {
  phase: "none" | "found" | "getting" | "ready" | "installing";
  version: string | null;
  notes: string | null;
  got: number;
  total: number | null;
  /** This app can't change itself: the user gets the new file from the page of the releases. */
  byHand: boolean;
  lookedAt: number | null;
}

/** How much works on this computer now. */
export interface Work { agents?: number; workflows?: number; groups?: number; documents?: number; downloads?: number }

export interface UpdateSettings {
  /** Look for updates by itself. */
  look: boolean;
  /** Get them by itself. Installing still asks. */
  get: boolean;
}

const KEY = "lycosa_updates";
const EVERY = 6 * 60 * 60_000;
const AGAIN = 10_000;
const NONE: UpdateStatus = { phase: "none", version: null, notes: null, got: 0, total: null, byHand: false, lookedAt: null };

function load(): UpdateSettings {
  try {
    return { look: true, get: false, ...(JSON.parse(localStorage.getItem(KEY) ?? "{}") as Partial<UpdateSettings>) };
  } catch {
    return { look: true, get: false };
  }
}

export const nothing = (work: Work) => Object.values(work).every((n) => !n);
/** A message that is not sent yet would be lost. */
const writing = () => [...document.querySelectorAll("textarea")].some((t) => t.value.trim());

interface UpdateContextValue {
  status: UpdateStatus;
  settings: UpdateSettings;
  setSettings: (settings: UpdateSettings) => void;
  /** Nothing to show: the user closed the card, or it comes by itself. */
  hidden: boolean;
  /** What went wrong with the last step that the user asked for. */
  fault: string | null;
  /** What keeps an update waiting; null: it can't be known; undefined: nothing was asked yet. */
  work: Work | null | undefined;
  /** It installs as soon as nothing works any more. */
  waiting: boolean;
  look: () => Promise<void>;
  start: () => Promise<void>;
  install: () => Promise<void>;
  wait: () => void;
  later: () => void;
  stop: () => void;
}

const UpdateContext = createContext<UpdateContextValue | null>(null);

export function UpdateProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<UpdateStatus>(NONE);
  const [settings, keepSettings] = useState(load);
  const [closed, setClosed] = useState<string | null>(null);
  const [fault, setFault] = useState<string | null>(null);
  const [work, setWork] = useState<Work | null | undefined>(undefined);
  const [waiting, setWaiting] = useState(false);
  const [quietly, setQuietly] = useState(false);
  const now = useRef(status);

  const take = useCallback((next: UpdateStatus | undefined) => {
    if (!next) return;
    now.current = next;
    setStatus(next);
  }, []);
  const run = useCallback(async (command: string) => take(await transport().invoke<UpdateStatus | undefined>(command)), [take]);

  useEffect(() => {
    let end: (() => void) | null = null;
    let over = false;
    void transport().listen<UpdateStatus>("lycosa://update", take).then((fn) => (over ? fn() : (end = fn)));
    void transport().invoke<UpdateStatus | undefined>("update_status").then(take).catch(() => {});
    return () => { over = true; end?.(); };
  }, [run, take]);

  // by itself it says nothing when it fails: without internet there is just no news
  useEffect(() => {
    if (!settings.look) return;
    const quiet = async () => {
      try {
        await run("update_look");
        if (settings.get && now.current.phase === "found" && !now.current.byHand) {
          setQuietly(true);
          await run("update_get");
        }
      } catch { /* the next time */ }
    };
    void quiet();
    const again = setInterval(() => void quiet(), EVERY);
    return () => clearInterval(again);
  }, [settings, run]);

  const install = useCallback(async () => {
    setFault(null);
    setWork(undefined);
    setWaiting(false);
    try { await transport().invoke("update_install"); } catch (e) { setFault(friendly(e)); }
  }, []);

  const ask = useCallback(() => transport().invoke<Work | null>("update_work").catch(() => null), []);

  /** What works now is asked until nothing does. */
  useEffect(() => {
    if (!work || status.phase !== "ready") return;
    const again = setInterval(() => void ask().then((next) => {
      if (!next || !nothing(next)) return setWork(next ?? work);
      if (!waiting) setWork(undefined);
      else if (!writing()) void install();
      else setWork(next);
    }), AGAIN);
    return () => clearInterval(again);
  }, [work, waiting, status.phase, ask, install]);

  const value = useMemo<UpdateContextValue>(() => ({
    status, settings, fault, work, waiting, install,
    setSettings: (next) => {
      keepSettings(next);
      try { localStorage.setItem(KEY, JSON.stringify(next)); } catch { /* only until the app closes */ }
    },
    hidden: closed === `${status.phase} ${status.version}` || (status.phase === "getting" && quietly),
    look: async () => {
      setFault(null);
      setClosed(null);
      await run("update_look");
    },
    start: async () => {
      setFault(null);
      setClosed(null);
      setQuietly(false);
      try {
        if (now.current.phase !== "ready") await run("update_get");
        if (now.current.phase !== "ready") return; // stopped
        const busy = await ask();
        if (busy && nothing(busy)) await install();
        else setWork(busy);
      } catch (e) { setFault(friendly(e)); }
    },
    wait: () => setWaiting(true),
    later: () => {
      setFault(null);
      setWork(undefined);
      setWaiting(false);
      setClosed(`${status.phase} ${status.version}`);
    },
    stop: () => void transport().invoke("update_stop"),
  }), [status, settings, closed, quietly, fault, work, waiting, install, run, ask]);
  return <UpdateContext.Provider value={value}>{children}</UpdateContext.Provider>;
}

export function useUpdate(): UpdateContextValue {
  const value = useContext(UpdateContext);
  if (!value) throw new Error("useUpdate needs its provider");
  return value;
}
