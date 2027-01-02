import { useCallback, useState } from "react";

/** What was kept last, or what counts at first. */
export function kept(key: string, first: boolean): boolean {
  try { return (localStorage.getItem(key) ?? (first ? "1" : "0")) === "1"; } catch { return first; }
}

/** A yes or no of this computer that is still there at the next start. */
export function useKept(key: string, first: boolean): [boolean, (on: boolean) => void] {
  const [on, set] = useState(() => kept(key, first));
  const keep = useCallback((next: boolean) => {
    set(next);
    try { localStorage.setItem(key, next ? "1" : "0"); } catch { /* only the memory of it is lost */ }
  }, [key]);
  return [on, keep];
}

/** Runs for Ctrl (or Command) with a key, by the place of the key too, so that an Arabic keyboard works. */
export function withCtrl(e: KeyboardEvent, key: string, code: string): boolean {
  return (e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && !e.repeat && (e.key.toLowerCase() === key || e.code === code);
}
