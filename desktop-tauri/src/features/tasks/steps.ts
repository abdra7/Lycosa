// What an agent did between two things that it said, put together: first the calls with their
// results, then those of one kind beside each other. `Activity` draws it.

import type { AgentEvent } from "../../api/types";

export type State = "done" | "running" | "failed" | "refused" | "cut";

/** Steps of one kind, one after the other: "Read 3 files". */
export interface Step {
  key: number;
  icon: string;
  title: string;
  state: State;
  seconds: number | null;
  events: AgentEvent[];
  /** What Undo takes back, when that is one change. */
  checkpoint: string | null;
}
/** A single event that stands in the chat by itself, or what was done between them. */
export type Part = { kind: "event"; event: AgentEvent } | { kind: "steps"; events: AgentEvent[]; /** Seconds before it. */ from: number };

interface Kind { icon: string; now: string; /** When it didn't work; else what it was doing. */ bad?: string; did: (n: number) => string; /** Null: the sum doesn't say it. */ sum?: null }
const a = (n: number, one: string, many = `${one}s`) => (n === 1 ? `a ${one}` : `${n} ${many}`);
const times = (n: number) => (n === 1 ? "" : ` ${n} times`);
const KINDS = {
  thought: { icon: "sparkle", now: "Thinking", did: () => "thought", sum: null },
  read: { icon: "file", now: "Reading a file", did: (n) => `read ${a(n, "file")}` },
  look: { icon: "folder", now: "Looking into a folder", did: (n) => `looked into ${a(n, "folder")}` },
  find: { icon: "search", now: "Searching the files", did: (n) => `searched the files${times(n)}` },
  git: { icon: "branch", now: "Asking Git", did: (n) => `asked Git${times(n)}` },
  create: { icon: "pen", now: "Creating a file", did: (n) => `created ${a(n, "file")}` },
  edit: { icon: "pen", now: "Editing a file", did: (n) => `edited ${a(n, "file")}` },
  move: { icon: "arrow", now: "Moving a file", did: (n) => `moved ${a(n, "file")}` },
  copy: { icon: "copy", now: "Copying a file", did: (n) => `copied ${a(n, "file")}` },
  remove: { icon: "delete", now: "Deleting", did: (n) => `deleted ${a(n, "file or folder", "files and folders")}` },
  folder: { icon: "folder", now: "Making a folder", did: (n) => `made ${a(n, "folder")}` },
  command: { icon: "terminal", now: "Running a command", bad: "A command failed", did: (n) => `ran ${a(n, "command")}` },
  output: { icon: "terminal", now: "Looking at a command", did: () => "looked at a command", sum: null },
  web: { icon: "search", now: "Searching the web", did: (n) => `searched the web${times(n)}` },
  page: { icon: "globe", now: "Opening a web page", did: (n) => `opened ${a(n, "web page")}` },
  browser: { icon: "globe", now: "Using the browser", did: (n) => `used the browser${times(n)}` },
  tool: { icon: "wrench", now: "Using a tool", did: (n) => `used ${a(n, "tool")}` },
  program: { icon: "computer", now: "Opening a program", did: (n) => `opened ${a(n, "program")}` },
  window: { icon: "computer", now: "Using a window", did: (n) => `used ${a(n, "window")}` },
  sound: { icon: "sound", now: "Changing the sound", did: () => "changed the sound" },
  screen: { icon: "view", now: "Looking at the screen", did: (n) => `looked at the screen${times(n)}` },
  hand: { icon: "cursor", now: "Clicking and typing", did: (n) => `clicked or typed${times(n)}` },
  lycosa: { icon: "sparkle", now: "Working in Lycosa", did: () => "worked in Lycosa" },
  knowledge: { icon: "knowledge", now: "Looking in Knowledge", did: (n) => `used ${a(n, "document")}` },
  note: { icon: "info", now: "", did: () => "", sum: null },
} satisfies Record<string, Kind>;
type KindName = keyof typeof KINDS;
const kindOf = (name: KindName): Kind => KINDS[name];

const TOOLS: Record<string, KindName> = {
  read_file: "read", read_document: "read", list_directory: "look", search_files: "find", search_content: "find", git_status: "git", git_diff: "git",
  create_file: "create", edit_file: "edit", edit_files: "edit", move_file: "move", copy_file: "copy", delete_file: "remove", delete_directory: "remove", create_directory: "folder",
  run_command: "command", read_command_output: "output", stop_command: "output",
  open_program: "program", open_website: "page", list_windows: "window", use_window: "window", set_sound: "sound", media_key: "sound", look_at_screen: "screen",
  click_screen: "hand", type_text: "hand", press_keys: "hand", scroll_screen: "hand",
  open_in_lycosa: "lycosa", press_in_lycosa: "lycosa", type_in_lycosa: "lycosa", create_in_lycosa: "lycosa", write_to: "lycosa", add_to_knowledge: "lycosa", prepare_bot: "lycosa", propose_workflow: "lycosa", end_talk: "lycosa",
  mcp__lycosa_web__web_search: "web", mcp__lycosa_web__web_fetch: "page", browser_open: "page",
};
/** What a tool does now, in two or three words. */
export const doingNow = (tool: string) => kindOf(ofTool(tool)).now;
const ofTool = (tool: unknown): KindName => TOOLS[String(tool)] ?? (String(tool).startsWith("browser_") ? "browser" : "tool");

const at = (e: AgentEvent) => Date.parse(e.created_at) / 1000;
const text = (value: unknown) => (typeof value === "string" ? value : "");
const capital = (words: string) => words.charAt(0).toUpperCase() + words.slice(1);

/** One call with everything about it, or one thing that isn't a call. */
interface Deed { kind: KindName; state: State; events: AgentEvent[]; seconds: number | null; /** Files, commands, pages: what is counted. */ things: string[]; why?: string }

/** Nothing to see: what is shown elsewhere, or only says that the turn is over. */
const SILENT = ["finish", "plan", "answer", "proposal", "talk", "talk_over"];
const ALONE = ["user", "assistant", "question", "error", "stopped", "downgraded"];
const needsEyes = (e: AgentEvent) => e.kind === "worktree" && (e.payload["action"] === "not_saved" || (Array.isArray(e.payload["conflicts"]) && e.payload["conflicts"].length > 0));

/** The timeline in parts: answers, questions, open cards and faults stand by themselves, and
 * everything between two of them is one part. */
export function partsOf(events: readonly AgentEvent[], decided: ReadonlySet<string>): Part[] {
  const parts: Part[] = [];
  let before: AgentEvent | null = null;
  for (const e of events) {
    if (SILENT.includes(e.kind)) { before = e; continue; }
    const last = parts[parts.length - 1];
    if (ALONE.includes(e.kind) || needsEyes(e) || (e.kind === "approval_requested" && !decided.has(String(e.payload["approval_id"])))) parts.push({ kind: "event", event: e });
    else if (last?.kind === "steps") last.events.push(e);
    else parts.push({ kind: "steps", events: [e], from: at(before ?? e) });
    before = e;
  }
  return parts;
}

/** `live`: the agent works on it now. */
function deedsOf(events: readonly AgentEvent[], from: number, live: boolean): Deed[] {
  const deeds: Deed[] = [];
  const calls = new Map<string, Deed>();
  const begun = (e: AgentEvent): Deed => {
    const id = text(e.payload["call_id"]);
    // a result without a number belongs to the last call of its tool that has none yet
    const open = id ? calls.get(id) : e.kind === "tool_call" ? undefined : deeds.findLast((d) => d.state === "cut" && d.events.some((x) => x.payload["tool"] === e.payload["tool"]));
    if (open) return open;
    const deed: Deed = { kind: ofTool(e.payload["tool"]), state: "cut", events: [], seconds: null, things: [] };
    deeds.push(deed);
    if (id) calls.set(id, deed);
    return deed;
  };
  let last = from;
  for (const e of events) {
    const p = e.payload;
    switch (e.kind) {
      case "approval_requested": case "approval_decided": case "tool_call": case "tool_result": {
        const deed = begun(e);
        deed.events.push(e);
        if (e.kind === "approval_decided" && !["approve", "approved"].includes(text(p["decision"]))) deed.state = "refused";
        if (e.kind !== "tool_result") break;
        const begin = deed.events.find((x) => x.kind === "tool_call");
        const command = (p["command"] ?? {}) as Record<string, unknown>;
        const exit = command["exit_code"];
        const wrong = p["status"] !== "succeeded" ? text(p["error"]) || text(p["status"]) : typeof exit === "number" && exit !== 0 ? `exit ${exit}` : command["timed_out"] ? "it took too long" : null;
        deed.state = wrong === null ? "done" : "failed";
        if (wrong) deed.why = wrong.split("\n", 1)[0]!;
        if (begin) deed.seconds = at(e) - at(begin);
        deed.things = thingsOf(deed, p, begin?.payload);
        break;
      }
      case "thinking":
        deeds.push({ kind: "thought", state: "done", events: [e], seconds: typeof p["seconds"] === "number" ? p["seconds"] : at(e) - last, things: [] });
        break;
      case "tool_denied":
        deeds.push({ kind: ofTool(p["tool"]), state: "failed", events: [e], seconds: null, things: [], why: `blocked, ${text(p["reason"])}` });
        break;
      case "knowledge": {
        const sources = Array.isArray(p["sources"]) ? (p["sources"] as Record<string, unknown>[]) : [];
        deeds.push({ kind: sources.length ? "knowledge" : "note", state: "done", events: [e], seconds: null, things: [...new Set(sources.map((x) => `${String(x["collection"])}/${String(x["file"])}`))] });
        break;
      }
      default:
        deeds.push({ kind: "note", state: "done", events: [e], seconds: null, things: [] });
    }
    last = at(e);
  }
  const open = live ? deeds.filter((d) => d.state === "cut") : [];
  open.forEach((d) => { d.state = "running"; });
  return deeds;
}

function thingsOf(deed: Deed, result: Record<string, unknown>, call: Record<string, unknown> | undefined): string[] {
  const args = (call?.["arguments"] ?? {}) as Record<string, unknown>;
  const changed = (result["affected_paths"] as { path: string }[] | undefined) ?? [];
  if (["create", "edit", "remove", "folder"].includes(deed.kind) && changed.length) return changed.map((c) => c.path);
  const one = deed.kind === "read" ? args["path"] : deed.kind === "page" ? args["url"] : null;
  return [text(one) || `call ${deed.events[0]!.seq}`]; // each one counts
}

const count = (deeds: readonly Deed[]) => Math.max(1, new Set(deeds.flatMap((d) => d.things)).size);

function titleOf(deeds: readonly Deed[]): string {
  const { kind, state, why, events } = deeds[0]!;
  const { now, bad, did } = kindOf(kind);
  if (kind === "note") return "";
  if (state === "running") return now;
  if (state === "failed") return `${bad ?? `${now} failed`}${why ? `: ${why.length > 90 ? `${why.slice(0, 90)}…` : why}` : ""}`;
  if (state === "refused") return `${now}: you said no`;
  if (state === "cut") return `${now}: stopped`;
  return capital(did(count(deeds))) + (events[0]!.payload["by"] === "user" ? ", by you" : "");
}

const checkpointOf = (deeds: readonly Deed[]) => {
  const all = deeds.flatMap((d) => d.events).map((e) => text(e.payload["checkpoint_id"])).filter(Boolean);
  return all.length === 1 ? all[0]! : null;
};

/** The rows of a part. */
export function stepsOf(events: readonly AgentEvent[], from: number, live: boolean): Step[] {
  const groups: Deed[][] = [];
  for (const deed of deedsOf(events, from, live)) {
    const last = groups[groups.length - 1];
    const same = last && deed.state === "done" && last[0]!.state === "done" && deed.kind === last[0]!.kind && deed.kind !== "note" && deed.events[0]!.payload["by"] === last[0]!.events[0]!.payload["by"];
    if (same) last.push(deed); else groups.push([deed]);
  }
  return groups.map((g) => {
    const seconds = g.map((d) => d.seconds).filter((x): x is number => x !== null);
    return { key: g[0]!.events[0]!.seq, icon: kindOf(g[0]!.kind).icon, title: titleOf(g), state: g[0]!.state, seconds: seconds.length ? seconds.reduce((x, y) => x + y, 0) : null, events: g.flatMap((d) => d.events), checkpoint: checkpointOf(g) };
  });
}

/** A part in one line: "Read 7 files, edited 2 files, ran 10 commands". Empty: only notes. */
export function sumOf(events: readonly AgentEvent[], from: number): { text: string; failed: number } {
  const deeds = deedsOf(events, from, false);
  const done = new Map<KindName, Deed[]>();
  for (const d of deeds) if (d.state === "done" || (d.state === "failed" && d.kind === "command")) done.set(d.kind, [...(done.get(d.kind) ?? []), d]);
  const words = [...done].filter(([kind]) => kindOf(kind).sum !== null).map(([kind, all]) => kindOf(kind).did(count(all)));
  const refused = deeds.filter((d) => d.state === "refused").length;
  if (refused) words.push(`you said no${times(refused)}`);
  const rest = deeds.some((d) => d.state === "failed") ? "tried something" : deeds.some((d) => d.state === "cut") ? "was stopped" : deeds.some((d) => d.kind === "thought") ? "thought" : "";
  return { text: capital(words.join(", ") || rest), failed: deeds.filter((d) => d.state === "failed").length };
}

/** How long it works on this part, without the time that it waited for the user. */
export function sinceOf(events: readonly AgentEvent[], from: number, now: number): number {
  const asked = new Map(events.filter((e) => e.kind === "approval_requested").map((e) => [String(e.payload["approval_id"]), at(e)]));
  const waited = events.filter((e) => e.kind === "approval_decided").reduce((sum, e) => sum + Math.max(0, at(e) - (asked.get(String(e.payload["approval_id"])) ?? at(e))), 0);
  return Math.max(0, now - from - waited);
}

/** 9s, 1m 20s, 2h 5m. */
export function duration(seconds: number): string {
  const all = Math.max(0, Math.round(seconds));
  if (all < 60) return `${all}s`;
  const minutes = Math.floor(all / 60);
  return minutes < 60 ? `${minutes}m ${all % 60}s` : `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}
