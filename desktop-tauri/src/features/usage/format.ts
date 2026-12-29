// The numbers of the Usage page in words. The app speaks English, so its numbers
// and dates do too, whatever language Windows has.

import type { CostKind, UsageSums } from "../../api/types";

/** 1,234 -> 1.23K. Three digits are enough to compare; the title has them all. */
export function short(n: number): string {
  for (const [size, unit] of [[1e9, "B"], [1e6, "M"], [1e3, "K"]] as const) {
    // 999,950 is 1.00M, not 1000K
    if (n >= size * 0.9995) {
      const v = n / size;
      return `${v >= 99.95 ? v.toFixed(0) : v >= 9.995 ? v.toFixed(1) : v.toFixed(2)}${unit}`;
    }
  }
  return String(n);
}

export const full = (n: number) => n.toLocaleString("en-US");

export const money = (n: number) => (n > 0 && n < 0.01 ? "< $0.01" : n.toLocaleString("en-US", { style: "currency", currency: "USD" }));

/** Never "0.0%" for something, and never "100.0%" for not all of it. */
export function share(part: number, all: number): string {
  if (!all || !part) return "0%";
  const p = (100 * part) / all;
  if (part === all) return "100%";
  return p < 0.1 ? "< 0.1%" : p > 99.9 ? "> 99.9%" : `${p.toFixed(1)}%`;
}

export const dayName = (iso: string, long = false) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString("en-US", { day: "numeric", month: "short", ...(long ? { weekday: "short", year: "numeric" } : {}) });

const NOTE: Record<CostKind, string> = {
  reported: "billed",
  own: "your price",
  list: "public price",
  plan: "in your plan",
  local: "your computer",
  unknown: "public price",
};

/** A cost and where it comes from. An unknown one says so: it is never $0.00. */
export function costOf({ kind, cost, tokens, priced_tokens }: UsageSums): { text: string; note: string; known: boolean } {
  if (cost !== null) return { text: money(cost), note: priced_tokens < tokens ? `for ${share(priced_tokens, tokens)} of the tokens` : NOTE[kind], known: true };
  if (kind === "local") return { text: "no bill", note: NOTE.local, known: false };
  if (kind === "plan") return { text: "in your plan", note: "price unknown", known: false };
  return { text: "unknown", note: kind === "own" ? "in another currency" : "no price known", known: false };
}

/** Lycosa's own count of a text, where the model's program gave none (ADR-066). */
export const estimated = ({ estimated_tokens, tokens }: UsageSums) => (!estimated_tokens ? null : estimated_tokens < tokens ? "partly estimated" : "estimated");
