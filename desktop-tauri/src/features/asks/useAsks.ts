import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { Ask } from "../../api/types";
import { usePrincipal } from "../../state/session";

export const ASKS = ["asks"];
export const askId = (ask: Ask) => String(ask.event.payload["approval_id"] ?? ask.event.payload["question_id"]);

/** All that waits for the user. An event says when it changes (`asks.changed`, in the shell);
 * asking now and then is for an event that got lost. */
export function useAsks() {
  const principal = usePrincipal();
  return useQuery({ queryKey: ASKS, queryFn: api.agentAsks, enabled: principal.type === "user" && principal.role !== "viewer", refetchInterval: 15_000, retry: false }).data ?? [];
}

/** The time, every few seconds: for what has an end. */
export function useNow(wanted: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!wanted) return;
    const tick = setInterval(() => setNow(Date.now()), 5_000);
    return () => clearInterval(tick);
  }, [wanted]);
  return now;
}
