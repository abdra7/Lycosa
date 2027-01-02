import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import example from "../../../backend/tests/fixtures/bot_group.json";
import type { Bot } from "../api/bots";
import type { Group, GroupMessage, GroupPage, GroupPlan } from "../api/botGroups";
import { DEFAULT_CLI_SETTINGS } from "../api/cli";
import { directionOf, pieces, suggested, withName } from "../features/bots/groups/mentions";
import { typing } from "../components/message/typing";
import { contrast, readable } from "../features/bots/groups/nameColor";
import { joined } from "../features/bots/groups/useGroup";
import { shortTime } from "../api/format";
import { didLine, feedOf } from "../features/bots/groups/words";
import { apiError, signedIn, type FakeTransport } from "./fakeTransport";
import { renderApp } from "./render";

const EXAMPLE = example as unknown as GroupPage;
const [R, D, G] = EXAMPLE.group.members.map((m) => m.bot_id) as [string, string, string];
const bot = (id: string, name: string, settings: Partial<Bot["settings"]> = {}): Bot => ({ id, name, description: "", icon: "chat", color: "#5b8def", instructions: "", settings: { ...DEFAULT_CLI_SETTINGS, ...settings }, node_id: null, stopped: false, created_at: "2026-12-31T06:00:00Z", chat_count: 0, last_chat: null });
const FOLDER = { agent: { mode: "agent" as const, node_id: "n1", workspace: "C:\\lab\\Notes", cloud_consent: true }, llm_account_id: "a1", model: "gemini" };
const BOTS = [bot(R, "Research Bot", FOLDER), bot(D, "Document Q&A", { llm_account_id: "a1", model: "gemini" }), bot(G, "General Chat Bot"), bot("b4", "Helper")];
const ACCOUNT = { id: "a1", provider: "gemini", provider_name: "Google Gemini", label: "Work", is_local: false, usable: true };
const IDLE: GroupPage = { ...EXAMPLE, question: null, group: { ...EXAMPLE.group, run: { ...EXAMPLE.group.run!, status: "succeeded" }, members: EXAMPLE.group.members.map((m) => ({ ...m, state: "running" })) } };
const line = (id: number, changes: Partial<GroupMessage> = {}): GroupMessage => ({ message_id: id, kind: "user", bot_id: null, name: null, icon: null, color: null, text: `line ${id}`, did: null, steps: null, plan: null, created_at: "2026-12-31T06:00:00Z", ...changes });

/** A controller with one group (or none), which keeps what the page changes. */
function withGroup(page: GroupPage | null, bots = BOTS): FakeTransport & { page: GroupPage | null } {
  const fake = Object.assign(signedIn(), { page });
  const change = (body: unknown) => { const { participants: _p, ...rest } = body as Partial<Group> & { participants?: unknown }; void _p; fake.page = { ...(fake.page ?? IDLE), group: { ...(fake.page ?? IDLE).group, ...rest } }; return fake.page; };
  return fake
    .route("GET /api/v1/llm/accounts", [ACCOUNT])
    .route("GET /api/v1/bots", bots)
    .route("GET /api/v1/bots/groups", () => (fake.page ? [fake.page.group] : []))
    .route("POST /api/v1/bots/groups", (call: { body?: unknown }) => change(call.body))
    .route("GET /api/v1/bots/groups/:id", (call: { query?: [string, string][] }) => { const after = Number(Object.fromEntries(call.query ?? [])["after"] ?? 0); return { ...fake.page!, messages: fake.page!.messages.filter((m) => m.message_id > after) }; })
    .route("PATCH /api/v1/bots/groups/:id", (call: { body?: unknown }) => change(call.body))
    .route("DELETE /api/v1/bots/groups/:id", () => { fake.page = null; return null; })
    .route("POST /api/v1/bots/groups/:id/stop", () => { fake.page = { ...IDLE }; return fake.page; }) as FakeTransport & { page: GroupPage | null };
}

async function open(fake: FakeTransport) {
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Bots" }));
  await user.click(await screen.findByRole("tab", { name: /Group Chat/ }));
  return user;
}
const url = `/api/v1/bots/groups/${EXAMPLE.group.id}`;
const box = () => screen.findByRole("combobox", { name: /Message to/ });

describe("the tabs", () => {
  it("says what a group is, without an invented one", async () => {
    const user = await open(withGroup(null));
    expect(screen.getByRole("tab", { name: "Group Chat" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByText(/several of your bots read the same messages/)).toBeInTheDocument();
    expect(screen.queryByText("Weekly report")).toBeNull();
    expect(screen.queryByRole("button", { name: "Group Settings" })).toBeNull();
    await user.keyboard("{ArrowRight}");
    expect(await screen.findByRole("tab", { name: "Templates" })).toHaveAttribute("aria-selected", "true");
  });

  it("leads to a new bot when there are fewer than two", async () => {
    await open(withGroup(null, [BOTS[0]!]));
    expect(await screen.findByText(/needs at least two bots/)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "New Bot" })).toHaveLength(2);
  });

  it("keeps the tab and the group when a bot is opened and closed", async () => {
    const page = { bot: BOTS[0], chats: [], chat: null };
    const user = await open(withGroup(IDLE).route("GET /api/v1/bots/:id", (_: unknown, [id]: string[]) => (id === "groups" ? [IDLE.group] : page)));
    await user.click(await within(await screen.findByRole("complementary", { name: "Collaborators and activity" })).findByRole("button", { name: /^Research Bot/ }));
    await user.click(await screen.findByRole("button", { name: "All bots" }));
    expect(await screen.findByRole("log", { name: "Chat of Weekly" })).toBeInTheDocument();
  });
});

describe("the chat", () => {
  it("reads the same example as the controller: people, states, what was done, and the question", async () => {
    await open(withGroup(EXAMPLE));
    const log = await screen.findByRole("log", { name: "Chat of Weekly" });
    expect(within(log).getByText("Read 3 files")).toBeInTheDocument();
    expect(within(log).getByRole("group", { name: "Create this file?" })).toHaveTextContent("report.md");
    const pills = within(screen.getByRole("list", { name: "Bots in this chat" })).getAllByRole("listitem").map((l) => l.textContent);
    expect(pills).toEqual(["Research BotWaiting for you", "Document Q&ANext", "General Chat BotRunning", "Invite Bot"]);
    expect(within(log).queryByRole("button", { name: /don't ask again/ })).toBeNull();
    expect(within(log).getByText(/In a group a bot asks every time. The next bot waits/)).toBeInTheDocument();
    expect(await box()).toHaveAttribute("placeholder", "Research Bot waits for your answer above");
    expect(screen.getByText(/asks to create a file/)).toBeInTheDocument();
  });

  it("sends a yes for exactly this action on the way of today, and a no with a reason", async () => {
    const q = EXAMPLE.question!;
    const path = `/api/v1/agent/sessions/${q.session_id}/approvals/${String(q.event.payload["approval_id"])}`;
    const fake = withGroup(EXAMPLE).route("POST /api/v1/agent/sessions/:id/approvals/:a", {});
    const user = await open(fake);
    await user.click(await screen.findByRole("button", { name: "No…" }));
    await user.type(screen.getByRole("textbox", { name: /do differently/ }), "Another name");
    await user.click(within(screen.getByRole("group", { name: "Create this file?" })).getByRole("button", { name: "Send" }));
    await waitFor(() => expect(fake.apiCall("POST", path)[0]!.body).toEqual({ decision: "reject", feedback: "Another name" }));
  });

  it("stops everything with one button", async () => {
    const fake = withGroup(EXAMPLE);
    const user = await open(fake);
    await user.click(await screen.findByRole("button", { name: "Stop" }));
    expect(fake.apiCall("POST", `${url}/stop`)).toHaveLength(1);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Stop" })).toBeNull());
  });

  it("asks for the steps only when they are wanted, and shows those of this answer", async () => {
    const event = (seq: number, kind: string, payload: Record<string, unknown>) => ({ seq, kind, payload, created_at: "2026-12-31T06:00:00Z" });
    const fake = withGroup(IDLE).route("GET /api/v1/agent/sessions/:id/events", (call: { query?: [string, string][] }) => (Number(call.query?.[0]?.[1] ?? 0) ? [] : [
      event(1, "user", { text: "q" }), event(2, "tool_call", { tool: "read_file", arguments: { path: "a.txt" } }), event(9, "assistant", { text: "I read the notes." }), event(12, "tool_call", { tool: "read_file", arguments: { path: "later.txt" } }),
    ]));
    const user = await open(fake);
    const show = await screen.findByRole("button", { name: /^Read 3 files/ });
    expect(fake.apiCalls.some((c) => c.path.includes("/events"))).toBe(false);
    await user.click(show);
    const steps = await screen.findByRole("group", { name: "What Research Bot did" });
    await user.click(await within(steps).findByRole("button", { name: /Reading a file/ }));
    expect(within(steps).getByText("a.txt")).toBeInTheDocument();
    expect(within(steps).queryByText("later.txt")).toBeNull();
  });

  it("an event of the group brings what is new, and the status bar doesn't show it", async () => {
    const fake = withGroup(IDLE);
    await open(fake);
    await screen.findByRole("log");
    const last = IDLE.messages[IDLE.messages.length - 1]!.message_id;
    fake.page = { ...IDLE, messages: [...IDLE.messages, line(last + 1, { text: "Brand new" })] };
    const asked = fake.apiCall("GET", url).length;
    act(() => fake.emit("lycosa://events", { type: "event", event: { type: "bot_group.changed", ts: "", data: { group_id: EXAMPLE.group.id } } }));
    expect(await screen.findByText("Brand new")).toBeInTheDocument();
    expect(fake.apiCall("GET", url)).toHaveLength(asked + 1);
    expect(fake.apiCall("GET", url)[asked]!.query).toEqual([["after", String(last)]]);
    expect(screen.queryByText(/bot_group/)).toBeNull();
  });
});

describe("the box", () => {
  it("puts a name in with a chip or with @ and the keyboard, and sends with Enter", async () => {
    const fake = withGroup(IDLE).route("POST /api/v1/bots/groups/:id/messages", IDLE);
    const user = await open(fake);
    const input = await box();
    await user.type(input, "Ask @gen");
    expect(screen.getByRole("option", { name: /General Chat Bot/ })).toHaveAttribute("aria-selected", "true");
    await user.keyboard("{Enter}");
    expect(input).toHaveValue("Ask @General Chat Bot ");
    expect(fake.apiCall("POST", `${url}/messages`)).toHaveLength(0);
    await user.keyboard("and{Shift>}{Enter}{/Shift}more{Enter}");
    expect(fake.apiCall("POST", `${url}/messages`)[0]!.body).toEqual({ text: "Ask @General Chat Bot and\nmore" });
    await waitFor(() => expect(input).toHaveValue(""));
    await user.click(screen.getByRole("button", { name: "@Document Q&A" }));
    expect(input).toHaveValue("@Document Q&A ");
  });

  it("sends a long pasted text as a file, and an @ behind it still finds its bot", async () => {
    const fake = withGroup(IDLE).route("POST /api/v1/bots/groups/:id/messages", IDLE);
    const user = await open(fake);
    await user.click(await box());
    const log = "line\n".repeat(900);
    await user.paste(log);
    await user.keyboard(" @res{Enter}read it{Enter}");
    await waitFor(() => expect(fake.apiCall("POST", `${url}/messages`)[0]!.body).toEqual({ text: "[pasted-text-1.txt] @Research Bot read it", attachments: [{ name: "pasted-text-1.txt", text: log }] }));
  });

  it("gives back what was typed when the controller refuses it", async () => {
    const fake = withGroup(IDLE).route("POST /api/v1/bots/groups/:id/messages", () => { throw apiError(409, "The bots are still answering."); });
    const user = await open(fake);
    const input = await box();
    await user.type(input, "My long message{Enter}");
    expect(await screen.findByText("The bots are still answering.")).toBeInTheDocument();
    expect(input).toHaveValue("My long message");
  });

  it("has /stop only while bots work, and /summary asks the one that sums up", async () => {
    const fake = withGroup(IDLE).route("POST /api/v1/bots/groups/:id/messages", IDLE);
    const user = await open(fake);
    const input = await box();
    await user.type(input, "/");
    expect(screen.getAllByRole("option").map((o) => o.querySelector("strong")!.textContent)).toEqual(["/summary", "/settings", "/search", "/routine", "/attach"]);
    await user.keyboard("sum{Enter}");
    expect(fake.apiCall("POST", `${url}/messages`)[0]!.body).toEqual({ text: "@General Chat Bot Sum up what was said in this chat." });
    await user.type(input, "/settings{Enter}");
    expect(await screen.findByRole("dialog", { name: "Group Settings" })).toBeInTheDocument();
  });

  it("ends the work with /stop, and sends nothing else meanwhile", async () => {
    const fake = withGroup(EXAMPLE);
    const user = await open(fake);
    const input = await box();
    await user.type(input, "Hello{Enter}");
    expect(input).toHaveValue("Hello");
    await user.clear(input);
    await user.type(input, "/stop{Enter}");
    expect(fake.apiCall("POST", `${url}/stop`)).toHaveLength(1);
    expect(fake.apiCall("POST", `${url}/messages`)).toHaveLength(0);
  });
});

describe("a new group", () => {
  it("takes the bots in their order, names folder and provider, and is off at first", async () => {
    const fake = withGroup(null);
    const user = await open(fake);
    await user.click(screen.getAllByRole("button", { name: "New Group Chat" })[0]!);
    const dialog = await screen.findByRole("dialog", { name: "New Group Chat" });
    const create = within(dialog).getByRole("button", { name: "Create" });
    expect(create).toBeDisabled();
    await user.type(within(dialog).getByLabelText("Name"), "Lab");
    for (const name of ["Research Bot", "Document Q&A", "General Chat Bot"]) await user.click(within(dialog).getByRole("checkbox", { name }));
    expect(within(dialog).getByText(/Research Bot works in the folder Notes. Document Q&A uses Google Gemini./)).toBeInTheDocument();
    expect(within(dialog).getByRole("checkbox", { name: /Answers about your folder/ })).not.toBeChecked();
    await user.click(within(dialog).getByRole("button", { name: "Order and part of Research Bot" }));
    await user.click(screen.getByRole("menuitem", { name: "Move down" }));
    await user.click(within(dialog).getByRole("button", { name: "Order and part of Document Q&A" }));
    await user.click(screen.getByRole("menuitem", { name: "Words it answers to…" }));
    await user.type(within(dialog).getByLabelText("Words it answers to"), "report، تقرير, report");
    await user.click(create);
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/bots/groups")[0]!.body).toEqual({
      name: "Lab", routing_mode: "fitting", max_hops: 3, share_folder_content: false,
      participants: [{ bot_id: D, words: ["report", "تقرير"], sums_up: false }, { bot_id: R, words: [], sums_up: false }, { bot_id: G, words: [], sums_up: true }],
    }));
  });

  it("deletes a group only after a question", async () => {
    const fake = withGroup(IDLE);
    const user = await open(fake);
    await user.click(await screen.findByRole("button", { name: "Group Settings" }));
    await user.click(await screen.findByRole("button", { name: "Delete group…" }));
    expect(fake.apiCall("DELETE", url)).toHaveLength(0);
    await user.click(await screen.findByRole("button", { name: "Delete group" }));
    expect(await screen.findByText("You have no group chat yet")).toBeInTheDocument();
  });

  it("adds a bot before the one that sums up", async () => {
    const fake = withGroup(IDLE);
    const user = await open(fake);
    await user.click(await screen.findByRole("button", { name: "Invite Bot" }));
    await user.click(await screen.findByRole("button", { name: "Add Helper" }));
    const { participants } = fake.apiCall("PATCH", url)[0]!.body as { participants: { bot_id: string }[] };
    expect(participants.map((p) => p.bot_id)).toEqual([R, D, "b4", G]);
  });
});

describe("a plan", () => {
  const plan = EXAMPLE.messages[1]!.plan!;
  const plans = `${url}/actions/${plan.id}`;
  /** A controller that answers with what became of the plan, and never sends its message again. */
  const deciding = () => {
    const fake = withGroup({ ...IDLE });
    const become = (change: Partial<GroupPlan>) => (fake.page = { ...fake.page!, messages: [], plans: { 2: { ...plan, ...change } } });
    return fake
      .route("POST /api/v1/bots/groups/:id/actions/:plan/approve", (call: { body?: unknown }) => become({ state: "approved", workflow_id: "w1", schedule: (call.body as { schedule: GroupPlan["schedule"] }).schedule }))
      .route("POST /api/v1/bots/groups/:id/actions/:plan/discard", () => become({ state: "discarded" }));
  };
  const card = () => screen.findByRole("group", { name: "Plan: Weekly summary" });

  it("shows all of it before the yes, and asks who may get the files", async () => {
    const fake = deciding();
    const user = await open(fake);
    const shown = within(await card());
    expect(shown.getByText("Waiting for your yes")).toBeInTheDocument();
    expect(shown.getByText("Every Monday at 09:00 · 2 steps · may read the folder Notes")).toBeInTheDocument();
    await user.click(shown.getByRole("button", { name: "View Automation Plan" }));
    const all = await screen.findByRole("dialog", { name: "Weekly summary" });
    for (const text of ["Write the summary of this week.", "Read the notes of this week.", "Sum them up in ten lines.", "May read the folder. It changes nothing.", "Only writes: no files, no tools."]) expect(within(all).getByText(text)).toBeInTheDocument();
    await user.click(within(all).getByRole("button", { name: "Close" }));
    expect(shown.getByRole("button", { name: "Run Workflow" })).toBeDisabled();
    await user.click(shown.getByRole("checkbox", { name: "What its steps read in the folder may go to Google Gemini" }));
    await user.click(shown.getByRole("button", { name: "Run Workflow" }));
    expect(await shown.findByText("Created and started")).toBeInTheDocument();
    expect(fake.apiCall("POST", `${plans}/approve`).map((c) => c.body)).toEqual([{ schedule: plan.schedule, cloud_consent: true }]);
    expect(shown.queryByRole("button", { name: "Run Workflow" })).toBeNull();
    await user.click(shown.getByRole("button", { name: "Open in Workflows" }));
    expect(await screen.findByRole("heading", { name: "Workflows" })).toBeInTheDocument();
    expect(Object.entries(localStorage).find(([key]) => key.startsWith("lycosa-workflow:"))?.[1]).toBe("w1");
  });

  it("shows a changed schedule before it counts, and sends the one it shows", async () => {
    const fake = deciding();
    const user = await open(fake);
    const shown = within(await card());
    await user.click(shown.getByRole("button", { name: "Edit Schedule" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Edit Schedule" }));
    await user.click(dialog.getByRole("button", { name: "Monday" }));
    expect(dialog.getByText("Choose at least one day.")).toBeInTheDocument();
    expect(dialog.getByRole("button", { name: "Use these times" })).toBeDisabled();
    await user.click(dialog.getByRole("button", { name: "Friday" }));
    await user.click(dialog.getByRole("button", { name: "Use these times" }));
    expect(shown.getByText(/^Every Friday at 09:00/)).toBeInTheDocument();
    expect(fake.apiCall("POST", `${plans}/approve`)).toHaveLength(0);
    await user.click(shown.getByRole("checkbox"));
    await user.click(shown.getByRole("button", { name: "Run Workflow" }));
    await shown.findByText("Created and started");
    expect(fake.apiCall("POST", `${plans}/approve`)[0]!.body).toMatchObject({ schedule: { every_minutes: null, at: "09:00", days: [4] } });
    expect(shown.getByText(/^Every Friday at 09:00/)).toBeInTheDocument();
  });

  it("can start only by hand, and can be discarded", async () => {
    const user = await open(deciding());
    const shown = within(await card());
    await user.click(shown.getByRole("button", { name: "Edit Schedule" }));
    await user.click(await screen.findByRole("checkbox", { name: "It starts by itself" }));
    await user.click(screen.getByRole("button", { name: "Use these times" }));
    expect(shown.getByText(/^Only when you start it/)).toBeInTheDocument();
    await user.click(shown.getByRole("button", { name: "Discard" }));
    expect(await shown.findByText("Discarded")).toBeInTheDocument();
    expect(shown.getAllByRole("button").map((b) => b.textContent)).toEqual(["View Automation Plan"]);
    expect(shown.getByText(/^Every Monday at 09:00/)).toBeInTheDocument(); // as the bot proposed it
  });
});

describe("bots that ask each other", () => {
  it("is a switch in the settings, off at first, and not in the window for a new group", async () => {
    const fake = withGroup(IDLE);
    const user = await open(fake);
    await user.click(await screen.findByRole("button", { name: "Group Settings" }));
    const box = await screen.findByRole("checkbox", { name: /Bots may ask each other/ });
    expect(box).not.toBeChecked();
    await user.click(box);
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(fake.apiCall("PATCH", url)[0]!.body).toMatchObject({ may_ask_each_other: true }));
    await user.click(await screen.findByRole("button", { name: "New Group Chat" }));
    await screen.findByRole("dialog", { name: "New Group Chat" });
    expect(screen.queryByRole("checkbox", { name: /Bots may ask each other/ })).toBeNull();
  });
});

describe("names in a text", () => {
  const bots = [{ bot_id: "1", name: "Research" }, { bot_id: "2", name: "Research Bot" }, { bot_id: "3", name: "محلل" }];
  const found = (text: string) => pieces(text, bots).filter((p) => p.bot).map((p) => p.bot);
  it("follows the controller's rule", () => {
    expect(found("@research bot and @Research, @محلل، ما رأيك؟")).toEqual(["2", "1", "3"]);
    expect(found("me@research.com @Researcher @ Research")).toEqual([]);
    expect(pieces("Hi @Research Bot!", bots).map((p) => p.text).join("")).toBe("Hi @Research Bot!");
  });
  it("lets an Arabic message run from the right behind an English name", () => {
    expect(directionOf("@Research Bot ما الجديد", bots)).toBe("rtl");
    expect(directionOf("@محلل hello", bots)).toBe("ltr");
    expect(directionOf("", bots)).toBe("auto");
  });
  it("knows what is being typed", () => {
    expect(typing("Ask @res", 8)).toEqual({ kind: "@", from: 4, search: "res", rest: null });
    expect(typing("me@res", 6)).toBeNull();
    expect(typing("/st", 3)).toEqual({ kind: "/", from: 0, search: "st", rest: null });
    expect(suggested("bot", bots).map((b) => b.bot_id)).toEqual(["2"]);
    expect(withName("Ask @re now", 4, 7, "Research")).toEqual({ text: "Ask @Research now", cursor: 14 });
  });
});

describe("what is said about the bots", () => {
  it("can be read in every color, dark and light", () => {
    const grounds = { light: ["#ffffff", "#f8fafc"], dark: ["#0f1522", "#161e30"] };
    for (const color of ["#ffff00", "#000000", "#ffffff", "#0000ff", "#d99a2b", "#2ba8a0", "#8e7ce6", "#ff0000", "#777777"])
      for (const theme of ["light", "dark"] as const) for (const ground of grounds[theme]) expect(contrast(readable(color, theme), ground)).toBeGreaterThanOrEqual(4.5);
  });
  it("says only what was counted", () => {
    expect(didLine(null)).toBeNull();
    expect(didLine({ files_read: 1, commands: 2 })).toBe("Ran 2 commands, read 1 file");
    const feed = feedOf({ ...IDLE, messages: [line(1), line(2, { kind: "bot", bot_id: R, name: "A" }), line(3, { kind: "bot", bot_id: R, name: "B", did: { documents: 1 } }), line(4, { kind: "note", bot_id: R, name: "C" }), line(5, { kind: "note" })] });
    expect(feed.map((d) => `${d.bot.name} ${d.text}`)).toEqual(["C didn't answer", "B used 1 document", "A answered"]);
  });
  it("shows the day when it wasn't today", () => {
    expect(shortTime("2026-12-31T09:12:00", new Date("2026-12-31T20:00:00"))).toBe("09:12");
    expect(shortTime("2026-12-30T09:12:00", new Date("2026-12-31T20:00:00"))).toBe("2026-12-30 09:12");
  });
  it("joins new messages without a double, and never leaves a gap", () => {
    const known = { ...IDLE, messages: [line(1), line(2)], older: false };
    expect(joined(known, { ...IDLE, messages: [line(2), line(3)] }).messages.map((m) => m.message_id)).toEqual([1, 2, 3]);
    expect(joined(known, { ...IDLE, messages: [line(9)], older: true })).toMatchObject({ older: true, messages: [{ message_id: 9 }] });
  });
});
