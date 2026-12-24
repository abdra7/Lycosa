// Agent workflows, the board on the Workflows page (ADR-058). An agent is a
// session of its own workspace kind, which the CLI page never lists: the same
// chat, tools and approvals, plus a job, a color, a place and connections.

import { transport, type ApiCall } from "../ipc/transport";
import { localTime } from "./format";
import { sessionIsRunning, type CliSession, type CliSettings, type CliWorkspace } from "./cli";
import type { TaskInfo } from "./types";

export interface Point { x: number; y: number }

export interface WorkflowAgent extends CliSession {
  /** The agent's job, told to its model with every prompt. */
  purpose: string | null;
  /** "#rrggbb"; null is Lycosa's own color. */
  color: string | null;
  /** The agents connected into this one: they work first, and their latest
   * answers go with each prompt. */
  depends_on: string[];
  /** Where the user put the card; null leaves the place to the board. */
  position: Point | null;
}

export type StepStatus = "waiting" | "running" | "succeeded" | "failed" | "skipped" | "stopped";
/** `retry_at`: a waiting agent whose model had too many requests is asked again then. */
export interface RunStep { name: string; status: StepStatus; error: string | null; retry_at?: string | null; started_at: string | null; finished_at: string | null }
export interface AgentRun {
  id: string;
  workspace_id: string;
  input: string;
  status: "running" | "succeeded" | "failed" | "stopped";
  /** By agent id. */
  steps: Record<string, RunStep>;
  error: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface BoardState { agents: WorkflowAgent[]; run: AgentRun | null }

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

export type AgentFields = Pick<WorkflowAgent, "name" | "settings" | "node_id" | "purpose" | "color" | "depends_on" | "position">;

const enc = encodeURIComponent;
const request = <T>(method: ApiCall["method"], path: string, body?: unknown, extra: Partial<ApiCall> = {}) =>
  transport().invoke<T>("api_request", { call: { method, path: `/api/v1/cli${path}`, body, ...extra } });

export const agentWorkflowApi = {
  list: () => request<CliWorkspace[]>("GET", "/workspaces", undefined, { query: [["kind", "workflow"]] }),
  create: (name: string) => request<CliWorkspace>("POST", "/workspaces", { name, kind: "workflow" }),
  rename: (id: string, name: string) => request<CliWorkspace>("PATCH", `/workspaces/${enc(id)}`, { name }),
  remove: (id: string) => request<null>("DELETE", `/workspaces/${enc(id)}`),
  /** The agents and the latest run in one request: the controller answers 120
   * a minute, and the board asks all the time. */
  board: (id: string) => request<BoardState>("GET", `/workspaces/${enc(id)}/board`),
  /** null gives a card's place back to the automatic layout. */
  setPositions: (id: string, positions: Record<string, Point | null>) => request<null>("PUT", `/workspaces/${enc(id)}/positions`, { positions }),
  useModelForAll: (id: string, agentId: string) => request<{ changed: string[]; kept: string[] }>("POST", `/workspaces/${enc(id)}/model`, { agent_id: agentId }),
  addAgent: (id: string, agent: Partial<AgentFields> & { name: string; settings: CliSettings }) =>
    request<WorkflowAgent>("POST", `/workspaces/${enc(id)}/sessions`, agent),
  updateAgent: (id: string, changes: Partial<AgentFields>) => request<WorkflowAgent>("PATCH", `/sessions/${enc(id)}`, changes),
  removeAgent: (id: string) => request<null>("DELETE", `/sessions/${enc(id)}`),
  /** A chat answer can take minutes; a tool-mode prompt returns at once. */
  ask: (id: string, prompt: string) => request<TaskInfo>("POST", `/sessions/${enc(id)}/tasks`, { prompt }, { timeoutMs: 7 * 60_000 }),
  askWithTools: (id: string, prompt: string) => request<WorkflowAgent>("POST", `/sessions/${enc(id)}/agent/messages`, { prompt }),
  copy: (id: string) => request<AgentCopy>("GET", `/sessions/${enc(id)}/copy`, undefined, { timeoutMs: 3 * 60_000 }),
  mergeCopy: (id: string) => request<{ merged: boolean; into: string; files: number }>("POST", `/sessions/${enc(id)}/copy/merge`, undefined, { timeoutMs: 3 * 60_000 }),
  discardCopy: (id: string) => request<null>("DELETE", `/sessions/${enc(id)}/copy`, undefined, { timeoutMs: 3 * 60_000 }),
  runs: (id: string) => request<AgentRun[]>("GET", `/workspaces/${enc(id)}/runs`),
  run: (id: string, input: string, startAt: string | null) =>
    request<AgentRun>("POST", `/workspaces/${enc(id)}/runs`, startAt ? { input, start_at: startAt } : { input }),
  stopRun: (id: string) => request<AgentRun>("POST", `/runs/${enc(id)}/stop`),
};

export interface AgentState { key: "ready" | "waiting" | "retry" | "running" | "approval" | "done" | "failed" | "skipped" | "stopped"; label: string }
const STATES: Record<AgentState["key"], string> = {
  ready: "Ready", waiting: "Waiting", retry: "Will try again", running: "Running", approval: "Needs approval",
  done: "Done", failed: "Failed", skipped: "Skipped", stopped: "Stopped",
};

/** What an agent is doing, or how its last work ended. */
export function agentState(agent: WorkflowAgent, run: AgentRun | null | undefined): AgentState {
  const is = (key: AgentState["key"]): AgentState => ({ key, label: STATES[key] });
  if (agent.agent?.status === "awaiting_approval") return is("approval");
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
  if (last) return is(last.status === "succeeded" ? "done" : "failed");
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
