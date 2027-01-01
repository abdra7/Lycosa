// What the assistant does inside Lycosa. The controller checked the values; here they become a
// page that opens, a form that is filled in, or a message that is sent, with the user's rights.

import { createElement, useCallback, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { agentWorkflowApi } from "../../api/agentWorkflows";
import { EMPTY } from "../../api/attachments";
import { botApi } from "../../api/bots";
import { groupApi, groupWorks } from "../../api/botGroups";
import { cliApi } from "../../api/cli";
import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { taskOutput } from "../../api/types";
import { SECTION_OF, useNav, type Goal, type Section } from "../../state/nav";
import { chatName } from "../bots/text";
import { BOTS } from "../bots/useBots";
import { isSettings, SETTINGS } from "../settings/pages";
import { useCallList, useChosen } from "../shell/slots";
import { newSession } from "../tasks/newSession";
import { buttonOf, lead, lineOf, places, wait } from "./places";
import { Prepared, type Wish } from "./Prepared";
import type { WorkflowPlan } from "./PreparedWorkflow";

/** Every page, as the assistant calls it (backend/app/agent_runtime/voice.py, PAGES). */
export const PAGES: Record<string, Section> = {
  nodes: "nodes", cli: "tasks", bots: "bots", workflows: "workflows", knowledge: "knowledge", voice_assistant: "voice", providers: "providers", usage: "usage",
  this_computer: "local", appearance: "appearance", admin: "admin", about: "about",
};
/** How long the assistant waits for the answer of a bot or session. The line waits a bit longer. */
const PATIENCE = 160_000;
const ANSWER = 5_000; // characters: it is read out
const READS = 7_000;
const done = (result: unknown) => ({ status: "succeeded", result });
const failed = (error: string) => ({ status: "failed", error });
const LATER = "It still works on it. The chat is open, and the user sees the answer there";

interface Thing { name: string; open: () => Promise<void> }
const plain = (name: string) => name.toLocaleLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();

/** The one that a spoken name means: exactly it, or the only one with all of its words. */
export function meant<T extends { name: string }>(things: readonly T[], said: string): T | undefined {
  const wanted = plain(said);
  const exact = things.find((t) => plain(t.name) === wanted);
  const words = wanted.split(" ");
  const close = things.filter((t) => words.every((w) => plain(t.name).includes(w)));
  return exact ?? (close.length === 1 ? close[0] : undefined);
}
const none = (kind: string, said: string, all: readonly { name: string }[]) =>
  failed(`There is no ${kind} called ${said}. ${all.length ? `There are: ${all.slice(0, 40).map((t) => t.name).join(", ")}` : "There are none yet"}`);

/** What the open page shows, and its list beside the left bar. */
const text = (where: string) => document.querySelector<HTMLElement>(where)?.innerText?.replace(/\n{3,}/g, "\n\n").trim() ?? "";

/** Ask until `over` has something, or the patience ends. */
async function until<T>(over: () => Promise<T | null>, from = Date.now()): Promise<T | null> {
  for (;;) {
    const found = await over();
    if (found !== null || Date.now() - from > PATIENCE) return found;
    await new Promise((r) => setTimeout(r, 1_500));
  }
}

/** A message to a chat of the CLI or of a bot, and its answer. */
async function askSession(id: string, tools: boolean, text: string) {
  const message = { ...EMPTY, text };
  if (!tools) {
    const task = await Promise.race([cliApi.send(id, message), new Promise<null>((r) => setTimeout(() => r(null), PATIENCE))]);
    return task ? done({ answer: (taskOutput(task) ?? task.error ?? "No answer").slice(0, ANSWER) }) : done(LATER);
  }
  const { agent } = await cliApi.sendToAgent(id, message);
  const before = (await api.agentEvents(agent!.session_id)).findLast((e) => e.kind === "user")?.seq ?? 0;
  const answer = await until(async () => {
    const events = (await api.agentEvents(agent!.session_id)).filter((e) => e.seq > before);
    const last = events.at(-1);
    if (last?.kind === "approval_requested" || last?.kind === "question") return "It waits for the user's yes or answer. The question stands at the bottom right";
    if (!last || !["finish", "error", "stopped"].includes(last.kind)) return null;
    const said = events.findLast((e) => e.kind === "assistant" || e.kind === "error");
    return String(said?.payload["text"] ?? said?.payload["message"] ?? "No answer");
  });
  return done(answer === null ? LATER : { answer: answer.slice(0, ANSWER) });
}

async function askGroup(id: string, text: string) {
  const from = (await groupApi.say(id, { ...EMPTY, text })).messages.at(-1)?.message_id ?? 0;
  const answer = await until(async () => {
    const page = await groupApi.page(id, { after: from });
    return groupWorks(page.group) ? null : page.messages.filter((m) => m.kind === "bot").map((m) => `${m.name}: ${m.text}`).join("\n\n") || "No bot answered";
  });
  return done(answer === null ? LATER : { answers: answer.slice(0, ANSWER) });
}

/** `mouse`: the assistant may use the one of this computer. */
export function useDeeds(mouse: boolean): { run: (name: string, args: Record<string, unknown>) => Promise<unknown>; dialogs: ReactNode } {
  const nav = useNav();
  const queries = useQueryClient();
  const [callList, closeList] = [useCallList(), useChosen()];
  const [wish, setWish] = useState<Wish | null>(null);

  const run = useCallback(async (name: string, args: Record<string, unknown>) => {
    const given = (key: string) => (typeof args[key] === "string" ? args[key].trim() : "");
    const point = (to: Element | null) => lead(to, mouse);
    /** The mouse to a line of the list. */
    const toLine = async (called: string) => { const line = mouse && (await lineOf(called)); if (line) await point(line); };
    /** Open a page, with the mouse on the button for it. */
    const go = async (page: Section) => {
      const there = nav.section === page && !nav.view;
      await point(there ? null : buttonOf(page));
      nav.go(page);
      const line = !there && isSettings(page) && SETTINGS.flatMap((g) => g.pages).find((p) => p.id === page);
      if (line) await toLine(line.label);
    };
    /** Open one thing of a page, with the mouse on its line in the list. */
    const at = (kind: Goal["kind"], called: string, place_id: string, session_id: string | null = null) => async () => {
      await go(SECTION_OF[kind]);
      await toLine(called);
      nav.open({ kind, place_id, session_id });
    };
    /** A tab, a view, a card or a heading of the page that just opened, which may still be loading. */
    const goTo = async (said: string, tries = 12) => {
      for (let n = 0; n < tries; n++) {
        const found = meant(places(), said);
        if (found) {
          if (found.e.matches("button, [role=tab], summary")) { await point(found.e); found.e.click(); }
          else found.e.scrollIntoView?.({ block: "start", behavior: "smooth" });
          closeList();
          return done(`${found.name} is open`);
        }
        if (n === 1) callList(); // the user may have hidden it
        await wait(200);
      }
      const all = [...new Set(places().map((p) => p.name.slice(0, 60)))];
      closeList();
      return failed(`The page is open and has no place called ${said}. It has: ${all.slice(0, 40).join(", ") || "none with a name"}`);
    };
    const workspaces = () => queries.fetchQuery({ queryKey: ["cli", "workspaces"], queryFn: cliApi.workspaces, staleTime: 10_000 });
    const sessions = async () => (await Promise.all((await workspaces()).map((p) => cliApi.sessions(p.id).then((all) => all.map((s) => ({ ...s, place: p.id })))))).flat().filter((s) => !s.archived);

    const things = async (page: string): Promise<Thing[]> => {
      switch (page) {
        case "bots": {
          const [bots, groups] = await Promise.all([botApi.list(), groupApi.list()]);
          return [...groups.map((g) => ({ name: g.name, open: at("group", g.name, g.id) })), ...bots.map((b) => ({ name: b.name, open: at("bot", b.name, b.id) }))];
        }
        case "workflows": return (await agentWorkflowApi.list()).map((f) => ({ name: f.name, open: at("agent", f.name, f.id) }));
        case "nodes": return (await api.listNodes()).map((n) => ({ name: n.name, open: async () => { await go("nodes"); await toLine(n.name); nav.push({ kind: "node", nodeId: n.id }); } }));
        case "knowledge": return (await api.listCollections()).map((c) => ({ name: c.name, open: at("collection", c.name, c.id) }));
        case "cli": return (await sessions()).map((s) => ({ name: s.name, open: at("session", s.name, s.place, s.id) }));
        default: return [];
      }
    };

    const create = async () => {
      const called = given("name");
      switch (given("what")) {
        case "session": {
          const place = (await workspaces())[0] ?? (await cliApi.createWorkspace("Workspace"));
          const made = await newSession(queries, place.id, called);
          await queries.invalidateQueries({ queryKey: ["cli"] });
          await at("session", made.name, place.id, made.id)();
          return done(`The session ${made.name} is open`);
        }
        case "collection": {
          // other parts of Lycosa find it by its name, which has only these letters
          const safe = called.replace(/[^a-zA-Z0-9_-]+/g, "-").replace(/^[-_]+|[-_]+$/g, "");
          if (!safe) return failed("The name of a collection has only English letters, digits, - and _. Suggest one to the user");
          const made = await api.createCollection(safe, given("about") || null);
          await queries.invalidateQueries({ queryKey: ["collections"] });
          await at("collection", made.name, made.id)();
          return done(`The collection ${made.name} is open`);
        }
        default: {
          const bots = await botApi.list();
          const said = (args["bots"] as string[] | undefined) ?? [];
          const members = said.map((b) => meant(bots, b));
          const missing = said.find((_, i) => !members[i]);
          if (missing !== undefined || members.length < 2) return missing !== undefined ? none("bot", missing, bots) : failed(`A group needs two bots at least. There are: ${bots.map((b) => b.name).join(", ") || "none yet"}`);
          const { group } = await groupApi.create({ name: called, participants: [...new Set(members.map((b) => b!.id))].map((id) => ({ bot_id: id, words: [], sums_up: false })) });
          await queries.invalidateQueries({ queryKey: BOTS });
          await at("group", group.name, group.id)();
          return done(`The group ${group.name} is open`);
        }
      }
    };

    const write = async () => {
      const [called, words] = [given("name"), given("text")];
      switch (given("what")) {
        case "group": {
          const all = await groupApi.list();
          const group = meant(all, called);
          if (!group) return none("group", called, all);
          await at("group", group.name, group.id)();
          return askGroup(group.id, words);
        }
        case "bot": {
          const all = await botApi.list();
          const bot = meant(all, called);
          if (!bot) return none("bot", called, all);
          const chat = bot.last_chat?.id ?? (await botApi.newChat(bot.id, chatName(words))).id;
          await at("bot", bot.name, bot.id, chat)();
          return askSession(chat, bot.settings.agent.mode !== "chat", words);
        }
        default: {
          const all = await sessions();
          const one = meant(all, called);
          if (!one) return none("session", called, all);
          await at("session", one.name, one.place, one.id)();
          return askSession(one.id, (one.settings.agent?.mode ?? "chat") !== "chat", words);
        }
      }
    };

    try {
      switch (name) {
        case "open_in_lycosa": {
          const [said, place] = [given("name"), given("place")];
          const all = said ? await things(given("page")) : [];
          const one = said ? meant(all, said) : undefined;
          await (one ? one.open() : go(PAGES[given("page")] ?? "nodes"));
          if (said && !one) {
            // the name of a view or a tab, such as Canvas
            const view = await goTo(said, 4);
            return view.status === "succeeded" ? view : { ...none("thing", said, all), page: "It is open" };
          }
          return place ? await goTo(place) : done(one ? `${one.name} is open` : "The page is open");
        }
        case "read_lycosa": {
          const shown = text("main").slice(0, READS);
          return shown ? done({ page: Object.keys(PAGES).find((p) => PAGES[p] === nav.section), shows: shown, list: text(".second-panel").slice(0, READS) || undefined }) : failed("The page shows nothing yet");
        }
        case "create_in_lycosa": return await create();
        case "write_to": return await write().finally(() => void queries.invalidateQueries({ queryKey: ["cli"] }));
        case "add_to_knowledge": {
          const all = await api.listCollections();
          const into = meant(all, given("collection"));
          if (!into) return none("collection", given("collection"), all);
          await at("collection", into.name, into.id)();
          const picked = await api.uploadDocuments(into.id);
          await queries.invalidateQueries({ queryKey: ["collections"] });
          if (!picked) return failed("The user closed the window without a file");
          return done(picked.map((p) => ({ file: p.filename, status: p.error ?? "added" })));
        }
        case "prepare_bot":
          await point(null);
          setWish({ kind: "bot", name: given("name"), job: given("job") });
          return done("The form is filled in and open. The user looks at it and creates the bot");
        case "propose_workflow":
          await point(null);
          setWish({ kind: "workflow", plan: args as unknown as WorkflowPlan });
          return done("The plan is open. The user looks at it and creates the workflow");
        default: return failed("Lycosa doesn't know this");
      }
    } catch (e) { return failed(friendly(e)); }
  }, [nav, queries, mouse, callList, closeList]);
  return { run, dialogs: wish && createElement(Prepared, { wish, onClose: () => setWish(null) }) };
}
