import { useEffect, useState } from "react";

import { transport } from "../../ipc/transport";
import { activeProfile, useSession } from "../../state/session";
import { useStandalone } from "../../state/standalone";

/** True when the URL's host is loopback: reachable only from this machine. */
export function isLoopbackHost(url: string): boolean {
  try {
    const host = new URL(url).hostname;
    return host === "localhost" || host === "127.0.0.1" || host === "[::1]";
  } catch {
    return false;
  }
}

/** A loopback controller URL rewritten to this machine's LAN IP, so agents
 * on other devices can reach it; unchanged otherwise. */
export function controllerUrlForOtherDevices(url: string, lanIp: string | null): string {
  if (!lanIp || !isLoopbackHost(url)) return url;
  const parsed = new URL(url);
  parsed.hostname = lanIp;
  return parsed.toString().replace(/\/+$/, "");
}

/** Where other devices reach this controller. `forOthers` is null while there is
 * no such address: Network is off, or this computer isn't on a network. */
export function useControllerAddress() {
  const session = useSession();
  const { status: local } = useStandalone();
  const profile = activeProfile(session.status);
  const configured = profile?.baseUrl ?? "http://<controller>:8000";
  const [lanIp, setLanIp] = useState<string | null>(null);
  const loopback = isLoopbackHost(configured);
  // the controller on this computer, reachable from other devices only in
  // network-controller mode, on its LAN port
  const isLocal = profile?.kind === "local";
  const localExposed = isLocal && !!local?.exposeOnLan;
  useEffect(() => {
    if (!loopback) return;
    void transport()
      .invoke<string | null>("lan_ipv4")
      .then(setLanIp)
      .catch(() => setLanIp(null));
  }, [loopback]);
  let baseUrl = controllerUrlForOtherDevices(configured, lanIp);
  if (localExposed && lanIp) baseUrl = `http://${lanIp}:${local!.lanPort}`;
  const reachable = isLocal ? localExposed && lanIp !== null : !isLoopbackHost(baseUrl);
  return { baseUrl, forOthers: reachable ? baseUrl : null, configured, loopback, lanIp, isLocal, localExposed };
}
