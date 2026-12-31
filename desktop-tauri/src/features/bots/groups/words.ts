// What a group says about its bots: their states, and what they really did.

import type { Did, GroupMessage, GroupPage, GroupPlan, MemberState } from "../../../api/botGroups";
import type { AgentState, Rhythm } from "../../../api/agentWorkflows";
import { displayPath, localTime } from "../../../api/format";
import { toolName } from "../../tasks/AgentTimeline";
import { DAYS, rhythmText } from "../../workflows/board/blocks";

export const STATES: Record<MemberState, AgentState> = {
  running: { key: "done", label: "Running" },
  stopped: { key: "stopped", label: "Stopped" },
  working: { key: "running", label: "Working" },
  waiting: { key: "approval", label: "Waiting for you" },
  next: { key: "waiting", label: "Next" },
};

const s = (n: number) => (n === 1 ? "" : "s");
const times = (n: number) => (n === 1 ? "once" : `${n} times`);
/** The most telling one first: the feed has room for one. */
const DEEDS: { key: keyof Did; icon: string; say: (n: number) => string }[] = [
  { key: "files_changed", icon: "pen", say: (n) => `changed ${n} file${s(n)}` },
  { key: "commands", icon: "terminal", say: (n) => `ran ${n} command${s(n)}` },
  { key: "files_read", icon: "file", say: (n) => `read ${n} file${s(n)}` },
  { key: "documents", icon: "knowledge", say: (n) => `used ${n} document${s(n)} from Knowledge` },
  { key: "searches", icon: "search", say: (n) => `searched the web ${times(n)}` },
  { key: "pages", icon: "globe", say: (n) => `opened ${n} web page${s(n)}` },
  { key: "tools", icon: "wrench", say: (n) => `used the tools of your MCP servers ${times(n)}` },
];
const deeds = (did: Did | null) => DEEDS.filter((d) => did?.[d.key]).map((d) => ({ icon: d.icon, text: d.say(did![d.key]!) }));

/** The line under an answer. Null: it did nothing but answer. */
export function didLine(did: Did | null): { icon: string; text: string } | null {
  const all = deeds(did);
  if (!all.length) return null;
  const text = all.map((d) => d.text).join(", ");
  return { icon: all[0]!.icon, text: text[0]!.toUpperCase() + text.slice(1) };
}

const ASKS: Record<string, string> = {
  create_file: "asks to create a file", edit_file: "asks to change a file", edit_files: "asks to change files", create_directory: "asks to make a folder",
  move_file: "asks to move a file", copy_file: "asks to copy a file", delete_file: "asks to delete a file", delete_directory: "asks to delete a folder", run_command: "asks to run a command",
};

export interface Deed { key: string; bot: Pick<GroupMessage, "name" | "icon" | "color">; text: string; at: string }

/** The Activity Feed, the newest first: only what happened, from the messages and the open
 * question. */
export function feedOf({ messages, question, group }: GroupPage, most = 12): Deed[] {
  const feed: Deed[] = messages.filter((m) => m.bot_id).map((m) => ({ key: String(m.message_id), bot: m, text: m.kind === "note" ? "didn't answer" : m.plan ? "planned a workflow" : deeds(m.did)[0]?.text.replace(" from Knowledge", "") ?? "answered", at: m.created_at }));
  const asker = question && group.members.find((m) => m.bot_id === question.bot_id);
  if (asker) {
    const tool = String(question.event.payload["tool"]);
    feed.push({ key: "question", bot: asker, text: question.event.kind === "question" ? "asks you a question" : ASKS[tool] ?? `asks for: ${toolName(tool)}`, at: question.event.created_at });
  }
  return feed.reverse().slice(0, most);
}

export const lastPart = (path: string) => displayPath(path).split(/[\\/]/).filter(Boolean).pop() ?? path;

/** A plan in one line: when it starts, how many steps, and what they may do in the folder. */
export function planLine(plan: GroupPlan, schedule: Rhythm | null): string {
  const day = schedule?.at && schedule.days.length === 1 ? DAYS.find((d) => d.value === schedule.days[0]) : undefined;
  const when = !schedule ? "Only when you start it" : day ? `Every ${day.name} at ${schedule.at}` : rhythmText(schedule);
  const may = plan.steps.some((x) => x.folder === "change") ? "may change files in the folder" : "may read the folder";
  return [when, `${plan.steps.length} step${s(plan.steps.length)}`, ...(plan.folder ? [`${may} ${lastPart(plan.folder)}`] : [])].join(" · ");
}

/** "09:12", with the day when it wasn't today. */
export function shortTime(iso: string, now = new Date()): string {
  const [day, time] = localTime(iso).split(" ") as [string, string | undefined];
  if (!time) return day;
  return day === localTime(now.toISOString()).split(" ")[0] ? time.slice(0, 5) : `${day} ${time.slice(0, 5)}`;
}
