import { useCallback, useEffect, useState, type ReactNode } from "react";

import { transport } from "../ipc/transport";
import "../styles/window-frame.css";

interface Frame { ownTitleBar: boolean; maximized: boolean }
type Action = "minimize" | "toggle_maximize" | "close" | "drag";

const HEIGHT = 46;
/** Where the window can be held: the top of a page, but none of its buttons, and no dialog. */
const HOLDS = ".top-bar, .waiting-page, .auth-page, .fill-center";
const NOT_HERE = "button, a, input, select, textarea, [role=menu], [role=dialog]";

/** On Windows the page draws the title bar itself. Its buttons lie over everything, on every page
 * and over every dialog, so that Lycosa can always be closed. */
export function WindowFrame() {
  const [frame, setFrame] = useState<Frame | null>(null);
  const own = !!frame?.ownTitleBar;
  useEffect(() => {
    let gone = false;
    const look = () => void transport().invoke<Frame>("window_frame").then((f) => { if (!gone && f) setFrame(f); }).catch(() => {});
    look();
    window.addEventListener("resize", look);
    return () => { gone = true; window.removeEventListener("resize", look); };
  }, []);
  const act = useCallback((action: Action) => void transport().invoke("window_action", { action }).catch(() => {}), []);

  useEffect(() => {
    if (!own) return;
    document.documentElement.dataset.frame = "own";
    const free = (e: MouseEvent) => {
      const at = e.target as HTMLElement;
      return e.button === 0 && e.clientY < HEIGHT && !!at.closest(HOLDS) && !at.closest(NOT_HERE);
    };
    const hold = (e: MouseEvent) => { if (free(e) && e.detail === 1) act("drag"); };
    const twice = (e: MouseEvent) => { if (free(e)) act("toggle_maximize"); };
    document.addEventListener("mousedown", hold);
    document.addEventListener("dblclick", twice);
    return () => {
      delete document.documentElement.dataset.frame;
      document.removeEventListener("mousedown", hold);
      document.removeEventListener("dblclick", twice);
    };
  }, [own, act]);

  if (!own) return null;
  return <div className="window-buttons" role="group" aria-label="Window">
    <WindowButton label="Minimize" onClick={() => act("minimize")}><path d="M0 5.5h11" /></WindowButton>
    <WindowButton label={frame?.maximized ? "Restore" : "Maximize"} onClick={() => act("toggle_maximize")}>
      {frame?.maximized ? <><rect x=".5" y="2.5" width="8" height="8" rx="1.5" /><path d="M3 .5h5.5a2 2 0 0 1 2 2V8" /></> : <rect x=".5" y=".5" width="10" height="10" rx="1.5" />}
    </WindowButton>
    <WindowButton label="Close" close onClick={() => act("close")}><path d="M.5.5l10 10M10.5.5l-10 10" /></WindowButton>
  </div>;
}

const WindowButton = ({ label, close, onClick, children }: { label: string; close?: boolean; onClick: () => void; children: ReactNode }) =>
  <button type="button" className={`window-button${close ? " close" : ""}`} aria-label={label} title={label} onClick={onClick}><svg width="11" height="11" viewBox="0 0 11 11" fill="none" stroke="currentColor" aria-hidden="true">{children}</svg></button>;
