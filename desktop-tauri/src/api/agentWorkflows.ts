// Agent workflows, the board on the Workflows page (ADR-058). An agent is a
// session of its own workspace kind, which the CLI page never lists: the same
// chat, tools and approvals, plus a job, a color, a place and connections. A
// card can also be a block, which does something else than ask a model (ADR-062).

import { asBody, type AttachmentInfo, type Message } from "./attachments";
import type { ApiCall } from "../ipc/transport";
import { localTime } from "./format";
import { sessionIsRunning, type CliSession, type CliSettings, type CliWorkspace } from "./cli";
import { taskStopped, type TaskInfo } from "./types";
import { send } from "./send";

export interface Point { x: number; y: number }

export type Side = "yes" | "no";
export type IfTest = "contains" | "not_contains" | "equals" | "not_equals" | "empty" | "not_empty" | "greater" | "less";
export interface IfBlock { type: "if"; field: string; test: IfTest; value: string }
/** A header without a value keeps the one that is saved; it never comes back. */
export interface HttpHeader { name: string; value?: string | null }
export interface HttpBlock { type: "http"; method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE"; url: string; headers: HttpHeader[]; body: string }
/** Either every so many minutes, or at a time of the days (0 is Monday). */
/** When something starts by itself: every so many minutes, or at a time on these days. */
export interface Rhythm { every_minutes: number | null; at: string | null; days: number[] }
export interface ScheduleBlock extends Rhythm { type: "schedule"; text: string; enabled: boolean }
export interface WebhookBlock { type: "webhook"; text: string; enabled: boolean }
export type BlockConfig = IfBlock | HttpBlock | ScheduleBlock | WebhookBlock;
export type BlockType = BlockConfig["type"];
export interface BlockState {
  type: BlockType;
  config: BlockConfig;
  /** What it did last. `output`: an answer, "yes" or "no", or what came in. */
  result: { status: "succeeded" | "failed" | "skipped"; at: string; output: string | null; error: string | null } | null;
  next_run_at: string | null;
  /** The last part of a webhook's address, and its key. */
  token: string | null;
}

export interface WorkflowAgent extends CliSession {
  /** The agent's job, told to its model with every prompt. */
  purpose: string | null;
  /** "#rrggbb"; null is Lycosa's own color. */
  color: string | null;
  /** The agents connected into this one: they work first, and their latest
   * answers go with each prompt. */
  depends_on: string[];
  /** For each If block among them, the side that leads here. */
  branches?: Record<string, Side>;
  /** Where the user put the card; null leaves the place to the board. */
  position: Point | null;
  /** What the card does when it is not an agent. */
  block?: BlockState | null;
}

export type StepStatus = "waiting" | "running" | "succeeded" | "failed" | "skipped" | "stopped";
/** `retry_at`: a waiting agent whose model had too many requests is asked again then. */
export interface RunStep { name: string; status: StepStatus; error: string | null; retry_at?: string | null; started_at: string | null; finished_at: string | null;
  /** The side an If block took. */
  took?: Side | null;
  /** Skipped, because the run took the other side. */
  off?: boolean;
}
export interface AgentRun {
  id: string;
  workspace_id: string;
  input: string;
  /** The texts that were pasted into it. */
  attachments?: AttachmentInfo[];
  status: "running" | "succeeded" | "failed" | "stopped";
  /** By agent id. */
  steps: Record<string, RunStep>;
  error: string | null;
  /** The schedule or webhook that started it; null: the user. */
  started_by?: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface BoardState { agents: WorkflowAgent[]; run: AgentRun | null }

/** What became of each agent when one model and mode were copied to all. */
export interface ModelForAll { changed: string[]; queued: string[]; needs_setup: { id: string; why: string }[] }

export interface CopyFile { path: string; change: string; added: number; removed: number; diff: string }
/** What an agent changed in its own copy of the project and isn't merged yet. */
export interface AgentCopy {
  path: string;
  branch: string;
  /** The branch that is open in the user's folder; null when there is none. */
  into: string | null;
  files: CopyFile[];
  file_count: number;
  conflicts: string[];
  uncommitted: number;
}

export type AgentFields = Pick<WorkflowAgent, "name" | "settings" | "node_id" | "purpose" | "color" | "depends_on" | "position" | "token_limit"> & { branches: Record<string, Side>; block: BlockConfig };

const enc = encodeURIComponent;
const request = <T>(method: ApiCall["method"], path: string, body?: unknown, extra: Partial<ApiCall> = {}) =>
  send<T>({ method, path: `/api/v1/cli${path}`, body, ...extra });

export const agentWorkflowApi = {
  list: () => request<CliWorkspace[]>("GET", "/workspaces", undefined, { query: [["kind", "workflow"]] }),
  create: (name: string) => request<CliWorkspace>("POST", "/workspaces", { name, kind: "workflow" }),
  /** The whole workflow of a plan that the user looked at; `run` starts it once. */
  fromPlan: (made: { plan: object; settings: CliSettings; node_id: string | null; folder_node_id: string | null; folder: string | null; cloud_consent: boolean; run: boolean }) =>
    request<CliWorkspace>("POST", "/workspaces/from-plan", made, { timeoutMs: 60_000 }),
  rename: (id: string, name: string) => request<CliWorkspace>("PATCH", `/workspaces/${enc(id)}`, { name }),
  remove: (id: string) => request<null>("DELETE", `/workspaces/${enc(id)}`),
  /** The agents and the latest run in one request: the controller answers 120
   * a minute, and the board asks all the time. */
  board: (id: string) => request<BoardState>("GET", `/workspaces/${enc(id)}/board`),
  /** null gives a card's place back to the automatic layout. */
  setPositions: (id: string, positions: Record<string, Point | null>) => request<null>("PUT", `/workspaces/${enc(id)}/positions`, { positions }),
  /** This agent's model and mode for all others. */
  useModelForAll: (id: string, agentId: string, consent: boolean) => request<ModelForAll>("POST", `/workspaces/${enc(id)}/model`, { agent_id: agentId, cloud_consent: consent }),
  /** All models forget what was said; an agent at work is left as it is. */
  clearAll: (id: string) => request<{ cleared: string[]; working: string[] }>("POST", `/workspaces/${enc(id)}/clear`),
  setLimit: (id: string, limit: number | null) => request<CliWorkspace>("PATCH", `/workspaces/${enc(id)}`, { token_limit: limit }),
  addAgent: (id: string, agent: Partial<AgentFields> & { name: string; settings: CliSettings }) =>
    request<WorkflowAgent>("POST", `/workspaces/${enc(id)}/sessions`, agent),
  updateAgent: (id: string, changes: Partial<AgentFields>) => request<WorkflowAgent>("PATCH", `/sessions/${enc(id)}`, changes),
  /** The old address stops working at once. */
  newWebhookAddress: (id: string) => request<BlockState>("POST", `/sessions/${enc(id)}/webhook`),
  removeAgent: (id: string) => request<null>("DELETE", `/sessions/${enc(id)}`),
  /** A chat answer can take minutes; a tool-mode prompt returns at once. */
  ask: (id: string, message: Message) => request<TaskInfo>("POST", `/sessions/${enc(id)}/tasks`, asBody("prompt", message), { timeoutMs: 11 * 60_000 }),
  askWithTools: (id: string, message: Message) => request<WorkflowAgent>("POST", `/sessions/${enc(id)}/agent/messages`, asBody("prompt", message)),
  copy: (id: string) => request<AgentCopy>("GET", `/sessions/${enc(id)}/copy`, undefined, { timeoutMs: 3 * 60_000 }),
  mergeCopy: (id: string) => request<{ merged: boolean; into: string; files: number }>("POST", `/sessions/${enc(id)}/copy/merge`, undefined, { timeoutMs: 3 * 60_000 }),
  discardCopy: (id: string) => request<null>("DELETE", `/sessions/${enc(id)}/copy`, undefined, { timeoutMs: 3 * 60_000 }),
  runs: (id: string) => request<AgentRun[]>("GET", `/workspaces/${enc(id)}/runs`),
  run: (id: string, input: Message, startAt: string | null) =>
    request<AgentRun>("POST", `/workspaces/${enc(id)}/runs`, { ...asBody("input", input), ...(startAt ? { start_at: startAt } : {}) }),
  stopRun: (id: string) => request<AgentRun>("POST", `/runs/${enc(id)}/stop`),
};

/** It starts the workflow, so nothing comes before it. */
export const isTrigger = (card: WorkflowAgent) => card.block?.type === "schedule" || card.block?.type === "webhook";

/** The cards whose answers this one gets: an If block lets through what it got,
 * and a schedule has nothing to say. As the controller does it. */
export function answersFrom(cards: WorkflowAgent[], card: WorkflowAgent): WorkflowAgent[] {
  const found = new Set<WorkflowAgent>();
  const seen = new Set<string>();
  const visit = (c: WorkflowAgent) => c.depends_on.forEach((id) => {
    const from = cards.find((a) => a.id === id);
    if (!from || seen.has(id)) return;
    seen.add(id);
    if (from.block?.type === "if") visit(from);
    else if (from.block?.type !== "schedule") found.add(from);
  });
  visit(card);
  return [...found];
}

export interface AgentState { key: "ready" | "waiting" | "retry" | "running" | "approval" | "done" | "failed" | "skipped" | "stopped"; label: string }
const STATES: Record<AgentState["key"], string> = {
  ready: "Ready", waiting: "Waiting", retry: "Will try again", running: "Running", approval: "Needs approval",
  done: "Done", failed: "Failed", skipped: "Skipped", stopped: "Stopped",
};

/** What an agent is doing, or how its last work ended. */
export function agentState(agent: WorkflowAgent, run: AgentRun | null | undefined): AgentState {
  const is = (key: AgentState["key"]): AgentState => ({ key, label: STATES[key] });
  if (agent.agent?.status === "awaiting_approval") return agent.agent.asks === "question" ? { key: "approval", label: "Needs an answer" } : is("approval");
  if (isTrigger(agent)) return { key: "ready", label: "enabled" in agent.block!.config && !agent.block!.config.enabled ? "Off" : "On" };
  const step = run?.steps[agent.id];
  const last = agent.tasks[agent.tasks.length - 1];
  if (run?.status === "running" && step) {
    if (step.status === "running") return is("running");
    const asked = sessionIsRunning(agent) && (!step.finished_at || !last || Date.parse(last.queued_at) > Date.parse(step.finished_at));
    if (asked) return is("running");
    if (step.status === "waiting" && step.retry_at) return is("retry");
    return is(step.status === "succeeded" ? "done" : step.status);
  }
  if (sessionIsRunning(agent)) return is("running");
  // skipped or stopped, unless it was asked something since
  if (step && (step.status === "skipped" || step.status === "stopped") && !(last && Date.parse(last.queued_at) > Date.parse(run!.finished_at ?? run!.started_at))) return is(step.status);
  if (agent.agent && agent.settings.agent.mode !== "chat" && agent.agent.status !== "idle") return is(agent.agent.status === "stopped" ? "stopped" : "failed");
  if (last) return is(last.status === "succeeded" ? "done" : taskStopped(last) ? "stopped" : "failed");
  return is(step?.status === "succeeded" ? "done" : step?.status === "failed" ? "failed" : "ready");
}

/** Why an agent waits, or didn't finish. `again`: its part of the last run can
 * be run again, with the same text. */
export function agentProblem(agent: WorkflowAgent, run: AgentRun | null | undefined): { text: string; again: boolean } | null {
  const { key } = agentState(agent, run);
  const step = run?.steps[agent.id];
  if (key === "retry") return { text: `${step!.error ?? "The model can't answer now."} Trying again at ${localTime(step!.retry_at).slice(11)}.`, again: false };
  if (key !== "failed" && key !== "skipped" && key !== "stopped") return null;
  const last = agent.tasks[agent.tasks.length - 1];
  const askedSince = !!last && !!step?.finished_at && Date.parse(last.queued_at) > Date.parse(step.finished_at);
  const inRun = step?.status === key && !askedSince;
  if (inRun && step.off) return { text: "The last run took the other side.", again: false };
  const own = key === "stopped" ? "Stopped before it finished." : last?.status === "failed" ? last.error : agent.agent?.last_error;
  // a skipped agent needs the answer of the one before it, so that one runs again
  return { text: (inRun && step.error) || own || "It didn't finish.", again: inRun && key !== "skipped" && run!.status !== "running" };
}

/** The model that will answer, in a few words. */
export function modelLabel(settings: CliSettings): string {
  if (settings.model) return settings.model;
  if (settings.route) return `Route: ${settings.route}`;
  return settings.provider === "ollama" ? "Auto model" : settings.provider;
}
