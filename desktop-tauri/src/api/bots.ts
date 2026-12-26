// Bots (ADR-070): made once, talked to in many chats. A chat is a session like
// those of the CLI page, so its messages, approvals, stop and undo use the calls
// in cli.ts and client.ts. Here are only the bots themselves.

import { transport, type ApiCall } from "../ipc/transport";
import { agentState, type AgentState, type WorkflowAgent } from "./agentWorkflows";
import type { CliSession, CliSettings } from "./cli";

export interface Bot {
  id: string;
  name: string;
  description: string;
  /** A name in components/solarIcons.ts. */
  icon: string | null;
  /** "#rrggbb"; null is Lycosa's own color. */
  color: string | null;
  /** What it is told with every message. */
  instructions: string;
  /** Every chat takes these with its next message. */
  settings: CliSettings;
  /** The computer whose own model it uses. */
  node_id: string | null;
  /** Off: the controller refuses messages to it. */
  stopped: boolean;
  created_at: string;
  chat_count: number;
  /** The chat used last, with only its last question. */
  last_chat: CliSession | null;
}

export type BotFields = Pick<Bot, "name" | "description" | "icon" | "color" | "instructions" | "settings" | "node_id">;

export interface BotChat { id: string; name: string; used_at: string; working: boolean; waiting: boolean }

/** All that a bot's own page shows. */
export interface BotPage { bot: Bot; chats: BotChat[]; chat: CliSession | null }

const enc = encodeURIComponent;
const request = <T>(method: ApiCall["method"], path: string, body?: unknown, extra: Partial<ApiCall> = {}) =>
  transport().invoke<T>("api_request", { call: { method, path: `/api/v1${path}`, body, ...extra } });

export const botApi = {
  list: () => request<Bot[]>("GET", "/bots"),
  /** `chat`: the open one, with everything that was said in it. */
  page: (id: string, chat: string | null) => request<BotPage>("GET", `/bots/${enc(id)}`, undefined, chat ? { query: [["chat", chat]] } : {}),
  create: (bot: Partial<BotFields> & { name: string }) => request<Bot>("POST", "/bots", bot),
  update: (id: string, changes: Partial<BotFields>) => request<Bot>("PATCH", `/bots/${enc(id)}`, changes),
  start: (id: string) => request<Bot>("POST", `/bots/${enc(id)}/start`),
  /** Ends what it is doing with tools first, which can take a moment. */
  stop: (id: string) => request<Bot>("POST", `/bots/${enc(id)}/stop`, undefined, { timeoutMs: 60_000 }),
  duplicate: (id: string) => request<Bot>("POST", `/bots/${enc(id)}/duplicate`),
  remove: (id: string) => request<null>("DELETE", `/bots/${enc(id)}`),
  /** Its settings are the bot's, so a chat has only a name. */
  newChat: (id: string, name: string) => request<CliSession>("POST", `/cli/workspaces/${enc(id)}/sessions`, { name }),
};

/** On or off, and what its newest chat is doing when that needs a look. */
export function botState(bot: Bot): AgentState {
  if (bot.stopped) return { key: "stopped", label: "Stopped" };
  const doing = bot.last_chat ? agentState(bot.last_chat as WorkflowAgent, null).key : "ready";
  if (doing === "running") return { key: "running", label: "Working" };
  if (doing === "approval") return { key: "approval", label: "Waiting for you" };
  if (doing === "failed") return { key: "failed", label: "Failed" };
  return { key: "done", label: "Running" };
}
