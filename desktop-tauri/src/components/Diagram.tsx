import { useEffect, useRef, useState, type PointerEvent, type WheelEvent } from "react";
import { createPortal } from "react-dom";

import { friendly } from "../api/errors";
import { saveDiagram } from "../ipc/pictures";
import { useTheme } from "../state/theme";
import { useToast } from "../state/toast";
import { Code } from "./AnswerCode";
import { Icon } from "./icons";
import { IconButton, Spinner, useCopy, useOutsideClick } from "./ui";

/** A diagram that a model wrote as Mermaid, drawn. With a mistake in it its text is shown. */
export function Diagram({ text }: { text: string }) {
  const dark = useTheme().mode === "dark";
  const [drawn, setDrawn] = useState<{ of: string; svg: string } | { of: string; line: string | null } | null>(null);
  const [large, setLarge] = useState(false);
  const copy = useCopy();
  const of = `${dark} ${text}`;
  useEffect(() => {
    let on = true;
    void import("./drawDiagram").then(async ({ drawn: draw, lineOf }) => {
      try {
        const svg = await draw(text, dark);
        if (on) setDrawn({ of, svg });
      } catch (e) { if (on) setDrawn({ of, line: lineOf(e) }); }
    }, () => { if (on) setDrawn({ of, line: null }); });
    return () => { on = false; };
  }, [of, text, dark]);
  const here = drawn?.of === of ? drawn : null;
  if (here && !("svg" in here)) return <Code language="mermaid" text={text} note={<p className="answer-code-note"><Icon name="warning" size={15} />This diagram has a mistake{here.line ? ` in line ${here.line}` : ""}, so you see its text.</p>} />;
  return <div className="answer-code" dir="ltr">
    <div className="answer-code-head">
      <span className="grow">Diagram</span>
      {here && <IconButton icon="expand" label="Show it large" onClick={() => setLarge(true)} />}
      <IconButton icon="copy" label="Copy the text of the diagram" onClick={() => void copy(text)} />
      {here && <Save svg={here.svg} />}
    </div>
    {here ? <Picture svg={here.svg} className="diagram" /> : <div className="diagram"><Spinner small /></div>}
    {large && here && <LargeView svg={here.svg} text={text} onClose={() => setLarge(false)} />}
  </div>;
}

/** The SVG in a page of its own: its styles can't reach the app, nor the app's styles it. */
function Picture({ svg, className }: { svg: string; className: string }) {
  const place = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const root = place.current!.shadowRoot ?? place.current!.attachShadow({ mode: "open" });
    root.innerHTML = svg; // cleaned by mermaid's strict level
  }, [svg]);
  return <div ref={place} className={className} role="img" aria-label="Diagram" />;
}

function Save({ svg }: { svg: string }) {
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const menu = useOutsideClick<HTMLDivElement>(() => setOpen(false));
  const save = async (kind: "png" | "svg") => {
    setOpen(false);
    try {
      const { asFile, asPng, inBase64 } = await import("./drawDiagram");
      const back = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
      if (await saveDiagram(kind, kind === "png" ? await asPng(svg, back) : inBase64(asFile(svg, back).svg))) toast.show("Diagram saved");
    } catch (e) { toast.show(`Could not save the diagram: ${friendly(e)}`, "error"); }
  };
  return <div className="menu-place" ref={menu} onKeyDown={(e) => { if (e.key === "Escape" && open) { e.stopPropagation(); setOpen(false); } }}>
    <IconButton icon="download" label="Save the diagram" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)} />
    {open && <div className="menu" role="menu"><button role="menuitem" onClick={() => void save("png")}>Save as PNG</button><button role="menuitem" onClick={() => void save("svg")}>Save as SVG</button></div>}
  </div>;
}

const between = (zoom: number) => Math.min(8, Math.max(0.2, zoom));

/** Over the whole window: the wheel zooms, and a drag moves it. */
function LargeView({ svg, text, onClose }: { svg: string; text: string; onClose: () => void }) {
  const copy = useCopy();
  const [{ zoom, x, y }, setView] = useState({ zoom: 1, x: 0, y: 0 });
  const grip = useRef<{ x: number; y: number } | null>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const by = (factor: number) => setView((v) => ({ ...v, zoom: between(v.zoom * factor) }));
  /** What is under the mouse stays there. */
  const wheel = (e: WheelEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const [mx, my] = [e.clientX - box.left - box.width / 2, e.clientY - box.top - box.height / 2];
    setView((v) => {
      const next = between(v.zoom * Math.exp(-e.deltaY / 500));
      const f = next / v.zoom;
      return { zoom: next, x: mx - (mx - v.x) * f, y: my - (my - v.y) * f };
    });
  };
  const drag = (e: PointerEvent) => {
    if (!grip.current) return;
    const { x: dx, y: dy } = grip.current;
    grip.current = { x: e.clientX, y: e.clientY };
    setView((v) => ({ ...v, x: v.x + e.clientX - dx, y: v.y + e.clientY - dy }));
  };
  return createPortal(<div className="overlay diagram-view" role="dialog" aria-modal="true" aria-label="Diagram">
    <div className="diagram-bar">
      <strong className="grow">Diagram</strong>
      <IconButton icon="minus" label="Smaller" onClick={() => by(1 / 1.25)} />
      <span className="small" aria-live="polite">{Math.round(zoom * 100)}%</span>
      <IconButton icon="add" label="Larger" onClick={() => by(1.25)} />
      <IconButton icon="fit" label="Fit to the window" onClick={() => setView({ zoom: 1, x: 0, y: 0 })} />
      <IconButton icon="copy" label="Copy the text of the diagram" onClick={() => void copy(text)} />
      <Save svg={svg} />
      <IconButton icon="close" label="Close" onClick={onClose} autoFocus />
    </div>
    <div className="diagram-page" onWheel={wheel} onPointerDown={(e) => { grip.current = { x: e.clientX, y: e.clientY }; e.currentTarget.setPointerCapture(e.pointerId); }} onPointerMove={drag} onPointerUp={() => { grip.current = null; }} onPointerCancel={() => { grip.current = null; }}>
      <div style={{ transform: `translate(${x}px, ${y}px) scale(${zoom})` }}><Picture svg={svg} className="diagram large" /></div>
    </div>
    <p className="small muted">Turn the mouse wheel to zoom, and drag to move. Esc closes it.</p>
  </div>, document.body);
}
