import { useEffect, useMemo, useRef, useState } from "react";

import { humanize, percent, statusColor } from "../../api/format";
import type { NodeInfo } from "../../api/types";
import { Icon } from "../../components/icons";
import { IconButton } from "../../components/ui";
import { useNav } from "../../state/nav";
import { hitTest, HUB_RADIUS, NODE_RADIUS, placed, zoomed, type Spot, type View } from "./graphPlaces";

const HUB: Spot = { x: 0, y: 0 };

/** The controller with every computer beside it, over the whole window and under every panel, as
 * the board of a workflow. `free` is what no panel and no text covers: the view fits in there. A
 * computer can be moved, empty space and the wheel move the view, Ctrl and the wheel zoom, and a
 * click opens a computer. `here`: the one that runs this
 * app. */
export function NodesGraph({ nodes, here }: { nodes: NodeInfo[]; here: string | null }) {
  const nav = useNav();
  const box = useRef<HTMLDivElement>(null);
  const free = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ x: 0, y: 0, w: 0, h: 0 });
  const [moved, setMoved] = useState<ReadonlyMap<string, Spot>>(new Map());
  const [own, setOwn] = useState<View | null>(null); // until somebody moves it, the view fits
  const drag = useRef<{ id: string | null; x: number; y: number; moved: boolean } | null>(null);
  useEffect(() => {
    const [el, part] = [box.current!, free.current!];
    const measure = () => {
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
  const ids = [...nodes].sort((a, b) => Number(b.name === here) - Number(a.name === here)).map((n) => n.id).join(",");
  const { spots: first, view: fits } = useMemo(() => placed(ids.split(","), size.w, size.h), [ids, size]);
  const spots = new Map([...first].map(([id, at]) => [id, moved.get(id) ?? at]));
  const view = own ?? { ...fits, x: fits.x + size.x, y: fits.y + size.y };

  const inside = (e: { clientX: number; clientY: number }): Spot => { const r = box.current!.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
  const world = (at: Spot): Spot => ({ x: (at.x - view.x) / view.zoom, y: (at.y - view.y) / view.zoom });
  const hit = (e: { clientX: number; clientY: number }) => { const at = world(inside(e)); return hitTest(spots, at.x, at.y); };
  const zoomBy = (factor: number, at: Spot = { x: size.x + size.w / 2, y: size.y + size.h / 2 }) => setOwn(zoomed(view, factor, at));

  return <>
    <div
      ref={box}
      className="graph-canvas"
      style={{ backgroundSize: `${22 * view.zoom}px ${22 * view.zoom}px`, backgroundPosition: `${view.x}px ${view.y}px` }}
      data-testid="nodes-graph"
      onWheel={(e) => {
        if (e.ctrlKey || e.metaKey) zoomBy(e.deltaY < 0 ? 1.1 : 1 / 1.1, inside(e));
        else setOwn({ ...view, x: view.x - (e.shiftKey ? e.deltaY : e.deltaX), y: view.y - (e.shiftKey ? 0 : e.deltaY) });
      }}
      onPointerDown={(e) => {
        drag.current = { id: hit(e), x: e.clientX, y: e.clientY, moved: false };
        e.currentTarget.setPointerCapture?.(e.pointerId);
      }}
      onPointerMove={(e) => {
        const d = drag.current;
        if (!d) return;
        const [dx, dy] = [e.clientX - d.x, e.clientY - d.y];
        if (!d.moved && Math.abs(dx) + Math.abs(dy) < 4) return;
        d.moved = true;
        d.x = e.clientX;
        d.y = e.clientY;
        const at = d.id && spots.get(d.id);
        if (at) setMoved(new Map(moved).set(d.id!, { x: at.x + dx / view.zoom, y: at.y + dy / view.zoom }));
        else setOwn({ ...view, x: view.x + dx, y: view.y + dy });
      }}
      onPointerUp={() => {
        const d = drag.current;
        drag.current = null;
        if (d?.id && !d.moved) nav.push({ kind: "node", nodeId: d.id });
      }}
      onPointerCancel={() => { drag.current = null; }}
    >
      <svg role="img" aria-label={`The controller and ${nodes.length} ${nodes.length === 1 ? "computer" : "computers"}`}>
        <g transform={`translate(${view.x} ${view.y}) scale(${view.zoom})`}>
          {nodes.map((n) => { const at = spots.get(n.id)!; return <line key={n.id} x1={0} y1={0} x2={at.x} y2={at.y} className={n.status === "online" ? "on" : "off"} />; })}
          <Ring at={HUB} radius={HUB_RADIUS} icon="hub" color="var(--link)" name="Controller" lines={[]} />
          {nodes.map((n) => <Ring key={n.id} at={spots.get(n.id)!} radius={NODE_RADIUS} icon="computer" color={n.unreachable ? "var(--warning)" : statusColor(n.status)} name={n.name} link lines={[about(n, here), usage(n)]} />)}
        </g>
      </svg>
    </div>
    <div ref={free} className="graph-free">
      <div className="graph-zoom">
        <IconButton icon="add" label="Zoom in" onClick={() => zoomBy(1.2)} />
        <IconButton icon="minus" label="Zoom out" onClick={() => zoomBy(1 / 1.2)} />
        <IconButton icon="fit" label="Reset view" onClick={() => { setOwn(null); setMoved(new Map()); }} />
      </div>
    </div>
  </>;
}

function about(n: NodeInfo, here: string | null): string {
  const role = n.role ?? n.recommended_role;
  return [n.status, n.name === here ? "this computer" : null, role && humanize(role)].filter(Boolean).join(" · ");
}

function usage({ metrics, status }: NodeInfo): string | null {
  const [cpu, ram] = [metrics?.["cpu_percent"], metrics?.["ram_percent"]];
  return status === "online" && (typeof cpu === "number" || typeof ram === "number") ? `CPU ${percent(cpu)} · RAM ${percent(ram)}` : null;
}

/** One circle with its state as a ring, and its name below it. */
function Ring({ at, radius, icon, color, name, lines, link }: { at: Spot; radius: number; icon: string; color: string; name: string; lines: (string | null)[]; link?: boolean }) {
  return <g className={link ? "graph-node" : undefined} transform={`translate(${at.x} ${at.y})`}>
    <circle r={radius} className="graph-ring" style={{ stroke: color }} />
    <g transform="translate(-13 -13)" className="graph-icon"><Icon name={icon} size={26} /></g>
    <text y={radius + 19} className="graph-name">{name}</text>
    {lines.filter(Boolean).map((line, i) => <text key={i} y={radius + 36 + i * 16}>{line}</text>)}
  </g>;
}
