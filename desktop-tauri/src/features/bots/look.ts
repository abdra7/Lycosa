// How a bot looks, and how it is described in words.

import type { Bot } from "../../api/bots";
import { modelLabel } from "../../api/agentWorkflows";
import { DEFAULT_CLI_SETTINGS, type CliSession, type CliSettings } from "../../api/cli";
import { displayPath } from "../../api/format";
import { routeFor, type LlmRouting, type NodeInfo } from "../../api/types";

/** The icons to pick from. */
export const BOT_ICONS: { value: string; name: string }[] = [
  { value: "bot", name: "Bot" }, { value: "chat", name: "Chat" }, { value: "file", name: "Document" }, { value: "folder", name: "Folder" },
  { value: "search", name: "Search" }, { value: "globe", name: "Globe" }, { value: "code", name: "Code" }, { value: "terminal", name: "Terminal" },
  { value: "wrench", name: "Wrench" }, { value: "bolt", name: "Bolt" }, { value: "pen", name: "Pen" }, { value: "letter", name: "Letter" },
  { value: "calendar", name: "Calendar" }, { value: "knowledge", name: "Book" }, { value: "sparkle", name: "Stars" },
];
export const botIcon = (bot: { icon: string | null }) => bot.icon ?? "bot";

/** What the card says about it: its description, else how its instructions begin. */
export const botAbout = (bot: Bot) => bot.description || bot.instructions;

/** The settings window works on a session; a bot has the same settings. */
export const asSession = (bot: Pick<Bot, "name" | "settings" | "node_id">): CliSession => ({ id: "", workspace_id: "", name: bot.name, archived: false, node_id: bot.node_id, settings: bot.settings, tasks: [], agent: null, created_at: "" });

export type ModelChoice = Pick<Bot, "settings" | "node_id">;

/** The model a new bot starts with: the user's default route, else the one of
 * his newest bot, else a computer's own. Null: there is none yet. */
export function usualModel(routing: LlmRouting | undefined, bots: Bot[], nodes: NodeInfo[]): ModelChoice | null {
  if (["personal", "deployment"].some((scope) => routeFor(routing, "default", scope)?.chain.length)) return { settings: { ...DEFAULT_CLI_SETTINGS, route: "default" }, node_id: null };
  if (bots[0]) {
    const { provider, route, llm_account_id, model, model_runtime, reasoning_effort } = bots[0].settings;
    return { settings: { ...DEFAULT_CLI_SETTINGS, provider, route, llm_account_id, model, model_runtime, reasoning_effort }, node_id: bots[0].node_id };
  }
  return nodes.some((n) => n.status === "online" && n.has_model) ? { settings: DEFAULT_CLI_SETTINGS, node_id: null } : null;
}

export const nameOf = (nodes: NodeInfo[] | undefined, id: string | null) => (id ? nodes?.find((n) => n.id === id)?.name ?? "a computer that is gone" : null);

/** Its model, and the computer that runs it when it is a computer's own. */
export function modelText(bot: ModelChoice, nodes: NodeInfo[] | undefined): string {
  const { settings } = bot;
  const own = !settings.route && !settings.llm_account_id && settings.provider === "ollama";
  return `${modelLabel(settings)}${own ? ` on ${nameOf(nodes, bot.node_id) ?? "any computer that is online"}` : ""}`;
}

/** What a bot may do, in plain words. The four modes and their rules are the
 * agent's own (ADR-047, 049, 059); this only says them. */
export function mayDo(settings: CliSettings, web = false, browser = false): string[] {
  const { mode, workspace, cloud_consent } = settings.agent;
  if (mode === "chat" || !workspace) return ["It only answers in text. It can't open files, run commands or change anything on a computer."];
  const folder = displayPath(workspace);
  const search = web && mode !== "plan" ? ["It can search the web and read public pages. It asks you before each search and each page."] : [];
  const asks = "A command that only reads runs at once. Every other command asks you first, and so does every tool of your MCP servers.";
  return [
    ...(mode === "plan"
      ? [`It reads and searches the files in ${folder}. It changes nothing.`, "It runs only commands that read."]
      : mode === "agent"
        ? [`It works with the files in ${folder}, and asks you before every change.`, asks, "You can undo its changes to files, but not what a command did."]
        : [`It changes files in ${folder} without asking. Before it deletes or overwrites something, it asks.`, asks, "You can undo its changes to files, but not what a command did."]),
    ...search,
    ...(browser && settings.agent.browser !== false ? [mode === "plan" ? "It can open and read the websites on this computer's list." : "It can use a browser. It opens the websites on this computer's list, and asks you before every other website, click, text and download."] : []),
    ...(cloud_consent ? [`Its model may run in the cloud: what it reads${browser && settings.agent.browser !== false ? ", and pictures of the websites it opens," : ""} can be sent to the provider.`] : []),
  ];
}
