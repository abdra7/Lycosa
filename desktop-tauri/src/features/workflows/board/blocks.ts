// What the blocks of a workflow are called, and what they do in a few words
// (ADR-062). The controller checks the same things before it saves one.

import type { BlockConfig, BlockState, BlockType, IfTest, Rhythm, WorkflowAgent } from "../../../api/agentWorkflows";
import { localTime } from "../../../api/format";

export const BLOCKS: Record<BlockType, { label: string; icon: string; help: string }> = {
  if: { label: "If", icon: "branch", help: "Looks at the answer before it and goes one of two ways." },
  http: { label: "HTTP request", icon: "globe", help: "Calls a web address and gives its answer to the next card." },
  schedule: { label: "Schedule", icon: "clock", help: "Starts the workflow by itself, at the times you choose." },
  webhook: { label: "Webhook", icon: "inbox", help: "Starts the workflow when another app calls its address." },
};
export const BLOCK_TYPES = Object.keys(BLOCKS) as BlockType[];

export const TESTS: Record<IfTest, string> = {
  contains: "contains", not_contains: "does not contain", equals: "is exactly", not_equals: "is not",
  empty: "is empty", not_empty: "is not empty", greater: "is a number more than", less: "is a number less than",
};
export const needsValue = (test: IfTest) => test !== "empty" && test !== "not_empty";

/** Sunday first; the number is the controller's, 0 for Monday. */
export const DAYS: { value: number; short: string; name: string }[] = [
  [6, "Sunday"], [0, "Monday"], [1, "Tuesday"], [2, "Wednesday"], [3, "Thursday"], [4, "Friday"], [5, "Saturday"],
].map(([value, name]) => ({ value: value as number, name: name as string, short: (name as string).slice(0, 3) }));

export function newBlock(type: BlockType): BlockConfig {
  switch (type) {
    case "if": return { type, field: "", test: "contains", value: "" };
    case "http": return { type, method: "GET", url: "", headers: [], body: "" };
    case "schedule": return { type, text: "", every_minutes: null, at: "09:00", days: [0, 1, 2, 3, 4, 5, 6], enabled: true };
    case "webhook": return { type, text: "", enabled: true };
  }
}

/** Why it can't be saved yet, or null. */
export function blockProblem(block: BlockConfig): string | null {
  switch (block.type) {
    case "if":
      if (block.test === "greater" || block.test === "less") return block.value.trim() && Number.isFinite(Number(block.value)) ? null : "Enter a number to compare with.";
      return needsValue(block.test) && !block.value.trim() ? "Enter the text to look for." : null;
    case "http": {
      if (!/^https?:\/\/[^\s/?#{}@\\]+/i.test(block.url.trim())) return "Enter an address that starts with http:// or https://.";
      const wrong = block.headers.find((h) => !/^[\w!#$%&'*+.^`|~-]+$/.test(h.name));
      if (wrong) return wrong.name ? `"${wrong.name}" is not the name of a header.` : "Enter the name of the header, or remove it.";
      const empty = block.headers.find((h) => h.value === "");
      return empty ? `Enter the value of the header ${empty.name}.` : null;
    }
    case "schedule":
      return block.text.trim() ? rhythmProblem(block) : "Write what the agents should do.";
    case "webhook":
      return block.text.trim() ? null : "Write what the agents should do.";
  }
}

export function rhythmProblem({ every_minutes: every, at, days }: Rhythm): string | null {
  if (every !== null) return every >= 5 && every <= 10_080 ? null : "Choose from 5 minutes to 7 days.";
  return !at ? "Choose a time." : days.length ? null : "Choose at least one day.";
}

export function rhythmText({ every_minutes: every, at, days }: Rhythm): string {
  if (every !== null) {
    const { count, unit } = inUnits(every);
    return count === 1 ? `Every ${unit.slice(0, -1)}` : `Every ${count} ${unit}`;
  }
  return `${days.length === 7 ? "Every day" : DAYS.filter((d) => days.includes(d.value)).map((d) => d.short).join(", ")} at ${at}`;
}

export function inUnits(minutes: number): { count: number; unit: "minutes" | "hours" | "days" } {
  if (minutes && minutes % 1440 === 0) return { count: minutes / 1440, unit: "days" };
  return minutes && minutes % 60 === 0 ? { count: minutes / 60, unit: "hours" } : { count: minutes, unit: "minutes" };
}

/** What the card says about itself. */
export function blockSummary(block: BlockConfig): string {
  switch (block.type) {
    case "if": return `${block.field.trim() || "The answer"} ${block.test === "greater" ? `is more than ${block.value.trim()}` : block.test === "less" ? `is less than ${block.value.trim()}` : TESTS[block.test] + (needsValue(block.test) ? ` "${block.value.trim()}"` : "")}`;
    case "http": return `${block.method} ${block.url}`;
    case "schedule": return rhythmText(block);
    case "webhook": return block.text;
  }
}

const short = (iso: string) => localTime(iso).slice(0, 16);
/** What it did last, or does next, in one line. */
export function blockNews(block: BlockState): string {
  if (block.next_run_at) return `Next: ${short(block.next_run_at)}`;
  const last = block.result;
  if (block.type === "schedule") return "Switched off";
  if (!last) return block.type === "webhook" ? "Not called yet" : "Not used yet";
  if (block.type === "webhook") return `Last call: ${short(last.at)}`;
  if (last.status !== "succeeded") return `Failed: ${short(last.at)}`;
  return block.type === "if" ? `Last time: ${last.output === "yes" ? "Yes" : "No"}` : `Last answer: ${short(last.at)}`;
}

/** What the schedule or webhook at the start asks for: a run by hand begins with it. */
export const triggerText = (cards: (WorkflowAgent | undefined)[]) => cards.flatMap((c) => (c?.block && "text" in c.block.config ? [c.block.config.text] : []))[0] ?? "";
