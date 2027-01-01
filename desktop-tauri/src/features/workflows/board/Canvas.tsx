import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent, type ReactNode } from "react";

import type { Point, Side } from "../../../api/agentWorkflows";
import { Icon } from "../../../components/icons";
import { IconButton } from "../../../components/ui";
import { colorStyle } from "./color";
import { boundsOf, curve, fit, lines, SIDE_AT, zoomAt, type Box, type Boxes, type Item, type View } from "./layout";

type Drag =
  | { kind: "pan"; from: Point; view: View }
  | { kind: "card"; id: string; from: Point; box: Box; moved: boolean }
  | { kind: "link"; id: string; side?: Side; from: Point; moved: boolean };

export interface CanvasItem extends Item { name: string; color: string | null }

const near = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y) < 4;
const inside = (p: Point, b: Box) => p.x >= b.x && p.x <= b.x + b.w && p.y >= b.y && p.y <= b.y + b.h;

/** The board: cards to move, lines to draw between them, and a view to pan
 * and zoom. It fills the whole window, under the panels; `free` is the part that
 * none of them covers. Everything here also has a way without the mouse, on the
 * cards and in the side panel. */
export function Canvas({ boardKey, focus, items, boxes, active, children, overlay, bottom, folded, onFold, onSelect, onMove, onConnect, onAddAfter, onDisconnect, onTidy, tidied }: {
  /** Another workflow: show all of it. */
  boardKey: string;
  /** The open agent: its card is never outside the view. */
  focus: string | null;
  items: CanvasItem[];
  boxes: Boxes;
  /** Agents at work: the lines into them move. */
  active: ReadonlySet<string>;
  children: (state: { box: (id: string) => Box; target: string | null }) => ReactNode;
  /** Drawn over the board, not zoomed. */
  overlay?: (toScreen: (p: Point) => Point, free: Box) => ReactNode;
  /** Beside the buttons of the view, along the lower edge. */
  bottom?: ReactNode;
  /** Every card is a circle. */
  folded: boolean;
  /** All of them to circles, or back to cards. */
  onFold: () => void;
  onSelect: (id: string | null) => void;
  onMove: (id: string, to: Point) => void;
  /** `side`: of an If block. */
  onConnect: (from: string, to: string, side?: Side) => void;
  onAddAfter: (id: string, at: Point | null, side?: Side) => void;
  onDisconnect: (from: string, to: string) => void;
  onTidy: () => void;
  tidied: boolean;
}) {
  const frame = useRef<HTMLDivElement>(null);
  const free = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState<Box>({ x: 0, y: 0, w: 900, h: 520 });
  const [view, setView] = useState<View>({ zoom: 1, x: 24, y: 24 });
  const drag = useRef<Drag | null>(null);
  const [moving, setMoving] = useState<{ id: string; at: Point } | null>(null);
  const [linking, setLinking] = useState<{ from: string; side?: Side; at: Point } | null>(null);
  const [hovered, setHovered] = useState<string | null>(null);
  // the view follows the workflow until the user moves it
  const touched = useRef<string | null>(null);

  useLayoutEffect(() => {
    const [el, part] = [frame.current!, free.current!];
    const measure = () => {
      if (!part.clientWidth) return;
      const [whole, now] = [el.getBoundingClientRect(), part.getBoundingClientRect()];
      const next = { x: now.left - whole.left, y: now.top - whole.top, w: now.width, h: now.height };
      setSize((old) => (old.x === next.x && old.y === next.y && old.w === next.w && old.h === next.h ? old : next));
    };
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    observer.observe(part);
    measure();
    return () => observer.disconnect();
  }, []);

  const shown = useMemo(() => {
    if (!moving) return boxes;
    const next = new Map(boxes);
    const box = next.get(moving.id);
    if (box) next.set(moving.id, { ...box, ...moving.at });
    return next;
  }, [boxes, moving]);
  const bounds = boundsOf(boxes);
  // the side panel makes the board narrower; that alone moves nothing
  const width = useRef(0);
  const showAll = useCallback((within = size) => {
    touched.current = null;
    setView(fit(bounds, within));
  }, [bounds.x, bounds.y, bounds.w, bounds.h, size]); // eslint-disable-line react-hooks/exhaustive-deps
  useLayoutEffect(() => {
    if (!focus) width.current = size.w;
    if (touched.current !== boardKey) showAll({ ...size, w: Math.max(size.w, width.current) });
  }, [boardKey, showAll, focus, size]);
  const card = focus ? boxes.get(focus) : undefined;
  const reveal = () => {
    if (card) setView((v) => {
      const into = (start: number, length: number, room: number) => (start + length > room - 16 ? room - 16 - start - length : start < 16 ? 16 - start : 0);
      const dx = into(v.x + card.x * v.zoom - size.x, card.w * v.zoom, size.w);
      const dy = into(v.y + card.y * v.zoom - size.y, card.h * v.zoom, size.h);
      return dx || dy ? { ...v, x: v.x + dx, y: v.y + dy } : v;
    });
  };
  // eslint-disable-next-line react-hooks/exhaustive-deps, react-hooks/set-state-in-effect -- the size is only known after the layout
  useLayoutEffect(reveal, [focus, size]);

  const zoomTo = useCallback((next: (zoom: number) => number, at?: Point) => {
    touched.current = boardKey;
    setView((v) => zoomAt(v, next(v.zoom), at ?? { x: size.x + size.w / 2, y: size.y + size.h / 2 }));
  }, [boardKey, size]);

  useEffect(() => {
    // not React's onWheel: only a listener like this may stop the page's own scroll
    const el = frame.current!;
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      if (e.ctrlKey || e.metaKey) return zoomTo((z) => z * Math.exp(-e.deltaY / 300), { x: e.clientX - rect.left, y: e.clientY - rect.top });
      touched.current = boardKey;
      setView((v) => ({ ...v, x: v.x - (e.shiftKey ? e.deltaY : e.deltaX), y: v.y - (e.shiftKey ? 0 : e.deltaY) }));
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, [boardKey, zoomTo]);

  const world = (e: { clientX: number; clientY: number }): Point => {
    const rect = frame.current!.getBoundingClientRect();
    return { x: (e.clientX - rect.left - view.x) / view.zoom, y: (e.clientY - rect.top - view.y) / view.zoom };
  };
  const cardAt = (p: Point, not: string) => [...shown].reverse().find(([id, box]) => id !== not && inside(p, box))?.[0] ?? null;

  const down = (e: PointerEvent) => {
    if (e.button !== 0) return;
    const at = e.target as HTMLElement;
    if (at.closest("[data-over]")) return;
    const from = { x: e.clientX, y: e.clientY };
    const port = at.closest<HTMLElement>("[data-port]");
    const header = at.closest<HTMLElement>("[data-drag]");
    if (port) drag.current = { kind: "link", id: port.dataset["port"]!, side: port.dataset["side"] as Side | undefined, from, moved: false };
    else if (header && !at.closest("[data-still]")) drag.current = { kind: "card", id: header.dataset["drag"]!, from, box: shown.get(header.dataset["drag"]!)!, moved: false };
    else if (at.closest("[data-card]")) return;
    else drag.current = { kind: "pan", from, view };
  };
  const move = (e: PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const at = { x: e.clientX, y: e.clientY };
    if (d.kind === "pan") {
      if (near(at, d.from) && touched.current !== boardKey) return;
      touched.current = boardKey;
      return setView({ ...d.view, x: d.view.x + at.x - d.from.x, y: d.view.y + at.y - d.from.y });
    }
    if (!d.moved && near(at, d.from)) return;
    if (!d.moved) frame.current?.setPointerCapture?.(e.pointerId);
    d.moved = true;
    if (d.kind === "card") setMoving({ id: d.id, at: { x: Math.round(d.box.x + (at.x - d.from.x) / view.zoom), y: Math.round(d.box.y + (at.y - d.from.y) / view.zoom) } });
    else setLinking({ from: d.id, side: d.side, at: world(e) });
  };
  const up = (e: PointerEvent) => {
    const d = drag.current;
    drag.current = null;
    if (!d) return;
    if (d.kind === "pan") { if (near({ x: e.clientX, y: e.clientY }, d.from)) onSelect(null); return; }
    if (d.kind === "card") {
      if (!d.moved) onSelect(d.id);
      else if (moving) { touched.current = boardKey; onMove(d.id, moving.at); }
      return setMoving(null);
    }
    setLinking(null);
    if (!d.moved) return onAddAfter(d.id, null, d.side);
    const at = world(e);
    const to = cardAt(at, d.id);
    if (to) onConnect(d.id, to, d.side);
    else if (!inside(at, shown.get(d.id)!)) onAddAfter(d.id, at, d.side);
  };

  const all = lines(items, shown);
  const byId = new Map(items.map((i) => [i.id, i]));
  const target = linking ? cardAt(linking.at, linking.from) : null;
  const source = linking && shown.get(linking.from);
  const start = source && { x: source.x + source.w * (linking.side ? SIDE_AT[linking.side] : 0.5), y: source.y + source.h };
  const box = (id: string) => shown.get(id)!;
  const dots = 24 * view.zoom * (view.zoom < 0.7 ? 2 : 1);
  return (<>
    <div ref={frame} className={`wf-canvas ${linking ? "linking" : ""} ${moving ? "moving" : ""}`} data-testid="workflow-board" onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={() => { drag.current = null; setMoving(null); setLinking(null); }}
      style={{ backgroundPosition: `${view.x}px ${view.y}px`, backgroundSize: `${dots}px ${dots}px` }}>
      <div className="wf-world" style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.zoom})` }}>
        <svg className="wf-lines" aria-hidden="true">
          {all.map((l) => {
            const id = `${l.from}>${l.to}`;
            const tip = l.side ? `M${l.end.x - 1} ${l.end.y} l-7 -5 v10 z` : `M${l.end.x} ${l.end.y - 1} l-5 -7 h10 z`;
            return (
              <g key={id} className={`${active.has(l.to) ? "active" : ""} ${hovered === id ? "hovered" : ""}`} style={colorStyle(byId.get(l.to)!.color)} onPointerEnter={() => setHovered(id)} onPointerLeave={() => setHovered(null)}>
                <path className="wf-line-hit" d={l.path} />
                <path className="wf-line" d={l.path} />
                <path className="wf-tip" d={tip} />
              </g>
            );
          })}
          {linking && start && <path className="wf-line draft" d={curve(start, linking.at)} />}
        </svg>
        {all.map((l) => {
          const id = `${l.from}>${l.to}`;
          return <button key={id} type="button" data-over className={`wf-cut ${hovered === id ? "on" : ""}`} style={{ left: l.side ? l.end.x - 14 : l.end.x, top: l.side ? l.end.y : l.end.y - 16 }} title="Remove this connection" aria-label={`Remove the connection from ${byId.get(l.from)!.name} to ${byId.get(l.to)!.name}`} onPointerEnter={() => setHovered(id)} onPointerLeave={() => setHovered(null)} onClick={() => onDisconnect(l.from, l.to)}><Icon name="close" size={20} /></button>;
        })}
        {children({ box, target })}
      </div>
      {overlay?.((p) => ({ x: view.x + p.x * view.zoom, y: view.y + p.y * view.zoom }), size)}
    </div>
    <div ref={free} className="wf-free" aria-hidden="true" />
    <div className="wf-bottom">
      <div className="wf-zoom" role="group" aria-label="View">
        <IconButton icon="minus" label="Zoom out" onClick={() => zoomTo((z) => z / 1.2)} />
        <button type="button" className="wf-percent" title="Back to 100%" onClick={() => zoomTo(() => 1)}>{Math.round(view.zoom * 100)}%</button>
        <IconButton icon="add" label="Zoom in" onClick={() => zoomTo((z) => z * 1.2)} />
        <IconButton icon="fit" label="Show the whole workflow" onClick={() => { width.current = 0; showAll(); }} />
        <IconButton icon="grid" label="Tidy up the cards" disabled={tidied} onClick={() => { touched.current = null; onTidy(); }} />
        <IconButton icon={folded ? "expand" : "collapse"} label={folded ? "Open all the cards" : "Fold all the cards"} onClick={() => { touched.current = null; onFold(); }} />
      </div>
      {bottom}
    </div>
  </>);
}
