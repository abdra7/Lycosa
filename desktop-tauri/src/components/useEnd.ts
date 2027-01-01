import { useCallback, useEffect, useRef } from "react";

/** A chat stays at its end while its reader is there, also when a diagram or the colors of
 * code come later and make it longer. Who reads further up isn't pulled away. `end` goes
 * there in any case: for what the user sends himself. */
export function useEnd() {
  const log = useRef<HTMLDivElement>(null);
  const there = useRef(true);
  const go = useCallback(() => {
    there.current = true;
    if (log.current) log.current.scrollTop = log.current.scrollHeight;
  }, []);
  useEffect(() => {
    const el = log.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const sizes = new ResizeObserver(() => { if (there.current) go(); });
    const watch = () => { sizes.disconnect(); for (const child of el.children) sizes.observe(child); };
    let last = el.scrollTop;
    const scrolled = () => {
      // what came below meanwhile is no reason: only the reader scrolls up
      if (el.scrollHeight - el.scrollTop - el.clientHeight < 60) there.current = true;
      else if (el.scrollTop < last) there.current = false;
      last = el.scrollTop;
    };
    const lines = new MutationObserver(watch);
    lines.observe(el, { childList: true });
    el.addEventListener("scroll", scrolled, { passive: true });
    watch();
    return () => { sizes.disconnect(); lines.disconnect(); el.removeEventListener("scroll", scrolled); };
  }, [go]);
  return { log, end: go };
}
