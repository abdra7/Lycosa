// What stands around an answer: what the model thought before it, and what it cost (ADR-088).

import type { CostKind } from "../api/types";
import { Answer } from "./Answer";
import { Icon } from "./icons";

export interface Thought { text: string; seconds?: number | null }

/** Closed at first. How long it thought no provider says: the time is the whole answer's. */
export function Thinking({ thought }: { thought: Thought }) {
  return <details className="thinking">
    <summary title={thought.seconds ? `The whole answer took ${duration(thought.seconds)}` : undefined}><Icon name="sparkle" size={15} />Thinking<Icon name="chevron" size={13} /></summary>
    <Answer className="thinking-text" text={thought.text} />
  </details>;
}

const duration = (seconds: number) => {
  const all = Math.max(1, Math.round(seconds));
  return all < 60 ? `${all} second${all === 1 ? "" : "s"}` : `${Math.floor(all / 60)} min ${all % 60} s`;
};

/** As `app/llm/spent.py` gives it. */
export interface Spent { model: string; prompt_tokens: number | null; completion_tokens: number | null; estimated: boolean; kind: CostKind; cost: number | null }

const number = (n: number) => n.toLocaleString("en-US");
const dollars = (n: number) => (n > 0 && n < 0.001 ? "less than $0.001" : n.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: n < 1 ? 3 : 2 }));

/** A cost that isn't known is unknown, never $0.00, and a public price is no bill (ADR-079). */
export function costIn({ kind, cost }: Pick<Spent, "kind" | "cost">): string {
  if (kind === "plan") return "in your plan";
  if (kind === "local") return "no bill, it ran on your own computer";
  if (kind === "unknown" || cost === null) return "cost unknown";
  return kind === "reported" ? `${dollars(cost)}, billed by the provider` : kind === "own" ? `${dollars(cost)} at your own price` : `about ${dollars(cost)} at the public price`;
}

/** Model, tokens and cost of an answer. `on`: the computer that the model ran on. */
export function CostLine({ spent, on }: { spent: Spent; on?: string | null }) {
  const { prompt_tokens: asked, completion_tokens: answered, estimated } = spent;
  const tokens = [asked !== null && `${number(asked)} tokens in`, answered !== null && (asked === null ? `${number(answered)} tokens out` : `${number(answered)} out`)].filter(Boolean).join(", ");
  return <p className="answer-cost">{[`${spent.model}${on ? ` on ${on}` : ""}`, tokens && `${estimated ? "about " : ""}${tokens}`, costIn(spent)].filter(Boolean).join(" · ")}</p>;
}
