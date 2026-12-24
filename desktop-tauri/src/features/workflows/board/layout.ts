// Where the cards of a workflow go, and the lines between them. Pure
// functions: the board only draws what they return.

import type { Point, Side } from "../../../api/agentWorkflows";

export const CARD_W = 228;
/** The first agent of a workflow, with others after it. */
export const FIRST_W = 296;
export const CARD_H = 172;
/** A block has no prompt of its own. */
export const BLOCK_H = 126;
export const FOLDED_H = 58;
/** Where the lines leave an If block, as parts of its width. */
export const SIDE_AT: Record<Side, number> = { yes: 0.28, no: 0.72 };
const GAP_X = 16;
const GAP_Y = 52;
const INDENT = 26;
const STACK_GAP = 16;

export interface Item { id: string; depends_on: string[]; position: Point | null; branches?: Record<string, Side>; block?: { type: string } | null }
export interface Box extends Point { w: number; h: number }
export type Boxes = Map<string, Box>;
/** A line leaves from under the card, or to its side when it hangs there. */
export interface Line { from: string; to: string; path: string; end: Point; side: boolean }

/** The side of an If block that leads to a card; undefined from any other card. */
export const sideOf = (from: Item | undefined, to: Item): Side | undefined => (from?.block?.type === "if" ? to.branches?.[from.id] ?? "yes" : undefined);

const before = <T extends Item>(items: T[]) => {
  const ids = new Set(items.map((i) => i.id));
  return new Map(items.map((i) => [i.id, i.depends_on.filter((d) => ids.has(d) && d !== i.id)]));
};

/** The longest way from a first agent to each one: 0 for the first ones. */
export function depths(items: Item[]): Map<string, number> {
  const needs = before(items);
  const found = new Map<string, number>();
  const visit = (id: string, path: Set<string>): number => {
    const known = found.get(id);
    if (known !== undefined) return known;
    if (path.has(id)) return 0;
    const deeper = new Set(path).add(id);
    const depth = Math.max(-1, ...(needs.get(id) ?? []).map((d) => visit(d, deeper))) + 1;
    found.set(id, depth);
    return depth;
  };
  items.forEach((i) => visit(i.id, new Set()));
  return found;
}

/** The agent and every one that works after it. */
export function following(items: Item[], id: string): Set<string> {
  const found = new Set([id]);
  for (const one of found) for (const i of items) if (i.depends_on.includes(one)) found.add(i.id);
  return found;
}

/** The tree the automatic layout draws: each agent under the last one it
 * waits for. A circle, which the controller never saves, still has a first. */
function childrenOf(items: Item[]) {
  const needs = before(items);
  const depth = depths(items);
  const children = new Map<string, string[]>(items.map((i) => [i.id, []]));
  const roots: string[] = [];
  for (const { id } of items) {
    const parent = needs.get(id)!.filter((d) => depth.get(d)! < depth.get(id)!).sort((a, b) => depth.get(b)! - depth.get(a)!)[0];
    if (parent === undefined) roots.push(id);
    else children.get(parent)!.push(id);
  }
  // what follows "yes" stands left of what follows "no", like the lines
  const byId = new Map(items.map((i) => [i.id, i]));
  for (const i of items) if (i.block?.type === "if") children.get(i.id)!.sort((a, b) => SIDE_AT[sideOf(i, byId.get(a)!)!] - SIDE_AT[sideOf(i, byId.get(b)!)!]);
  return { roots, children };
}

/** `stack`: the last brothers stand below each other instead of side by side. */
function autoLayout(items: Item[], height: (id: string) => number, cardW: (id: string) => number, stack: boolean): Boxes {
  const { roots, children } = childrenOf(items);
  const boxes: Boxes = new Map();
  const kids = (id: string) => children.get(id)!;
  const ifs = new Set(items.filter((i) => i.block?.type === "if").map((i) => i.id));
  const hangs = (id: string) => stack && !ifs.has(id) && kids(id).length > 1 && kids(id).every((k) => !kids(k).length);
  const width = (id: string): number => {
    if (!kids(id).length) return cardW(id);
    if (hangs(id)) return Math.max(cardW(id), CARD_W + INDENT);
    return Math.max(cardW(id), kids(id).reduce((sum, k) => sum + width(k), 0) + GAP_X * (kids(id).length - 1));
  };
  // every row starts below the tallest card of the row above
  const rows: number[] = [];
  const measure = (id: string, row: number) => {
    rows[row] = Math.max(rows[row] ?? 0, height(id));
    if (!hangs(id)) kids(id).forEach((k) => measure(k, row + 1));
  };
  roots.forEach((r) => measure(r, 0));
  const top = (row: number) => rows.slice(0, row).reduce((sum, h) => sum + h + GAP_Y, 0);
  const place = (id: string, left: number, row: number) => {
    const own = width(id);
    const x = hangs(id) ? left : left + (own - cardW(id)) / 2;
    boxes.set(id, { x, y: top(row), w: cardW(id), h: height(id) });
    if (hangs(id)) {
      let y = top(row) + height(id) + STACK_GAP + 8;
      for (const k of kids(id)) {
        boxes.set(k, { x: x + INDENT, y, w: CARD_W, h: height(k) });
        y += height(k) + STACK_GAP;
      }
      return;
    }
    const inner = kids(id).reduce((sum, k) => sum + width(k), 0) + GAP_X * (kids(id).length - 1);
    let next = left + (own - inner) / 2;
    for (const k of kids(id)) {
      place(k, next, row + 1);
      next += width(k) + GAP_X;
    }
  };
  let left = 0;
  for (const r of roots) {
    place(r, left, 0);
    left += width(r) + GAP_X * 2;
  }
  return boxes;
}

const overlaps = (a: Box, b: Box) => a.x < b.x + b.w + 8 && b.x < a.x + a.w + 8 && a.y < b.y + b.h + 8 && b.y < a.y + a.h + 8;

/** Automatic until the user moves a card. From then on every card stays where
 * it is, and a new one takes the first free place under the one before it. */
export function layout(items: Item[], folded: ReadonlySet<string>, room = { w: 1200, h: 500 }): Boxes {
  const blocks = new Set(items.filter((i) => i.block).map((i) => i.id));
  const height = (id: string) => (folded.has(id) ? FOLDED_H : blocks.has(id) ? BLOCK_H : CARD_H);
  const leads = new Set(items.flatMap((i) => i.depends_on));
  const first = new Set(items.filter((i) => !i.depends_on.length && !i.block && leads.has(i.id)).map((i) => i.id));
  const cardW = (id: string) => (first.has(id) ? FIRST_W : CARD_W);
  if (items.every((i) => !i.position)) {
    // the one that shows larger cards in this window
    const [wide, stacked] = [autoLayout(items, height, cardW, false), autoLayout(items, height, cardW, true)];
    return fit(boundsOf(stacked), room).zoom > fit(boundsOf(wide), room).zoom ? stacked : wide;
  }
  const boxes: Boxes = new Map();
  for (const i of items) if (i.position) boxes.set(i.id, { ...i.position, w: cardW(i.id), h: height(i.id) });
  const depth = depths(items);
  for (const i of items.filter((x) => !x.position).sort((a, b) => depth.get(a.id)! - depth.get(b.id)!)) {
    const above = i.depends_on.map((d) => boxes.get(d)).find(Boolean);
    const bounds = boundsOf(boxes);
    const spot: Box = { x: above ? above.x : bounds.x, y: above ? above.y + CARD_H + GAP_Y : bounds.y + bounds.h + GAP_Y, w: cardW(i.id), h: height(i.id) };
    while ([...boxes.values()].some((b) => overlaps(b, spot))) spot.x += CARD_W + GAP_X;
    boxes.set(i.id, spot);
  }
  return boxes;
}

export function boundsOf(boxes: Boxes): Box {
  const all = [...boxes.values()];
  if (!all.length) return { x: 0, y: 0, w: CARD_W, h: CARD_H };
  const x = Math.min(...all.map((b) => b.x));
  const y = Math.min(...all.map((b) => b.y));
  return { x, y, w: Math.max(...all.map((b) => b.x + b.w)) - x, h: Math.max(...all.map((b) => b.y + b.h)) - y };
}

/** Straight parts with round corners through the points. */
export function rounded(points: Point[], radius = 8): string {
  const p = points.filter((a, i) => i === 0 || a.x !== points[i - 1]!.x || a.y !== points[i - 1]!.y);
  let d = `M${p[0]!.x} ${p[0]!.y}`;
  for (let i = 1; i < p.length - 1; i++) {
    const [a, b, c] = [p[i - 1]!, p[i]!, p[i + 1]!];
    const [la, lc] = [Math.hypot(b.x - a.x, b.y - a.y), Math.hypot(c.x - b.x, c.y - b.y)];
    const r = Math.min(radius, la / 2, lc / 2);
    d += ` L${b.x + ((a.x - b.x) / la) * r} ${b.y + ((a.y - b.y) / la) * r} Q${b.x} ${b.y} ${b.x + ((c.x - b.x) / lc) * r} ${b.y + ((c.y - b.y) / lc) * r}`;
  }
  const last = p[p.length - 1]!;
  return `${d} L${last.x} ${last.y}`;
}

/** From under one box to the top of another; around when it isn't below. */
export function route(a: Box, b: Point & { w: number; h: number }, side?: Side): { path: string; end: Point; side: boolean } {
  const start = { x: a.x + a.w * (side ? SIDE_AT[side] : 0.5), y: a.y + a.h };
  if (!side && b.x > a.x && b.x < a.x + a.w / 2 && b.y > start.y) {
    // hangs under its parent: down the left side, then into the card's side
    const x = a.x + INDENT / 2;
    const end = { x: b.x, y: b.y + Math.min(b.h / 2, 28) };
    return { path: rounded([{ x, y: a.y + a.h }, { x, y: end.y }, end]), end, side: true };
  }
  const end = { x: b.x + b.w / 2, y: b.y };
  if (end.y >= start.y + 24) {
    const middle = Math.max(start.y + 12, end.y - GAP_Y / 2);
    return { path: rounded([start, { x: start.x, y: middle }, { x: end.x, y: middle }, end]), end, side: false };
  }
  const beside = end.x > start.x ? Math.max(a.x + a.w, b.x - GAP_X) + GAP_X / 2 - 2 : Math.min(a.x, b.x + b.w + GAP_X) - GAP_X / 2 + 2;
  return { path: rounded([start, { x: start.x, y: start.y + 14 }, { x: beside, y: start.y + 14 }, { x: beside, y: end.y - 18 }, { x: end.x, y: end.y - 18 }, end]), end, side: false };
}

export function lines(items: Item[], boxes: Boxes): Line[] {
  const byId = new Map(items.map((i) => [i.id, i]));
  return items.flatMap((i) => i.depends_on.flatMap((from) => {
    const [a, b] = [boxes.get(from), boxes.get(i.id)];
    return a && b ? [{ from, to: i.id, ...route(a, b, sideOf(byId.get(from), i)) }] : [];
  }));
}

export interface View { zoom: number; x: number; y: number }
export const clampZoom = (zoom: number) => Math.min(1.5, Math.max(0.3, zoom));

/** The view that shows the whole workflow, never larger than life. */
export function fit(bounds: Box, size: { w: number; h: number }, margin = 24): View {
  const zoom = clampZoom(Math.min(1, (size.w - margin * 2) / bounds.w, (size.h - margin * 2) / bounds.h));
  return { zoom, x: (size.w - bounds.w * zoom) / 2 - bounds.x * zoom, y: Math.max(margin, (size.h - bounds.h * zoom) / 2) - bounds.y * zoom };
}

/** Zoom while the point under the pointer stays where it is. */
export function zoomAt(view: View, zoom: number, at: Point): View {
  const next = clampZoom(zoom);
  return { zoom: next, x: at.x - ((at.x - view.x) * next) / view.zoom, y: at.y - ((at.y - view.y) * next) / view.zoom };
}

/** The flow strip: a column for each step of the way, agents below each other.
 * Many agents take thinner rows, so that all of them stay in sight. */
export const PILL_W = 176;
export function flowLayout(items: Item[]): { boxes: Boxes; w: number; h: number } {
  const depth = depths(items);
  const columns: string[][] = [];
  // brothers stay together, in the order of the ones before them
  const order = new Map<string, number>();
  for (const i of [...items].sort((a, b) => depth.get(a.id)! - depth.get(b.id)! || Math.min(...a.depends_on.map((d) => order.get(d) ?? 0), 1e6) - Math.min(...b.depends_on.map((d) => order.get(d) ?? 0), 1e6))) {
    order.set(i.id, order.size);
    (columns[depth.get(i.id)!] ??= []).push(i.id);
  }
  const tallest = Math.max(1, ...columns.map((c) => c.length));
  const row = tallest <= 4 ? 34 : Math.max(22, Math.floor(176 / tallest));
  const pill = Math.min(28, row - 3);
  const h = tallest * row - (row - pill);
  const boxes: Boxes = new Map();
  columns.forEach((column, c) => {
    const slot = h / column.length;
    column.forEach((id, i) => boxes.set(id, { x: c * (PILL_W + 64), y: slot * i + (slot - pill) / 2, w: PILL_W, h: pill }));
  });
  return { boxes, w: Math.max(1, columns.length) * (PILL_W + 64) - 64, h };
}

/** Left to right, for the flow strip. */
export function sideways(a: Box, b: Box): string {
  const [x1, y1, x2, y2] = [a.x + a.w, a.y + a.h / 2, b.x, b.y + b.h / 2];
  const bend = Math.max(20, (x2 - x1) / 2);
  return `M${x1} ${y1} C${x1 + bend} ${y1} ${x2 - bend} ${y2} ${x2} ${y2}`;
}
