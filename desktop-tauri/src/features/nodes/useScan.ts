import { useCallback, useState } from "react";

import { friendly } from "../../api/errors";
import { transport } from "../../ipc/transport";

export interface DiscoveredAgent { name: string; address: string; port: number; version: string | null }
export interface Scan { busy: boolean; error: string | null; /** Null: nobody looked yet. */ found: DiscoveredAgent[] | null; start: () => Promise<void> }

/** An mDNS scan for machines that run lycosa-agent (ADR-018), only when the user asks, so that
 * the app never sends multicast traffic by itself. */
export function useScan(): Scan {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [found, setFound] = useState<DiscoveredAgent[] | null>(null);
  const start = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      setFound(await transport().invoke<DiscoveredAgent[]>("lan_scan"));
    } catch (e) {
      setError(`${friendly(e)} — mDNS needs UDP 5353 allowed on this machine.`);
    } finally {
      setBusy(false);
    }
  }, []);
  return { busy, error, found, start };
}
