import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";

const GAP = 4;
/** The buttons of the window lie over everything at the top. */
const WINDOW_BAR = 50;

/** Something under a button and over everything, so that no panel cuts it off: where it stands,
 * and that a click beside it or another size of the window closes it. */
export function useFloating() {
  const [open, setOpen] = useState(false);
  const place = useRef<HTMLSpanElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState<{ left: number; top: number } | null>(null);
  useLayoutEffect(() => {
    if (!open || !place.current || !panel.current) return;
    const button = place.current.getBoundingClientRect();
    const { offsetWidth: w, offsetHeight: h } = panel.current;
    const below = button.bottom + GAP + h <= window.innerHeight - 8;
    setAt({ left: Math.max(8, Math.min(button.left, window.innerWidth - w - 8)), top: below ? button.bottom + GAP : Math.max(WINDOW_BAR, button.top - GAP - h) });
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    const outside = (e: MouseEvent) => { const to = e.target as Node; if (!panel.current?.contains(to) && !place.current?.contains(to)) close(); };
    document.addEventListener("mousedown", outside);
    window.addEventListener("resize", close);
    return () => { document.removeEventListener("mousedown", outside); window.removeEventListener("resize", close); };
  }, [open]);
  const style: CSSProperties = at ?? { opacity: 0 };
  return { open, setOpen, place, panel, style, toggle: () => { setAt(null); setOpen(!open); } };
}
