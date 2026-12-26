import { useEffect, useRef, useState, type CSSProperties } from "react";

import { Icon } from "../../../components/icons";

/** Card colors to pick from. The first is Lycosa's own and is saved as none,
 * so it follows the theme. */
export const CARD_COLORS: { value: string | null; name: string }[] = [
  { value: null, name: "Lycosa" },
  { value: "#5b8def", name: "Blue" },
  { value: "#2ba8a0", name: "Teal" },
  { value: "#3fa66b", name: "Green" },
  { value: "#d99a2b", name: "Amber" },
  { value: "#e2725b", name: "Coral" },
  { value: "#d9608f", name: "Rose" },
  { value: "#8e7ce6", name: "Violet" },
  { value: "#7c8aa5", name: "Slate" },
];

const channel = (v: number) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
const luminance = (hex: string) =>
  [1, 3, 5].map((i) => channel(parseInt(hex.slice(i, i + 2), 16) / 255)).reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i]!, 0);

/** Lycosa's dark blue or white: the one that is easier to see on the color. */
export function inkOn(hex: string): string {
  const l = luminance(hex);
  const dark = luminance("#13294b");
  return (l + 0.05) / (dark + 0.05) >= 1.05 / (l + 0.05) ? "#13294b" : "#ffffff";
}

/** The card's color as variables for its border, icon, button and line. */
export const colorStyle = (color: string | null): CSSProperties =>
  (color
    ? { "--agent": color, "--agent-line": color, "--agent-ink": inkOn(color) }
    : { "--agent": "var(--wf-own)", "--agent-line": "var(--wf-own-line)", "--agent-ink": "var(--on-primary)" }) as CSSProperties;

/** The system's window for a color of one's own reports every movement of the
 * hand. Each is shown, and the one where it rests is handed on (F-20). */
const RESTS_MS = 400;

export function ColorPicker({ value: saved, onChange, label = "Card color" }: { value: string | null; onChange: (color: string | null) => void; label?: string }) {
  const [moving, setMoving] = useState<string | null>(null);
  const value = moving ?? saved;
  const pick = (color: string | null) => { setMoving(null); onChange(color); };
  const rest = useRef(() => {});
  useEffect(() => { rest.current = () => { if (moving !== null) pick(moving); }; });
  useEffect(() => {
    const timer = setTimeout(() => rest.current(), RESTS_MS);
    return () => clearTimeout(timer);
  }, [moving]);
  const own = value !== null && !CARD_COLORS.some((c) => c.value === value);
  return (
    <div className="wf-colors" role="group" aria-label={label}>
      {CARD_COLORS.map((c) => (
        <button key={c.name} type="button" className="wf-swatch" style={colorStyle(c.value)} title={c.name} aria-label={c.name} aria-pressed={value === c.value} onClick={() => pick(c.value)}>
          {value === c.value && <Icon name="check" size={16} />}
        </button>
      ))}
      <label className={`wf-swatch wf-swatch-own ${own ? "on" : ""}`} style={own ? colorStyle(value) : undefined} title="Your own color">
        <Icon name={own ? "check" : "palette"} size={16} />
        <input type="color" aria-label="Your own color" value={value ?? "#a8c7fa"} onChange={(e) => setMoving(e.target.value.toLowerCase())} onBlur={() => rest.current()} />
      </label>
    </div>
  );
}
