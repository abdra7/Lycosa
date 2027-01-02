// Where the computers stand in the graph: the controller in the middle, the others at its two
// sides, so that no name lies on another one.

export const NODE_RADIUS = 36;
export const HUB_RADIUS = 42;
export const MIN_ZOOM = 0.4;
export const MAX_ZOOM = 3;
/** From one computer to the next at the same side, with the name and two lines under it. */
const APART = 148;
const ABOVE = NODE_RADIUS + 12;
const BELOW = NODE_RADIUS + 62;

export interface Spot { x: number; y: number }
export interface View { zoom: number; x: number; y: number }

/** Places around the middle (0, 0) of a picture of this size, and the view that shows them all. */
export function placed(ids: readonly string[], width: number, height: number): { spots: Map<string, Spot>; view: View } {
  const [w, h] = [width || 800, height || 420];
  const sides = [ids.filter((_, i) => i % 2 === 0), ids.filter((_, i) => i % 2 === 1)];
  const reach = Math.max(HUB_RADIUS + NODE_RADIUS + 60, Math.min(w / 2 - 110, 270));
  const spots = new Map<string, Spot>();
  sides.forEach((side, s) => side.forEach((id, i) => {
    const y = (i - (side.length - 1) / 2) * APART;
    // those further up or down stand a little nearer, as on a circle
    const x = reach * Math.sqrt(Math.max(0.55, 1 - (y / (APART * Math.max(side.length, 2))) ** 2));
    spots.set(id, { x: s ? -x : x, y });
  }));
  const ys = [...spots.values()].map((p) => p.y);
  const [top, bottom] = [Math.min(-HUB_RADIUS - 12, ...ys.map((y) => y - ABOVE)), Math.max(HUB_RADIUS + 30, ...ys.map((y) => y + BELOW))];
  const zoom = Math.max(MIN_ZOOM, Math.min(1, h / (bottom - top)));
  return { spots, view: { zoom, x: w / 2, y: h / 2 - ((top + bottom) / 2) * zoom } };
}

export function hitTest(spots: ReadonlyMap<string, Spot>, x: number, y: number): string | null {
  for (const [id, p] of spots) if (Math.hypot(p.x - x, p.y - y) <= NODE_RADIUS + 6) return id;
  return null;
}

/** Zoom around a point, which stays where it is. */
export function zoomed(view: View, factor: number, at: Spot): View {
  const zoom = Math.min(Math.max(view.zoom * factor, MIN_ZOOM), MAX_ZOOM);
  return { zoom, x: at.x - (at.x - view.x) * (zoom / view.zoom), y: at.y - (at.y - view.y) * (zoom / view.zoom) };
}
