// The left bar: open with names, icons only, or hidden. Remembered on this computer.

import { useCallback, useEffect, useState } from "react";

export type BarState = "open" | "icons" | "hidden";
interface Bar { state: BarState; /** What comes back after hiding. */ shown: "open" | "icons"; width: number }

const KEY = "lycosa_left_bar";
export const NARROWEST = 220;
export const WIDEST = 320;
const START: Bar = { state: "icons", shown: "icons", width: 248 };
const within = (width: number) => Math.round(Math.min(WIDEST, Math.max(NARROWEST, width)));

function load(): Bar {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? "{}") as Partial<Bar>;
    return {
      state: saved.state === "open" || saved.state === "hidden" ? saved.state : "icons",
      shown: saved.shown === "open" ? "open" : "icons",
      width: typeof saved.width === "number" && Number.isFinite(saved.width) ? within(saved.width) : START.width,
    };
  } catch {
    return START;
  }
}

export function useBar() {
  const [bar, setBar] = useState(load);
  useEffect(() => {
    try { localStorage.setItem(KEY, JSON.stringify(bar)); } catch { /* only the memory of it is lost */ }
  }, [bar]);
  const set = useCallback((state: BarState) => setBar((old) => ({ ...old, state, shown: state === "hidden" ? old.shown : state })), []);
  /** Ctrl + \ : away, and back the way it was. */
  const toggle = useCallback(() => setBar((old) => ({ ...old, state: old.state === "hidden" ? old.shown : "hidden" })), []);
  const resize = useCallback((width: number) => setBar((old) => ({ ...old, width: within(width) })), []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // by the place of the key too, so an Arabic keyboard works
      if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey || e.repeat || (e.key !== "\\" && e.code !== "Backslash")) return;
      e.preventDefault();
      toggle();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggle]);
  return { ...bar, set, toggle, resize };
}
