import { useEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent } from "react";

import { Icon } from "../../components/icons";
import { NARROWEST, WIDEST, type useBar } from "../../state/bar";
import { SECTION_OF, useNav } from "../../state/nav";
import type { Ask } from "../../api/types";
import { isSettings } from "../settings/pages";
import { Spider } from "../voice/Spider";
import { SECTIONS } from "./sections";
import "../../styles/left-bar.css";

/** The one bar of every page. Hidden, it leaves a thin edge: the mouse on it shows the bar for
 * as long as it stays there, a click brings it back. */
export function LeftBar({ bar, asks, onSettings }: { bar: ReturnType<typeof useBar>; asks: Ask[]; onSettings: () => void }) {
  const nav = useNav();
  const [peek, setPeek] = useState(false);
  const hidden = bar.state === "hidden";
  const look = hidden ? bar.shown : bar.state;
  const waits = new Set(asks.map((a) => a.kind !== "voice" && SECTION_OF[a.kind]));
  // a moment, so that a mouse that slips off doesn't close it
  const leaving = useRef<ReturnType<typeof setTimeout>>(undefined);
  const stay = () => clearTimeout(leaving.current);
  const leave = () => { stay(); leaving.current = setTimeout(() => setPeek(false), 300); };
  useEffect(() => stay, []);
  const show = () => { setPeek(false); bar.toggle(); };
  return <>
    {hidden && !peek && <>
      <button type="button" className="bar-edge" aria-label="Show the left bar" title="Show the left bar (Ctrl + \)" onMouseEnter={() => setPeek(true)} onClick={show} />
      <Spider className="peeks" />
    </>}
    {(!hidden || peek) && (
      <nav className={`left-bar ${look}${hidden ? " over" : ""}`} aria-label="Sections" style={{ "--own-width": `${bar.width}px` } as CSSProperties} onMouseEnter={stay} onMouseLeave={hidden ? leave : undefined}>
        <div className="bar-sections">
          {SECTIONS.map((s) => (
            <button key={s.id} type="button" className="bar-item" data-page={s.id} title={look === "icons" ? s.label : undefined} aria-current={nav.section === s.id ? "page" : undefined} aria-description={waits.has(s.id) ? "Waits for you" : undefined} onClick={() => nav.go(s.id)}>
              <Icon name={s.icon} size={20} />
              <span className="bar-name">{s.label}</span>
              {waits.has(s.id) && <i className="bar-waits" aria-hidden="true" />}
            </button>
          ))}
        </div>
        <div className="bar-foot">
          <Spider />
          <button type="button" className="bar-item" data-page="settings" title={look === "icons" ? "Settings" : undefined} aria-current={isSettings(nav.section) ? "page" : undefined} onClick={onSettings}>
            <Icon name="settings" size={20} />
            <span className="bar-name">Settings</span>
          </button>
        </div>
        {look === "open" && !hidden && <Edge width={bar.width} onResize={bar.resize} />}
      </nav>
    )}
  </>;
}

/** The right edge of the open bar: pull it, or use the arrow keys. */
function Edge({ width, onResize }: { width: number; onResize: (width: number) => void }) {
  const pull = (e: PointerEvent<HTMLDivElement>) => {
    const from = e.clientX - width;
    const edge = e.currentTarget;
    edge.setPointerCapture(e.pointerId);
    const move = (m: globalThis.PointerEvent) => onResize(m.clientX - from);
    const end = () => { edge.removeEventListener("pointermove", move); edge.removeEventListener("pointerup", end); edge.removeEventListener("pointercancel", end); };
    edge.addEventListener("pointermove", move);
    edge.addEventListener("pointerup", end);
    edge.addEventListener("pointercancel", end);
  };
  const onKeyDown = (e: KeyboardEvent) => {
    const step = { ArrowLeft: -12, ArrowRight: 12 }[e.key];
    if (step === undefined) return;
    e.preventDefault();
    onResize(width + step);
  };
  return <div className="bar-pull" role="separator" aria-orientation="vertical" aria-label="Width of the left bar" aria-valuenow={width} aria-valuemin={NARROWEST} aria-valuemax={WIDEST} tabIndex={0} onPointerDown={pull} onKeyDown={onKeyDown} />;
}
