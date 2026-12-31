// Several bots in one chat (ADR-087): one shared transcript, and behind it a chat of its
// own for each bot. What a bot asks is answered with the calls of today (client.ts).

import type { ApiCall } from "../ipc/transport";
import { send } from "./send";
import type { AgentEvent } from "./types";

export type RoutingMode = "fitting" | "everyone" | "mentions";
export type MemberState = "running" | "stopped" | "working" | "waiting" | "next";

export interface GroupMember {
  bot_id: string;
  name: string;
  description: string;
  icon: string | null;
  color: string | null;
  /** Without an @, the bot whose words stand in the message answers. */
  words: string[];
  sums_up: boolean;
  /** `running` is "switched on", as on the bot's card. */
  state: MemberState;
}

export interface GroupTurn {
  bot_id: string;
  name: string;
  why: "named" | "fits" | "order" | "everyone" | "sums_up" | "asked";
  status: "waiting" | "running" | "succeeded" | "failed" | "stopped" | "skipped";
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface GroupRun {
  id: string;
  /** The user's message that it answers. */
  message_id: number;
  status: "running" | "waiting" | "succeeded" | "failed" | "stopped" | "max_hops_reached";
  hops: number;
  max_hops: number;
  turns: GroupTurn[];
  error: string | null;
  started_at: string;
  finished_at: string | null;
}

/** What a bot did for an answer, in numbers, counted from its real steps. */
export type Did = Partial<Record<"files_changed" | "files_read" | "documents" | "pages" | "commands" | "searches" | "tools", number>>;

export interface GroupMessage {
  message_id: number;
  /** `note`: a line of Lycosa itself. */
  kind: "user" | "bot" | "note";
  bot_id: string | null;
  /** Name, icon and color as they were then. */
  name: string | null;
  icon: string | null;
  color: string | null;
  text: string;
  did: Did | null;
  /** The events of its agent session that belong to this answer. */
  steps: { session_id: string; after: number; until: number } | null;
  created_at: string;
}

export interface Group {
  id: string;
  name: string;
  routing_mode: RoutingMode;
  /** Answers to one message, at most. */
  max_hops: number;
  may_ask_each_other: boolean;
  /** Answers with content of a folder may go to the other bots' providers. */
  share_folder_content: boolean;
  members: GroupMember[];
  run: GroupRun | null;
  created_at: string;
  updated_at: string;
}

/** What a bot waits for: the event that asks. */
export interface GroupQuestion { bot_id: string; session_id: string; /** Where it works. */ folder: string; event: AgentEvent }

/** All that the page shows, in one request. */
export interface GroupPage {
  group: Group;
  messages: GroupMessage[];
  /** There are messages before these. */
  older: boolean;
  question: GroupQuestion | null;
}

export interface Participant { bot_id: string; words: string[]; sums_up: boolean }
export type GroupFields = Pick<Group, "name" | "routing_mode" | "max_hops" | "may_ask_each_other" | "share_folder_content"> & { participants: Participant[] };

const enc = encodeURIComponent;
const request = <T>(method: ApiCall["method"], path: string, body?: unknown, extra: Partial<ApiCall> = {}) =>
  send<T>({ method, path: `/api/v1/bots/groups${path}`, body, ...extra });

export const groupApi = {
  list: () => request<Group[]>("GET", ""),
  page: (id: string, which: { after?: number; before?: number } = {}) =>
    request<GroupPage>("GET", `/${enc(id)}`, undefined, { query: Object.entries(which).map(([key, value]) => [key, String(value)]) }),
  create: (group: Partial<GroupFields> & Pick<GroupFields, "name" | "participants">) => request<GroupPage>("POST", "", group),
  update: (id: string, changes: Partial<GroupFields>) => request<GroupPage>("PATCH", `/${enc(id)}`, changes),
  remove: (id: string) => request<null>("DELETE", `/${enc(id)}`),
  /** Answers at once; the bots work in the background. */
  say: (id: string, text: string) => request<GroupPage>("POST", `/${enc(id)}/messages`, { text }),
  /** Ends what a bot does on the computer first, which can take a moment. */
  stop: (id: string) => request<GroupPage>("POST", `/${enc(id)}/stop`, undefined, { timeoutMs: 60_000 }),
};

export const groupWorks = (group: Pick<Group, "run">) => group.run?.status === "running" || group.run?.status === "waiting";
export const asParticipants = (group: Group): Participant[] => group.members.map((m) => ({ bot_id: m.bot_id, words: m.words, sums_up: m.sums_up }));
