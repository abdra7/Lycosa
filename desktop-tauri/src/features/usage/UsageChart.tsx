import { useEffect, useId, useRef, useState } from "react";

import type { UsageDay } from "../../api/types";
import { ProviderIcon } from "../../components/ProviderIcon";
import { dayName, full, money, short } from "./format";

export type Measure = "tokens" | "cost";
export interface Series {
  id: string;
  name: string;
  providers: string[];
}

const HEIGHT = 236;
const TOP = 12;
const BOTTOM = 26;
const LEFT = 48;
const RIGHT = 2;

/** 0 and up to five round steps above it. */
export function ticks(max: number): number[] {
  if (!(max > 0)) return [0];
  const raw = max / 4;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw * 0.9999)!;
  return Array.from({ length: Math.ceil(max / step - 1e-9) + 1 }, (_, i) => i * step);
}

const of = (day: UsageDay, series: Series) => day.providers.filter((p) => series.providers.includes(p.provider));
const sum = (day: UsageDay, series: Series, measure: Measure) => of(day, series).reduce((n, p) => n + (p[measure] ?? 0), 0);

/** Each day's tokens or cost as a bar, one provider upon the other (mockup 12). Read it with the mouse
 * or the arrow keys; the table by day has the same numbers. */
export function UsageChart({ days, series, measure }: { days: UsageDay[]; series: Series[]; measure: Measure }) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(720);
  const [picked, setAt] = useState<number | null>(null);
  const pattern = useId();
  useEffect(() => {
    const el = box.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const seen = new ResizeObserver(() => el.clientWidth && setWidth(el.clientWidth));
    seen.observe(el);
    return () => seen.disconnect();
  }, []);

  const last = days.length - 1;
  const at = picked === null || picked > last ? null : picked;
  const levels = days.map((d) => {
    let n = 0;
    return series.map((s) => (n += sum(d, s, measure)));
  });
  const height = (i: number) => levels[i]?.[series.length - 1] ?? 0;
  const marks = ticks(Math.max(0, ...levels.map((_, i) => height(i))));
  const top = marks[marks.length - 1] || 1;
  const slot = (width - LEFT - RIGHT) / Math.max(1, days.length);
  const thick = Math.max(2, Math.min(44, slot * 0.74));
  const x = (i: number) => LEFT + slot * (i + 0.5);
  const y = (v: number) => TOP + (HEIGHT - TOP - BOTTOM) * (1 - v / top);
  const decimals = marks[1] !== undefined && marks[1] % 1 ? (marks[1] < 0.1 ? 3 : 2) : 0;
  const tick = (v: number) =>
    measure === "cost" ? `$${v.toLocaleString("en-US", { minimumFractionDigits: v ? decimals : 0, maximumFractionDigits: 3 })}` : short(v).replace(/\.0+(?=\D)|(?<=\.\d)0(?=\D)/, "");
  const value = (v: number) => (measure === "tokens" ? short(v) : money(v));
  const day = at === null ? null : days[at]!;
  const most = days.reduce((best, _, i) => (height(i) > height(best) ? i : best), 0);
  const to = (i: number) => setAt(Math.max(0, Math.min(last, i)));

  return (
    <div
      ref={box}
      className="usage-chart"
      tabIndex={0}
      role="group"
      aria-label={`${measure === "tokens" ? "Tokens" : "Known cost"} of each day${height(most) ? `, most on ${dayName(days[most]!.day, true)}: ${value(height(most))}` : ""}. The arrow keys read a day; the table by day has the same numbers.`}
      onKeyDown={(e) => {
        const go = { ArrowLeft: (at ?? days.length) - 1, ArrowRight: (at ?? -1) + 1, Home: 0, End: last }[e.key];
        if (go === undefined) return;
        e.preventDefault();
        to(go);
      }}
      onBlur={() => setAt(null)}
      onPointerLeave={() => setAt(null)}
      onPointerMove={(e) => to(Math.floor((e.clientX - e.currentTarget.getBoundingClientRect().left - LEFT) / slot))}
    >
      <svg width={width} height={HEIGHT} aria-hidden="true">
        <defs>
          <pattern id={pattern} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="2" height="6" fill="var(--text-2)" />
          </pattern>
        </defs>
        {marks.map((v) => (
          <g key={v}>
            <line x1={LEFT} x2={width - RIGHT} y1={y(v)} y2={y(v)} stroke="var(--border)" />
            <text x={LEFT - 8} y={y(v) + 4} textAnchor="end">
              {tick(v)}
            </text>
          </g>
        ))}
        {day && at !== null && <rect x={LEFT + slot * at} y={TOP} width={slot} height={HEIGHT - TOP - BOTTOM} fill="var(--chosen)" />}
        {days.map((d, i) => series.map((s, k) => {
          const [from, over] = [k ? levels[i]![k - 1]! : 0, levels[i]![k]!];
          if (over <= from) return null;
          const last = levels[i]!.slice(k + 1).every((l) => l <= over);
          const [up, down] = [y(over), y(from)];
          const round = last ? Math.min(4, thick / 2, down - up) : 0;
          const [l, r] = [x(i) - thick / 2, x(i) + thick / 2];
          return <path key={`${d.day} ${s.id}`} className={`usage-bar-part s${k + 1}`} fill={k === 3 ? `url(#${pattern})` : undefined} d={`M${l} ${down}V${up + round}Q${l} ${up} ${l + round} ${up}H${r - round}Q${r} ${up} ${r} ${up + round}V${down}Z`} />;
        }))}
        {[0, Math.floor(last / 2), last].map((i, n) => (
          <text key={n} x={x(i)} y={HEIGHT - 6} textAnchor={n === 0 ? "start" : n === 2 ? "end" : "middle"} dx={n === 0 ? -thick / 2 : n === 2 ? thick / 2 : 0}>
            {dayName(days[i]!.day)}
          </text>
        ))}
      </svg>
      {day && at !== null && (
        <div className="usage-tip" role="status" style={x(at) > width / 2 ? { right: width - x(at) + 12 } : { left: x(at) + 12 }}>
          <div className="muted">{dayName(day.day, true)}</div>
          <strong>{!day.requests ? "Nothing used" : measure === "tokens" ? `${full(day.tokens)} tokens` : day.cost === null ? (day.kind === "local" ? "No bill" : "Cost unknown") : money(day.cost)}</strong>
          {series
            .map((s, k) => ({ s, k, parts: of(day, s) }))
            .reverse()
            .map(({ s, k, parts }) => {
              if (!parts.length) return null;
              const known = measure === "tokens" || parts.some((p) => p.cost !== null);
              return (
                <div key={s.id} className="usage-tip-row">
                  <i className={`usage-key s${k + 1}`} />
                  <span className="grow">{s.name}</span>
                  <b>{known ? value(sum(day, s, measure)) : "—"}</b>
                </div>
              );
            })}
        </div>
      )}
    </div>
  );
}

export function Legend({ series }: { series: (Series & { names: string[] })[] }) {
  return (
    <div className="usage-legend">
      {series.map((s, k) => (
        <span key={s.id} title={s.names.length > 1 ? s.names.join(", ") : undefined}>
          <i className={`usage-key s${k + 1}`} />
          {s.providers.length === 1 && <ProviderIcon provider={s.providers[0]!} name={s.name} size={16} />}
          {s.name}
        </span>
      ))}
    </div>
  );
}
