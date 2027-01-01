import { useEffect, useRef } from "react";

import type { Ask } from "../../api/types";
import { transport } from "../../ipc/transport";
import { kept } from "../../state/kept";
import { askId } from "./useAsks";

/** Off in Settings, Appearance: only the orange dot then. */
export const NOTICE = "lycosa_notice";

/** The system says it when somebody waits and Lycosa isn't in front: one time for each question.
 * Several at once are one notice, of the first. Rust looks whether the window is in front. */
export function useNotice(asks: Ask[]) {
  const told = useRef(new Set<string>());
  useEffect(() => {
    const fresh = asks.filter((a) => !told.current.has(askId(a)));
    fresh.forEach((a) => told.current.add(askId(a)));
    if (fresh[0] && kept(NOTICE, true)) void transport().invoke("notify_waiting", { who: fresh[0].who }).catch(() => {});
  }, [asks]);
}
