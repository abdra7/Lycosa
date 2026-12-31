// A bot's name in its color. A user can pick any color, so it is mixed with the text's until
// it can be read: at least 4.5 to 1 on every ground the page has, in both themes.

import type { CSSProperties } from "react";

const THEMES = {
  light: { text: "#111827", grounds: ["#ffffff", "#f8fafc"] },
  dark: { text: "#e6eaf2", grounds: ["#0f1522", "#161e30"] },
};
const FIRST = 0.72; // of the bot's own color, as in the approved pictures
const ENOUGH = 4.6;

const rgb = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const channel = (v: number) => (v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4);
const luminance = (hex: string) => rgb(hex).reduce((sum, v, i) => sum + channel(v) * [0.2126, 0.7152, 0.0722][i]!, 0);
export function contrast(a: string, b: string): number {
  const [low, high] = [luminance(a), luminance(b)].sort((x, y) => x - y) as [number, number];
  return (high + 0.05) / (low + 0.05);
}
const mix = (a: string, b: string, share: number) => `#${rgb(a).map((v, i) => Math.round(v * share + rgb(b)[i]! * (1 - share)).toString(16).padStart(2, "0")).join("")}`;

export function readable(color: string, theme: keyof typeof THEMES): string {
  const { text, grounds } = THEMES[theme];
  for (let share = FIRST; share > 0; share -= 0.04) {
    const mixed = mix(color, text, share);
    if (grounds.every((ground) => contrast(mixed, ground) >= ENOUGH)) return mixed;
  }
  return text;
}

/** Both colors as variables; the style sheet takes the one of the theme. Without a color of
 * its own, a bot has Lycosa's. */
export const nameStyle = (color: string | null): CSSProperties =>
  (color && /^#[0-9a-f]{6}$/i.test(color) ? { "--name-light": readable(color, "light"), "--name-dark": readable(color, "dark") } : {}) as CSSProperties;
