// Several bots in one chat (ADR-087): one shared transcript, and behind it a chat of its
// own for each bot. What a bot asks is answered with the calls of today (client.ts).

import type { ApiCall } from "../ipc/transport";
import type { Rhythm } from "./agentWorkflows";
import { asBody, type AttachmentInfo, type Message } from "./attachments";
import { send } from "./send";
import type { AgentEvent } from "./types";
import type { Waiting } from "./waiting";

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

/** A workflow that a bot proposes. Nothing of it exists before the user's yes. */
export interface GroupPlan {
  id: string;
  state: "waiting" | "approved" | "discarded";
  name: string;
  /** What the steps are asked to do at each start. */
  text: string;
  /** `folder`: what a step may do there; "none" has no tools and only writes. */
  steps: { name: string; job: string; folder: "none" | "read" | "change" }[];
  schedule: Rhythm | null;
  model: string | null;
  /** Where the steps work. Null: they only write. */
  folder: string | null;
  /** Whose servers get what the steps read there. Null: nobody's. */
  leaves_to: string | null;
  workflow_id: string | null;
}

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
  /** The texts that the user pasted into it. */
  attachments?: AttachmentInfo[];
  did: Did | null;
  /** The events of its agent session that belong to this answer. */
  steps: { session_id: string; after: number; until: number } | null;
  plan: GroupPlan | null;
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
  /** What became of each plan, by the number of its message, also of messages that aren't sent again. */
  plans: Record<string, GroupPlan>;
  question: GroupQuestion | null;
  waiting?: Waiting[];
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
  say: (id: string, message: Message) => request<GroupPage>("POST", `/${enc(id)}/messages`, asBody("text", message)),
  /** `schedule`: the one that the card shows. `consent`: files that the steps read may go to the provider. */
  approve: (id: string, plan: string, schedule: Rhythm | null, consent: boolean) => request<GroupPage>("POST", `/${enc(id)}/actions/${enc(plan)}/approve`, { schedule, cloud_consent: consent }, { timeoutMs: 60_000 }),
  discard: (id: string, plan: string) => request<GroupPage>("POST", `/${enc(id)}/actions/${enc(plan)}/discard`),
  /** Ends what a bot does on the computer first, which can take a moment. */
  stop: (id: string) => request<GroupPage>("POST", `/${enc(id)}/stop`, undefined, { timeoutMs: 60_000 }),
};

export const groupWorks = (group: Pick<Group, "run">) => group.run?.status === "running" || group.run?.status === "waiting";
export const asParticipants = (group: Group): Participant[] => group.members.map((m) => ({ bot_id: m.bot_id, words: m.words, sums_up: m.sums_up }));
