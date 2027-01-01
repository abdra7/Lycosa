import type { ReactNode } from "react";

import "../styles/waiting.css";

/**
 * The waiting screen: a web that weaves itself (the owner's design), and below it how far the
 * start of Lycosa is. Eight threads, four rings, eight nodes, again and again.
 */

function octagon(radius: number): string {
  return Array.from({ length: 8 }, (_, i) => nodePoint(radius, i))
    .map(({ x, y }) => `${x.toFixed(1)},${y.toFixed(1)}`)
    .join(" ");
}

function nodePoint(radius: number, i: number) {
  const angle = (Math.PI / 4) * i - Math.PI / 2;
  return { x: 160 + radius * Math.cos(angle), y: 160 + radius * Math.sin(angle) };
}

/** `done` is in percent. `children` are below the bar: a fault with its buttons, another way in.
 * `still`: nothing goes on, so the web is finished and doesn't move. */
export function WaitingScreen({ done, stage, still, children }: { done?: number | null; stage?: string | null; still?: boolean; children?: ReactNode }) {
  return (
    <div className={`waiting-page${still ? " still" : ""}`}>
      <svg className="waiting-web" viewBox="0 0 320 320" aria-hidden="true">
        {Array.from({ length: 8 }, (_, i) => {
          const outer = nodePoint(146, i);
          return (
            <line
              key={`thread-${i}`}
              className="waiting-thread"
              x1={160}
              y1={160}
              x2={outer.x}
              y2={outer.y}
              pathLength={100}
              style={{ animationDelay: `${i * 0.09}s` }}
            />
          );
        })}
        {[46, 80, 114, 146].map((radius, ring) => (
          <polygon
            key={radius}
            className="waiting-ring"
            points={octagon(radius)}
            pathLength={100}
            style={{ animationDelay: `${0.35 + ring * 0.38}s` }}
          />
        ))}
        {Array.from({ length: 8 }, (_, i) => {
          const node = nodePoint(146, i);
          return (
            <circle
              key={`node-${i}`}
              className="waiting-node"
              cx={node.x}
              cy={node.y}
              r={4}
              style={{ animationDelay: `${1.7 + i * 0.16}s` }}
            />
          );
        })}
      </svg>
      <div className="waiting-below">
        {done != null && (
          <div className="bar" role="progressbar" aria-label="Starting Lycosa" aria-valuenow={Math.round(done)}>
            <div style={{ width: `${done}%` }} />
          </div>
        )}
        <p className="small muted" role="status" aria-label={stage || still ? undefined : "Loading"}>{stage}</p>
        {children}
      </div>
    </div>
  );
}
