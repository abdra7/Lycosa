import type { TokenTotals } from "../components/tokens";
import type { ApiCall } from "../ipc/transport";
import { asBody, type Message } from "./attachments";
import { api } from "./client";
import type { AgentMode, Effort, TaskInfo } from "./types";
import { send } from "./send";
import type { Waiting } from "./waiting";

/** Where the session's agent works (Sprint 17 §13). Chat keeps the plain
 * task path; the other modes run the agent loop with workspace tools. */
export interface CliAgentSettings {
  mode: AgentMode;
  node_id: string | null;
  workspace: string | null;
  cloud_consent: boolean;
  /** An agent of a workflow works in its own copy of the project (ADR-061). */
  worktree?: boolean;
  /** The browser of its computer (ADR-075). An agent of a workflow has it only
   * with true; a bot and a CLI session have it unless it is false. */
  browser?: boolean | null;
}

export interface CliAgentStatus {
  session_id: string;
  mode: AgentMode;
  status: "idle" | "running" | "awaiting_approval" | "stopped" | "failed";
  /** What it waits for, while it does. */
  asks?: "approval" | "question" | null;
  last_error: string | null;
  /** How far its timeline goes. */
  events?: number;
  /** Tokens of the agent's model calls in this session. */
  tokens?: Partial<TokenTotals> & { total: number } | null;
  /** Its own copy of the project, once it has worked in one. */
  worktree?: { path: string; branch: string } | null;
}

export interface CliSettings {
  provider: string;
  route: string | null;
  llm_account_id: string | null;
  model: string | null;
  /** The computer's program that runs it, saved only when two hold the same name. */
  model_runtime?: string | null;
  /** How much an account's model thinks (ADR-069); null leaves it to the provider. */
  reasoning_effort?: Effort | null;
  type: string | null;
  knowledge_query: string | null;
  knowledge_collection: string | null;
  agent: CliAgentSettings;
}

export interface CliWorkspace {
  id: string;
  name: string;
  /** Tokens after which an agent of this workflow forgets by itself; null: never. */
  token_limit?: number | null;
  created_at: string;
}
export interface CliSession {
  id: string;
  workspace_id: string;
  name: string;
  archived: boolean;
  node_id: string | null;
  settings: CliSettings;
  tasks: TaskInfo[];
  agent: CliAgentStatus | null;
  /** Every turn of the session together; null until a model has answered. */
  tokens?: TokenTotals | null;
  /** What the user wrote while it worked. */
  waiting?: Waiting[];
  /** Its own limit: null is the workflow's, 0 none. */
  token_limit?: number | null;
  memory?: { used: number; estimated: boolean; limit: number | null; since: string | null } | null;
  /** How much its model held with its last answer. `provider`: empty for a program on a computer. */
  context?: { used: number; estimated: boolean; model: string; provider: string; node: string | null } | null;
  /** When its model began to remember anew. */
  clears?: { at: string; by: "user" | "limit"; limit: number | null }[];
  /** It takes these when its work is done. */
  next_model?: { model: string | null; mode: AgentMode } | null;
  created_at: string;
  /** When something last happened in it. */
  used_at?: string;
}

export const DEFAULT_CLI_SETTINGS: CliSettings = {
  provider: "ollama", route: null, llm_account_id: null, model: null,
  type: null, knowledge_query: null, knowledge_collection: null,
  agent: { mode: "chat", node_id: null, workspace: null, cloud_consent: false },
};

const enc = encodeURIComponent;
const request = <T>(method: ApiCall["method"], path: string, body?: unknown, timeoutMs?: number) =>
  send<T>({ method, path: `/api/v1/cli${path}`, body, timeoutMs });

export const cliApi = {
  workspaces: () => request<CliWorkspace[]>("GET", "/workspaces"),
  createWorkspace: (name: string) => request<CliWorkspace>("POST", "/workspaces", { name }),
  sessions: (workspace: string) => request<CliSession[]>("GET", `/workspaces/${enc(workspace)}/sessions`),
  createSession: (workspace: string, name: string, settings: CliSettings) =>
    request<CliSession>("POST", `/workspaces/${enc(workspace)}/sessions`, { name, settings }),
  updateSession: (id: string, changes: Partial<Pick<CliSession, "name" | "archived" | "node_id" | "settings">>) =>
    request<CliSession>("PATCH", `/sessions/${enc(id)}`, changes),
  /** Its model forgets what was said; the user still sees it. */
  clear: (id: string) => request<CliSession>("POST", `/sessions/${enc(id)}/clear`),
  deleteSession: (id: string) => request<null>("DELETE", `/sessions/${enc(id)}`),
  send: (id: string, message: Message) => request<TaskInfo>("POST", `/sessions/${enc(id)}/tasks`, asBody("prompt", message), 11 * 60_000),
  /** Ends the plain answer that is being written. */
  stopAnswer: (id: string) => request<CliSession>("POST", `/sessions/${enc(id)}/tasks/stop`),
  /** A prompt in a tool-mode session: the agent loop runs it in the background. */
  sendToAgent: (id: string, message: Message) => request<CliSession>("POST", `/sessions/${enc(id)}/agent/messages`, asBody("prompt", message)),
  /** A command of an answer, after the user's yes. Its output comes into the timeline. */
  run: (id: string, command: string) => request<CliSession>("POST", `/sessions/${enc(id)}/agent/commands`, { command }),
};

/** A message in one of the user's chats that has the words he looked for (ADR-091). */
export interface FoundMessage extends ChatPlace { chat: string; place: string; mine: boolean; text: string; at: string }
/** Where a chat is: in the CLI, with a bot, of a workflow's agent, or of a group of bots. */
export interface ChatPlace { kind: "session" | "bot" | "agent" | "group"; place_id: string; session_id: string | null; archived?: boolean }
export const searchChats = (words: string) => send<FoundMessage[]>({ method: "GET", path: "/api/v1/cli/search", query: [["q", words]] });

/** One of a provider's own commands, as the provider names it itself. */
export interface ProviderCommand { name: string; description: string }
const ofAccount = (id: string) => `/api/v1/llm/accounts/${enc(id)}/commands`;
export const accountCommands = (id: string) => send<ProviderCommand[]>({ method: "GET", path: ofAccount(id), timeoutMs: 60_000 });
/** The provider's own program does it. No model is asked. */
export const runAccountCommand = (id: string, name: string) => send<{ text: string }>({ method: "POST", path: `${ofAccount(id)}/${enc(name)}`, timeoutMs: 60_000 });

export const taskIsRunning = (task: TaskInfo) => ["queued", "assigned", "running"].includes(task.status);
/** In a composer, while the agent waits for its user. */
export const waitsFor = (session: Pick<CliSession, "agent">) => session.agent?.asks === "question" ? "Waiting for your answer…" : "Waiting for your approval…";
export const agentIsBusy = (session: Pick<CliSession, "agent">) => !!session.agent && ["running", "awaiting_approval"].includes(session.agent.status);
export const sessionIsRunning = (session: CliSession) => session.tasks.some(taskIsRunning) || agentIsBusy(session);
export const usesTools = (session: CliSession) => (session.settings.agent?.mode ?? "chat") !== "chat";
/** What Stop does now, or null while nothing works. `sent`: a prompt is on its
 * way, and its answer isn't in the session yet. */
export function stopOf(session: CliSession, sent: boolean): (() => Promise<unknown>) | null {
  const agent = session.agent;
  if (agent && agentIsBusy(session)) return () => api.stopAgentSession(agent.session_id);
  if (session.tasks.some(taskIsRunning) || (sent && !usesTools(session))) return () => cliApi.stopAnswer(session.id);
  return null;
}

/** What the providers reported in this session: no estimates, which the CLI page
 * has no mark for. The board shows `session.tokens` instead. */
export function sessionTokens(session: CliSession): number | null {
  const totals = session.tasks.flatMap((task) => {
    const usage = (task.result?.["usage"] ?? {}) as Record<string, unknown>;
    const total = usage["estimated"] === true ? null : usage["total_tokens"];
    return typeof total === "number" && Number.isFinite(total) ? [total] : [];
  });
  const agent = session.agent?.tokens?.estimated ? null : session.agent?.tokens?.total;
  if (typeof agent === "number" && Number.isFinite(agent) && agent > 0) totals.push(agent);
  return totals.length ? totals.reduce((sum, n) => sum + n, 0) : null;
}
