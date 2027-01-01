// Which questions of agents the user sees right now in a chat: for those there is no small
// card in the corner too (features/asks).

import { useCallback, useEffect, useRef, useSyncExternalStore } from "react";

let seen: ReadonlySet<string> = new Set();
const listeners = new Set<() => void>();
function set(id: string, here: boolean) {
  if (seen.has(id) === here) return;
  const next = new Set(seen);
  if (here) next.add(id); else next.delete(id);
  seen = next;
  listeners.forEach((tell) => tell());
}
const subscribe = (tell: () => void) => { listeners.add(tell); return () => { listeners.delete(tell); }; };
export const useSeenQuestions = () => useSyncExternalStore(subscribe, () => seen);

/** A ref for the element of an open question; null: it isn't open any more. */
export function useInView(id: string | null) {
  const place = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!id || !place.current) return;
    if (typeof IntersectionObserver === "undefined") { set(id, true); return () => set(id, false); }
    const watch = new IntersectionObserver((entries) => set(id, entries[entries.length - 1]!.isIntersecting), { threshold: 0.5 });
    watch.observe(place.current);
    return () => { watch.disconnect(); set(id, false); };
  }, [id]);
  return useCallback((element: HTMLDivElement | null) => { place.current = element; }, []);
}
