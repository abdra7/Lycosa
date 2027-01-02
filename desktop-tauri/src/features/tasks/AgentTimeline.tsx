import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { agentIsBusy, type CliSession } from "../../api/cli";
import { credentialProblem } from "../../api/errors";
import { displayPath } from "../../api/format";
import type { AgentBackgroundCommand, AgentEvent } from "../../api/types";
import { attachmentsOf } from "../../api/attachments";
import { Answer } from "../../components/Answer";
import { CostLine, Thinking, type Spent, type Thought } from "../../components/AnswerExtras";
import { OwnMessage } from "../../components/message/OwnMessage";
import { Icon } from "../../components/icons";
import { Button } from "../../components/ui";
import { useInView } from "../../state/inView";
import { CredentialAction } from "../llm/UpdateKey";
import { Question } from "./AgentAsks";
import { PagePicture, PlacePicture, type Mouse, type Place } from "./Pictures";
import { BROWSER_TOOLS, browserStep, fieldsOf, inWords, ruleName } from "./browserWords";

export const AGENT_MODES = [
  { value: "chat", label: "Chat", help: "No tools; plain answers through the selected route." },
  { value: "plan", label: "Plan", help: "Reads and searches files; changes nothing." },
  { value: "agent", label: "Agent", help: "Every change asks for your approval." },
  { value: "autonomous", label: "Autonomous", help: "Changes run directly; deletes and overwrites still ask." },
] as const;

/** The agent's timeline for a CLI session (Sprint 17 §13). Polls while the
 * agent works or waits for you; otherwise refreshes when its status changes, or there is more of it.
 * The controller takes 120 requests a minute from this computer, so a page shows
 * one timeline at a time (F-19). */
export function useAgentEvents(session: CliSession) {
  const id = session.agent?.session_id;
  const busy = agentIsBusy(session);
  const queries = useQueryClient();
  const events = useQuery({
    queryKey: ["agent", "events", id],
    queryFn: () => api.agentEvents(id!, queries.getQueryData<AgentEvent[]>(["agent", "events", id])),
    enabled: !!id,
    // while it waits for the user, nothing new comes before his answer (F-38)
    refetchInterval: busy ? (session.agent?.status === "awaiting_approval" ? 4000 : 1000) : false,
  });
  const { refetch } = events;
  // a message that waited can begin and end between two looks at the page: idle, and idle again
  const state = busy ? session.agent?.status : `${session.agent?.status} ${session.agent?.events}`;
  useEffect(() => { if (id) void refetch(); }, [id, state, refetch]);
  return events;
}

/** The timeline is asked more often than the page: when it shows an end or a
 * question, the page's state follows at once. */
export function useTurn(session: CliSession, events: AgentEvent[] | undefined, refresh: () => unknown) {
  const latest = events?.[events.length - 1];
  const turned = !!latest && ["finish", "stopped", "error", "approval_requested", "question"].includes(latest.kind) && session.agent?.status === "running" ? latest.seq : null;
  useEffect(() => { if (turned !== null) void refresh(); }, [turned, refresh]);
}

/** What the model thought right before an answer belongs to that answer. */
export function withThoughts(events: AgentEvent[] | undefined): AgentEvent[] {
  const all = events ?? [];
  return all.flatMap((e, i) =>
    e.kind === "thinking" && all[i + 1]?.kind === "assistant" ? []
      : e.kind === "assistant" && all[i - 1]?.kind === "thinking" ? [{ ...e, payload: { ...e.payload, thinking: all[i - 1]!.payload } }] : [e]);
}

/** What stands around an answer of an agent: its thoughts before it, its cost below it. */
export function Around({ payload: p, children }: { payload: Record<string, unknown>; children?: ReactNode }) {
  return <>
    {!!p["thinking"] && <Thinking thought={p["thinking"] as Thought} />}
    {children}
    {!!p["spent"] && <CostLine spent={p["spent"] as Spent} />}
  </>;
}
export const AgentAnswer = ({ event, className }: { event: AgentEvent; className: string }) => <Around payload={event.payload}><Answer className={className} text={String(event.payload["text"])} /></Around>;

const idsIn = (events: AgentEvent[] | undefined, kind: string, field: string) => new Set((events ?? []).filter((e) => e.kind === kind).map((e) => String(e.payload[field])));
export const decidedIn = (events: AgentEvent[] | undefined) => idsIn(events, "approval_decided", "approval_id");

/** Checkpoints already undone: their Undo button goes away. */
export const undoneIn = (events: AgentEvent[] | undefined) => idsIn(events, "rollback", "checkpoint_id");

const PREVIEW_LINES = 20;
const SHELL_NAMES: Record<string, string> = { bash: "Git Bash", sh: "sh", powershell: "PowerShell" };
const shellName = (shell: unknown) => SHELL_NAMES[String(shell)] ?? "the shell";

export type Decide = (approvalId: string, decision: "approve" | "reject", extra?: { remember?: boolean; feedback?: string }) => void;

/** Background commands the session started, with Stop (ADR-049). */
export function useBackgroundCommands(session: CliSession, events: AgentEvent[] | undefined) {
  const id = session.agent?.session_id;
  const started = useMemo(() => (events ?? []).some((e) => e.kind === "tool_result" && typeof (e.payload["command"] as Record<string, unknown> | undefined)?.["task_id"] === "string"), [events]);
  return useQuery({
    queryKey: ["agent", "commands", id],
    queryFn: () => api.agentBackgroundCommands(id!),
    enabled: !!id && started,
    refetchInterval: (query) => (query.state.data ?? []).some((c) => c.status === "running") ? 3000 : false,
  });
}

/** A command's output: the last part, collapsed to 20 lines. */
function CommandOutput({ text }: { text: string }) {
  const [all, setAll] = useState(false);
  const lines = text.replace(/\n$/, "").split("\n");
  if (!text) return null;
  const shown = all ? lines : lines.slice(0, PREVIEW_LINES);
  return <div className="cli-command-output">
    <pre>{shown.join("\n")}</pre>
    {lines.length > PREVIEW_LINES && <Button variant="text" onClick={() => setAll(!all)}>{all ? "Show less" : `Show all ${lines.length} lines`}</Button>}
  </div>;
}

function CommandResult({ p }: { p: Record<string, unknown> }) {
  const c = (p["command"] ?? {}) as Record<string, unknown>;
  const ok = p["status"] === "succeeded";
  if (!ok) return <p className="cli-agent-result small" style={{ color: "var(--error-text)" }}><Icon name="warning" size={12} /> {String(p["tool"])}: {String(p["error"] ?? p["status"])}</p>;
  const exit = c["exit_code"];
  const notes: string[] = [];
  if (c["timed_out"]) notes.push("timed out; stopped");
  if (c["cancelled"]) notes.push("stopped");
  if (c["cwd_reset"]) notes.push("left the folder; back at its root");
  if (typeof c["task_id"] === "string" && p["tool"] === "run_command") notes.push("running in the background");
  return <div className="cli-agent-result small">
    {typeof exit === "number" && <span className={`cli-exit ${exit === 0 ? "ok" : "bad"}`}>exit {exit}</span>}
    {p["tool"] !== "run_command" && <span className="muted">{String(p["tool"]).replace(/_/g, " ")}: {String(c["status"] ?? "done")}</span>}
    {notes.length > 0 && <span className="muted"> {notes.join(" · ")}</span>}
    <CommandOutput text={String(c["output"] ?? "")} />
  </div>;
}

/** Yes, yes for the next times too when that is allowed, or no with a reason. */
export function Decision({ p, open, disabled, unseen, onDecide }: { p: Record<string, unknown>; open: boolean; disabled: boolean; /** what the question is about isn't on the page */ unseen?: boolean; onDecide: Decide }) {
  const [noting, setNoting] = useState(false);
  const [note, setNote] = useState("");
  const suggestions = (p["suggestions"] as string[] | undefined) ?? [];
  const id = String(p["approval_id"]);
  return <>
    {open && !noting && <div className="row wrap">
      <Button disabled={disabled || unseen} onClick={() => onDecide(id, "approve")}>Yes</Button>
      {suggestions.length > 0 && <Button variant="outlined" disabled={disabled} onClick={() => onDecide(id, "approve", { remember: true })}>Yes, and don't ask again for {suggestions.map(ruleName).join(", ")}</Button>}
      <Button variant="outlined" disabled={disabled} onClick={() => setNoting(true)}>No…</Button>
    </div>}
    {open && noting && <form className="stack-8" onSubmit={(e) => { e.preventDefault(); onDecide(id, "reject", note.trim() ? { feedback: note.trim() } : {}); }}>
      <textarea aria-label="Tell the agent what to do differently" placeholder="Tell the agent what to do differently (optional)" value={note} maxLength={2000} rows={2} onChange={(e) => setNote(e.target.value)} />
      <div className="row"><Button type="submit" disabled={disabled}>Send</Button><Button variant="text" onClick={() => setNoting(false)}>Cancel</Button></div>
    </form>}
  </>;
}

const isBrowser = (p: Record<string, unknown>) => p["risk"] === "browser" || p["risk"] === "point";

/** What a change to files does, in words. The rest of a call is shown as it is: a yes is for
 * exactly this action. */
export const CHANGES: Record<string, string> = {
  create_file: "Create this file?",
  edit_file: "Change this file?",
  edit_files: "Change these files?",
  create_directory: "Make this folder?",
  move_file: "Move this file?",
  copy_file: "Copy this file?",
  delete_file: "Delete this file?",
  delete_directory: "Delete this folder?",
};

/** On the computer itself and in Lycosa, for the voice assistant. */
const DEEDS: Record<string, string> = {
  open_program: "Open this program?", open_website: "Open this address in your browser?", use_window: "Do this with a window?", set_sound: "Change the sound?",
  media_key: "Press this media key?", click_screen: "Click this on your screen?", type_text: "Type this in the window in front?", press_keys: "Press these keys?",
  scroll_screen: "Scroll there?", create_in_lycosa: "Create this in Lycosa?", press_in_lycosa: "Press this button in Lycosa?", add_to_knowledge: "Add this to Knowledge?",
};

/** What a file tool wants to do, with all that it would write. */
function FileChange({ p, folder }: { p: Record<string, unknown>; folder: string }) {
  const { path, overwrite, ...rest } = (p["arguments"] ?? {}) as Record<string, unknown>;
  const edits = editsOf(rest);
  const paths = edits ? [...new Set(edits.map((e) => String(e["path"])))] : path === undefined ? [] : [String(path)];
  return <>
    <p><Icon name="shield" size={16} /> <strong>{overwrite ? "Write over this file?" : CHANGES[String(p["tool"])]}</strong></p>
    {paths.length > 0 && <pre className="cli-command">{paths.map(displayPath).join("\n")}</pre>}
    {Object.keys(rest).length > 0 && <Arguments args={rest} />}
    <p className="small muted">in {displayPath(folder)}. Undo can take it back.</p>
  </>;
}

/** All that one yes covers: the whole command; the website with the button or the fields in the
 * page's own words, and every text that it wants to write (ADR-075); or each value of another
 * tool. The chat and the small card (ADR-093) show the same. With the agent's `folder` a
 * change to files is said in words. */
export function Asked({ p, folder, computer }: { p: Record<string, unknown>; folder?: string; computer?: string | null }) {
  const args = (p["arguments"] ?? {}) as Record<string, unknown>;
  const tool = String(p["tool"]);
  if (folder && tool in CHANGES) return <FileChange p={p} folder={folder} />;
  if (tool === "run_command") return <>
    <p><Icon name="shield" size={14} /> <strong>Run this command?</strong>{args["run_in_background"] ? <span className="muted"> (in the background)</span> : null}</p>
    <pre className="cli-command">$ {String(args["command"] ?? "")}</pre>
    <p className="small muted">in {folder ? displayPath(folder) : ""}{folder && p["cwd"] && p["cwd"] !== "." ? `, ${String(p["cwd"])}` : folder ? "" : String(p["cwd"] ?? ".")}{computer ? ` on ${computer}` : ""} · {shellName(p["shell"])}. Runs with your account's permissions. Not sandboxed. Can't be undone.</p>
  </>;
  const title = DEEDS[tool] ?? CHANGES[tool];
  if (!isBrowser(p)) return <>
    <p><Icon name="shield" size={14} /> <strong>{title ?? `Approve ${toolName(tool)}?`}</strong>{!title && ` (${String(p["risk"])})`}</p>
    <Arguments args={args} />
  </>;
  const site = <strong>{String(args["site"] ?? p["site"] ?? "")}</strong>;
  // in a group of bots nothing is offered to remember: there it asks each time anyway
  const always = Array.isArray(p["suggestions"]) && !p["suggestions"].length;
  return <>
    <p><Icon name="shield" size={14} /> <span>{tool === "browser_open" ? <>Open {site}?</> : tool === "browser_fill" ? <>Fill in these fields on {site}?</> : tool === "browser_download" ? <>Download a file from {site}?</> : <>Click this on {site}?</>}</span></p>
    {tool === "browser_open" ? <pre className="cli-command">{String(args["url"] ?? "")}</pre>
      : tool === "browser_fill" ? <dl className="cli-args small">{fieldsOf(args).map((f, i) => <div key={i}><dt>{f.name}</dt><dd><pre>{f.text || "(empty)"}</pre></dd></div>)}</dl>
      : <pre className="cli-command">{inWords(String(args["what"] ?? ""))}</pre>}
    {tool === "browser_download" && <p className="small muted">It is saved in the agent's folder{args["path"] ? <> as <code>{String(args["path"])}</code></> : null}. Lycosa doesn't open it.</p>}
    {tool === "browser_fill" && <p className="small muted">The website can read a text as soon as it is in a field. The button to send it is a question of its own.</p>}
    {(tool === "browser_click" || tool === "browser_point") && <p className="small muted">Lycosa can't undo what a website does after a click.{always ? " It looks like something that sends, buys, signs up or deletes, so this always asks." : ""}</p>}
  </>;
}

/** One question for a yes, in the chat. */
function Approval({ p, session, open, disabled, onDecide }: { p: Record<string, unknown>; session?: string; open: boolean; disabled: boolean; onDecide: Decide }) {
  const id = String(p["approval_id"]);
  const here = useInView(open ? id : null);
  if (isBrowser(p) && p["place"]) return <div ref={here}><PlaceApproval p={p} site={<strong>{String(((p["arguments"] ?? {}) as Record<string, unknown>)["site"] ?? p["site"] ?? "")}</strong>} session={session} open={open} disabled={disabled} onDecide={onDecide} /></div>;
  const plain = p["tool"] !== "run_command" && !isBrowser(p);
  return <div ref={here} className="cli-approval" role="group" aria-label={p["tool"] === "run_command" ? "Approve command" : `Approve ${toolName(p["tool"])}`}>
    <Asked p={p} />
    {!plain ? <Decision p={p} open={open} disabled={disabled} onDecide={onDecide} /> : open && <div className="row">
      <Button disabled={disabled} onClick={() => onDecide(id, "approve")}>Approve</Button>
      <Button variant="outlined" disabled={disabled} onClick={() => onDecide(id, "reject")}>Reject</Button>
    </div>}
  </div>;
}

/** A click at a place that has no name, such as a point on a map: the user sees it (ADR-082). */
function PlaceApproval({ p, site, session, open, disabled, onDecide }: { p: Record<string, unknown>; site: ReactNode; session?: string; open: boolean; disabled: boolean; onDecide: Decide }) {
  const [unseen, setUnseen] = useState(true);
  const reason = String(((p["arguments"] ?? {}) as Record<string, unknown>)["reason"] ?? "");
  return <div className="cli-approval" role="group" aria-label="Approve click">
    <p><Icon name="shield" size={14} /> <span>Click at this place on {site}?</span></p>
    {session && <PlacePicture session={session} place={p["place"] as Place} onGone={setUnseen} />}
    {reason && <p className="small">The agent says: “{reason}”</p>}
    <p className="small muted">This place has no name, so this is what the page shows there. The ring marks the click. Lycosa can't undo what a website does after a click, so this always asks.</p>
    <Decision p={p} open={open} disabled={disabled} unseen={unseen} onDecide={onDecide} />
  </div>;
}

/** The edits of an `edit_files` call; null for every other call. */
export function editsOf(args: Record<string, unknown>): Record<string, unknown>[] | null {
  const edits = args["edits"];
  return Array.isArray(edits) && edits.length > 0 && edits.every((e) => e && typeof e === "object" && "old_text" in e) ? edits as Record<string, unknown>[] : null;
}

/** A tool call's arguments as a person reads them: short values inline,
 * long text (file content, replacements) as text with real line breaks. */
export function Arguments({ args }: { args: Record<string, unknown> }) {
  const edits = editsOf(args);
  if (edits) return <>{edits.map((edit, i) => <div key={i}><p className="small muted">edit {i + 1} of {edits.length}</p><Arguments args={edit} /></div>)}</>;
  return <dl className="cli-args small">
    {Object.entries(args).map(([key, value]) => {
      if (typeof value === "string" && (value.includes("\n") || value.length > 80)) {
        const lines = value.split("\n");
        const shown = lines.slice(0, PREVIEW_LINES).join("\n");
        return <div key={key}><dt>{key}</dt><dd><pre>{shown}</pre>{lines.length > PREVIEW_LINES && <span className="muted">… {lines.length - PREVIEW_LINES} more lines</span>}</dd></div>;
      }
      return <div key={key}><dt>{key}</dt><dd><code>{typeof value === "string" ? value : JSON.stringify(value)}</code></dd></div>;
    })}
  </dl>;
}

/** Lycosa's own web tools in words, and another MCP server's tool with its server. */
const WEB_TOOLS: Record<string, string> = { mcp__lycosa_web__web_search: "web search", mcp__lycosa_web__web_fetch: "web page" };
export function toolName(tool: unknown): string {
  const id = String(tool);
  const [, server, name] = /^mcp__(.+?)__(.+)$/.exec(id) ?? [];
  return WEB_TOOLS[id] ?? BROWSER_TOOLS[id] ?? (name ? `${name.replaceAll("_", " ")} (${server})` : id);
}

/** What a call works with, in one line: its only value, or each with its name. */
export function callText(args: unknown): string {
  const short = (value: unknown) => {
    const text = typeof value === "string" ? value : JSON.stringify(value);
    const line = text.split("\n", 1)[0]!.slice(0, 120);
    return line === text ? text : `${line}…`;
  };
  const edits = editsOf((args ?? {}) as Record<string, unknown>);
  if (edits) return `${edits.length} edit${edits.length === 1 ? "" : "s"}: ${short([...new Set(edits.map((e) => String(e["path"])))].join(", "))}`;
  const given = Object.entries((args ?? {}) as Record<string, unknown>);
  return given.length === 1 ? short(given[0]![1]) : given.map(([key, value]) => `${key}: ${short(value)}`).join(" · ");
}

/** What the user wrote, as the CLI shows it. */
export const OwnPrompt = ({ text, payload }: { text: string; payload?: Record<string, unknown> | null }) =>
  <OwnMessage className="cli-prompt" text={text} pasted={attachmentsOf(payload)} before={<span aria-hidden="true">›</span>} />;

export function AgentEventRow({ event: e, session, name = "Agent", decided, waiting, answers, undone, disabled, onDecide, onAnswer, onUndo }: {
  event: AgentEvent;
  /** The agent session, for its pictures. */
  session?: string;
  /** The agent's name, beside its mouse. */
  name?: string;
  decided: boolean;
  /** The agent is waiting for its user right now. */
  waiting: boolean;
  /** The user's answers, by question. */
  answers: Map<string, string>;
  undone: boolean;
  disabled: boolean;
  onDecide: Decide;
  onAnswer: (questionId: string, text: string) => void;
  onUndo?: (checkpointId: string) => void;
}) {
  const p = e.payload;
  switch (e.kind) {
    case "user":
      return <OwnPrompt text={String(p["text"])} payload={p} />;
    case "assistant":
      return <AgentAnswer className="cli-output" event={e} />;
    case "thinking":
      return <Thinking thought={p as unknown as Thought} />;
    case "tool_mode":
    case "blind": // the model takes no pictures (ADR-080)
      return <p className="cli-agent-note small muted"><Icon name="info" size={12} /> {String(p["message"])}</p>;
    case "tool_repair":
      return <p className="cli-agent-note small muted">The model's tool call was not valid ({String(p["reason"])}); asked it to fix it. Nothing ran.</p>;
    case "tool_call":
      if (p["tool"] === "run_command") {
        const args = (p["arguments"] ?? {}) as Record<string, unknown>;
        return <>{p["by"] === "user" && <p className="cli-agent-note small muted"><Icon name="terminal" size={12} /> You ran a command</p>}<pre className="cli-command small">$ {String(args["command"] ?? "")}</pre></>;
      }
      return <p className="cli-agent-call small"><Icon name="play" size={12} /> {toolName(p["tool"])} <code>{browserStep(p["tool"], (p["arguments"] ?? {}) as Record<string, unknown>) ?? callText(p["arguments"])}</code></p>;
    case "tool_result": {
      if (p["command"] || ["run_command", "read_command_output", "stop_command"].includes(String(p["tool"]))) return <CommandResult p={p} />;
      const paths = (p["affected_paths"] as { path: string; change: string }[] | undefined) ?? [];
      const ok = p["status"] === "succeeded";
      const line = <p className="cli-agent-result small" style={{ color: ok ? "var(--success-text)" : "var(--error-text)" }}>
        <Icon name={ok ? "check" : "warning"} size={12} /> {toolName(p["tool"])}: {!ok ? String(p["error"] ?? p["status"]) : p["engine"] ? `results from ${String(p["engine"])}` : p["picture"] ? String(p["picture"]) : "done"}
        {paths.length > 0 && <span className="muted"> · {paths.map((x) => `${x.change} ${x.path}`).join(", ")}</span>}
        {ok && typeof p["checkpoint_id"] === "string" && onUndo && !undone && <Button variant="text" onClick={() => onUndo(String(p["checkpoint_id"]))}>Undo</Button>}
      </p>;
      return session && p["picture_id"] ? <>{line}<PagePicture session={session} id={String(p["picture_id"])} line={String(p["picture"])} mouse={p["mouse"] as Mouse | undefined} name={name} /></> : line;
    }
    case "approval_requested":
      return <Approval p={p} session={session} open={!decided && waiting} disabled={disabled} onDecide={onDecide} />;
    case "question":
      return <Question p={p} answer={answers.get(String(p["question_id"]))} open={waiting} disabled={disabled} onAnswer={onAnswer} />;
    case "approval_decided": {
      const saved = (p["saved_rules"] as string[] | undefined) ?? [];
      return <p className="small muted">Decision: {String(p["decision"])}{saved.length ? ` · won't ask again for ${saved.map(ruleName).join(", ")}` : ""}{p["feedback"] ? ` · “${String(p["feedback"])}”` : ""}</p>;
    }
    case "command_stopped":
      return <p className="small muted">Stopped a background command.</p>;
    case "tool_denied":
      return <p className="small muted">Blocked {toolName(p["tool"])} ({String(p["reason"])})</p>;
    case "rollback": {
      const outcome = (p["outcome"] ?? {}) as { restored?: string[]; removed?: string[]; conflicts?: string[] };
      return <p className="small muted">Undone: restored {outcome.restored?.length ?? 0}, removed {outcome.removed?.length ?? 0}{outcome.conflicts?.length ? `, kept your later edits in ${outcome.conflicts.join(", ")}` : ""}</p>;
    }
    case "downgraded":
      return <p className="small muted">This session is now in Chat mode.</p>;
    case "error": {
      const problem = credentialProblem(p["account_id"], p["fix"]);
      return <><p className="error-text">{String(p["message"])}</p>{problem && <CredentialAction problem={problem} />}</>;
    }
    case "stopped":
      return <p className="small muted">Stopped.</p>;
    case "worktree": { // only agents of a workflow have a copy (ADR-061)
      const conflicts = Array.isArray(p["conflicts"]) ? p["conflicts"].map(String) : [];
      const took = Array.isArray(p["took"]) ? p["took"].map(String) : [];
      const branch = p["kept_branch"] ? ` The work that wasn't merged is on the Git branch ${String(p["kept_branch"])}.` : "";
      const text = {
        opened: `Works in its own copy of the project, on the Git branch ${String(p["branch"])}.`,
        updated: `Its copy got what is new from ${took.join(", ") || "the others"}.`,
        merged: `Merged into ${String(p["into"])}: ${String(p["files"])} file${p["files"] === 1 ? "" : "s"}.`,
        removed: `Its own copy was removed.${branch}`,
        discarded: "The work in its own copy was thrown away.",
        not_saved: `Its work isn't saved to its branch yet: ${String(p["error"])}`,
      }[String(p["action"])];
      if (!text) return null;
      const warn = conflicts.length > 0 || p["action"] === "not_saved";
      return <p className="cli-agent-note small" style={{ color: warn ? "var(--warning-text)" : "var(--text-2)" }}><Icon name={warn ? "warning" : "route"} size={12} /> {text}{conflicts.length > 0 && ` Changed on both sides, for the agent to solve: ${conflicts.join(", ")}.`}</p>;
    }
    case "knowledge": {
      const sources = Array.isArray(p["sources"]) ? (p["sources"] as { collection?: string; file?: string }[]) : [];
      const files = [...new Set(sources.map((x) => `${x.collection}/${x.file}`))];
      return <p className="small muted">{files.length ? `Knowledge: ${files.join(", ")}` : "Knowledge: nothing matched this prompt"}</p>;
    }
    default:
      return null;
  }
}

export function BackgroundCommands({ commands, disabled, onStop }: { commands: AgentBackgroundCommand[]; disabled: boolean; onStop: (taskId: string) => void }) {
  const running = commands.filter((c) => c.status === "running");
  if (!running.length) return null;
  return <div className="cli-background" role="group" aria-label="Background commands">
    <p className="small muted">Running in the background</p>
    {running.map((c) => <div key={c.task_id} className="row">
      <code className="grow">{c.command}</code>
      <Button variant="text" disabled={disabled} aria-label={`Stop ${c.command}`} onClick={() => onStop(c.task_id)}>Stop</Button>
    </div>)}
  </div>;
}
