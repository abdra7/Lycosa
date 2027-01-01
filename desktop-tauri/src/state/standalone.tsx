// The local controller's status, pushed by the Rust supervisor.

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { transport } from "../ipc/transport";

export type Phase = "unavailable" | "off" | "starting" | "running" | "stopping" | "error";
export type ServiceState = "stopped" | "starting" | "running" | "restarting" | "failed";

export interface ServiceStatus {
  name: "postgres" | "qdrant" | "backend" | "agent";
  label: string;
  state: ServiceState;
  pid: number | null;
  port: number | null;
  restarts: number;
  detail: string | null;
}

export interface StandaloneStatus {
  phase: Phase;
  stage: string | null;
  /** How far the start is, in percent. */
  progress?: number | null;
  message: string | null;
  services: ServiceStatus[];
  apiUrl: string | null;
  lanPort: number;
  enabled: boolean;
  exposeOnLan: boolean;
  localNode: boolean;
  localNodeName?: string;
  /** Folders the local node's agent may work in (ADR-046). */
  workspaceFolders: string[];
  /** The local node's agent may run terminal commands (ADR-049). */
  agentCommands?: boolean;
  /** The Lycosa user the local node runs this computer's Claude Code for. */
  claudeOwner?: string | null;
  /** Web search on this computer (ADR-071); null is off. */
  webSearch?: { engines: string; searxngUrl: string | null } | null;
  /** A browser for agents on this computer (ADR-075); null is off. */
  browser?: { sites: string; visible: boolean; app?: string } | null;
  /** The voice assistant may use programs, sound, screen and mouse here (ADR-096). */
  computerControl?: boolean;
  dataDir: string;
  runtime: { target: string; python: string; postgres: string; qdrant: string; backend: string } | null;
  adminEmail: string;
}

export interface AppInfo {
  version: string;
  os: string;
  standaloneAvailable: boolean;
}

interface StandaloneContextValue {
  status: StandaloneStatus | null;
  info: AppInfo | null;
  /** The app starts it by itself once. After a *Stop* it stays off until the user says so. */
  tried: boolean;
  /** It was there since the app is open. */
  wasUp: boolean;
  /** Start it, and with every start of the app from now on. */
  enable: () => Promise<void>;
}

const StandaloneContext = createContext<StandaloneContextValue>({ status: null, info: null, tried: false, wasUp: false, enable: async () => {} });

export function StandaloneProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<StandaloneStatus | null>(null);
  const [info, setInfo] = useState<AppInfo | null>(null);
  const [tried, setTried] = useState(false);
  const [wasUp, setWasUp] = useState(false);
  const enable = useCallback(async () => {
    setTried(true);
    await transport().invoke("standalone_enable");
  }, []);
  useEffect(() => {
    let unlisten: (() => void) | null = null;
    let cancelled = false;
    void transport()
      .listen<StandaloneStatus>("lycosa://standalone", (s) => {
        setStatus(s);
        if (s.phase !== "off" && s.phase !== "unavailable") setWasUp(true);
      })
      .then((fn) => {
        if (cancelled) fn();
        else unlisten = fn;
      });
    void transport()
      .invoke<StandaloneStatus>("standalone_status")
      .then((s) => {
        if (cancelled || !s) return;
        setStatus((current) => current ?? s);
        if (s.phase !== "off" && s.phase !== "unavailable") setWasUp(true);
      })
      .catch(() => {});
    void transport()
      .invoke<AppInfo>("app_info")
      .then((i) => !cancelled && setInfo(i))
      .catch(() => {});
    return () => {
      cancelled = true;
      unlisten?.();
    };
  }, []);
  const value = useMemo(() => ({ status, info, tried: tried || wasUp, wasUp, enable }), [status, info, tried, wasUp, enable]);
  return <StandaloneContext.Provider value={value}>{children}</StandaloneContext.Provider>;
}

export const useStandalone = () => useContext(StandaloneContext);

export const SERVICE_STATE_COLOR: Record<ServiceState, string> = {
  stopped: "var(--text-2)",
  starting: "var(--warning)",
  restarting: "var(--warning)",
  running: "var(--success)",
  failed: "var(--error)",
};
