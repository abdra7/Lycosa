import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { createPortal } from "react-dom";

import type { Mark, Picture } from "../../api/attachments";
import { friendly } from "../../api/errors";
import { useToast } from "../../state/toast";
import { Icon } from "../icons";
import { Button } from "../ui";
import { lineOf, paint, srcOf, withMarks } from "./picture";

const TOOLS: { tool: Mark["tool"]; label: string; icon: string }[] = [
  { tool: "draw", label: "Draw", icon: "pen" },
  { tool: "arrow", label: "Arrow", icon: "upright" },
  { tool: "circle", label: "Circle", icon: "circle" },
  { tool: "box", label: "Box", icon: "square" },
  { tool: "erase", label: "Erase", icon: "eraser" },
];
const COLORS: [color: string, name: string][] = [["#ef4444", "Red"], ["#f59e0b", "Orange"], ["#22c55e", "Green"], ["#3b82f6", "Blue"], ["#ffffff", "White"], ["#111827", "Black"]];

/** Draw on a picture before it is sent, with the mouse, a finger or a pen. It comes in place of
 * the large view, and goes back to it. */
export function PictureEditor({ picture, onDone, onCancel }: { picture: Picture; onDone: (picture: Picture) => void; onCancel: () => void }) {
  const toast = useToast();
  const [tool, setTool] = useState<Mark["tool"]>("draw");
  const [color, setColor] = useState(COLORS[0]![0]);
  const [marks, setMarks] = useState<Mark[]>(picture.drawn?.marks ?? []);
  const [size, setSize] = useState<{ width: number; height: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const sheet = useRef<HTMLCanvasElement>(null);
  const drawing = useRef<{ pointer: number; mark: Mark } | null>(null);

  const show = (all: readonly Mark[]) => {
    const on = sheet.current?.getContext("2d");
    if (!on || !size) return;
    on.clearRect(0, 0, size.width, size.height);
    paint(on, all, lineOf(size.width, size.height));
  };
  useLayoutEffect(() => show(marks)); // the canvas is empty again whenever its size was set
  const undo = () => setMarks((all) => all.slice(0, -1));
  const first = useRef<HTMLButtonElement>(null);
  useEffect(() => first.current?.focus(), []);

  const at = (e: PointerEvent<HTMLCanvasElement>, move = e.nativeEvent): [number, number] => {
    const box = e.currentTarget.getBoundingClientRect();
    return [((move.clientX - box.left) / box.width) * size!.width, ((move.clientY - box.top) / box.height) * size!.height];
  };
  const begin = (e: PointerEvent<HTMLCanvasElement>) => {
    if (drawing.current || !size || busy || e.button !== 0) return; // a second finger draws nothing
    e.currentTarget.setPointerCapture(e.pointerId);
    drawing.current = { pointer: e.pointerId, mark: { tool, color, points: [at(e)] } };
    show([...marks, drawing.current.mark]);
  };
  const move = (e: PointerEvent<HTMLCanvasElement>) => {
    const now = drawing.current;
    if (now?.pointer !== e.pointerId) return;
    // a fast pen has more places than one event for each picture of the screen
    const places = e.nativeEvent.getCoalescedEvents?.() ?? [];
    const points = (places.length ? places : [e.nativeEvent]).map((p) => at(e, p));
    now.mark.points = now.mark.tool === "draw" || now.mark.tool === "erase" ? [...now.mark.points, ...points] : [now.mark.points[0]!, points[points.length - 1]!];
    show([...marks, now.mark]);
  };
  const end = (e: PointerEvent<HTMLCanvasElement>) => {
    const now = drawing.current;
    if (now?.pointer !== e.pointerId) return;
    drawing.current = null;
    // a click is no arrow, circle or box
    if (now.mark.points.length > 1 || now.mark.tool === "draw") setMarks([...marks, now.mark]);
    else show(marks);
  };
  const done = async () => {
    setBusy(true);
    try { onDone(await withMarks(picture, marks)); } catch (e) { toast.show(`Could not keep the drawing: ${friendly(e)}`, "error"); setBusy(false); }
  };
  const key = (e: KeyboardEvent) => {
    if (e.key === "Escape") { e.stopPropagation(); onCancel(); }
    if (e.code === "KeyZ" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); undo(); }
  };
  const before = picture.drawn?.on ?? picture.data;
  return createPortal(<div className="overlay picture-view still" role="dialog" aria-modal="true" aria-label={`Draw on ${picture.name}`} onKeyDown={key}>
    <div className="draw-tools" role="toolbar" aria-label="Drawing">
      {TOOLS.map((t, i) => <button key={t.tool} ref={i ? undefined : first} type="button" className="draw-tool" aria-pressed={tool === t.tool} onClick={() => setTool(t.tool)}><Icon name={t.icon} size={19} /><span>{t.label}</span></button>)}
      <span className="draw-line" />
      {COLORS.map(([c, name]) => <button key={c} type="button" className="draw-color" aria-label={name} title={name} aria-pressed={color === c} style={{ background: c }} onClick={() => setColor(c)} />)}
      <span className="draw-line" />
      <button type="button" className="draw-tool" disabled={!marks.length} onClick={undo}><Icon name="undo" size={19} /><span>Undo</span></button>
    </div>
    <div className="draw-page">
      <div className="draw-sheet">
        <img src={srcOf(before)} alt={picture.name} draggable={false} onLoad={(e) => setSize({ width: e.currentTarget.naturalWidth, height: e.currentTarget.naturalHeight })} />
        {size && <canvas ref={sheet} {...size} data-tool={tool} onPointerDown={begin} onPointerMove={move} onPointerUp={end} onPointerCancel={end} />}
      </div>
    </div>
    <div className="picture-view-bar">
      <Button variant="text" disabled={!marks.length} onClick={() => setMarks([])}>Original</Button>
      <span className="grow" />
      <Button variant="outlined" onClick={onCancel}>Cancel</Button>
      <Button icon="check" busy={busy} onClick={() => void done()}>Done</Button>
    </div>
  </div>, document.body);
}
