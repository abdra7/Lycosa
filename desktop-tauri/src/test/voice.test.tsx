// The voice assistant in the app (ADR-095): starting and ending a talk, what the page shows of
// it, and what the assistant does inside Lycosa.

import { readFileSync } from "node:fs";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import EXAMPLE from "../../../backend/tests/fixtures/bot_group.json";
import { DEFAULT_CLI_SETTINGS } from "../api/cli";
import { SETTINGS } from "../features/settings/pages";
import { SECTIONS } from "../features/shell/sections";
import { forgetVoice } from "../features/voice/settings";
import { meant, PAGES } from "../features/voice/useDeeds";
import { signedIn, type FakeTransport } from "./fakeTransport";
import { openPage, renderApp } from "./render";

const ACCOUNT = { id: "g1", provider: "gemini", provider_name: "Google Gemini", label: "My key", status: "active", usable: true, mine: true };
const model = (id: string, live: boolean) => ({ id, ref: id, provider: "gemini", account_id: "g1", account_label: "My key", display_name: id, capabilities: { live } });
const NODE = { id: "n1", name: "pc", status: "online" };
const bot = (id: string, name: string) => ({ id, name, description: "", instructions: "", icon: "bot", color: null, stopped: false, node_id: null, last_chat: null, chats: 0, created_at: "2027-01-01T00:00:00Z", updated_at: "2027-01-01T00:00:00Z", settings: { agent: { mode: "chat" } } });

const ready = (): FakeTransport => signedIn()
  .route("GET /api/v1/llm/accounts", [ACCOUNT])
  .route("GET /api/v1/llm/providers", [{ id: "gemini", display_name: "Google Gemini", kind: "cloud", auth_methods: ["api_key"], data_notice: "On the free quota, Google uses what you send.", capabilities: {} }])
  .route("GET /api/v1/llm/accounts/:id/models", { models: [model("gemini-9-pro", false), model("gemini-5-live", true), model("gemini-4-live", true)] })
  .route("GET /api/v1/nodes", [NODE])
  .route("GET /api/v1/agent/nodes/:id/workspaces", { workspaces: ["C:\\lab"], tools: [{ id: "run_command", risk: "command" }], browser: { available: false }, commands: {} })
  .route("GET /api/v1/voice", { session_id: null, voices: ["Kore", "Puck"] })
  .route("GET /api/v1/agent/asks", [])
  .on("voice_devices", { inputs: [{ id: "m1", name: "Headset" }], outputs: [] });

/** One workflow, with one agent on its canvas. */
const withWorkflow = () => ready()
  .route("GET /api/v1/cli/workspaces", (call: { query?: [string, string][] }) => (call.query?.[0]?.[1] === "workflow" ? [{ id: "w1", name: "News", created_at: "" }] : []))
  .route("GET /api/v1/cli/workspaces/:id/board", { run: null, agents: [{ id: "a1", workspace_id: "w1", name: "Writer", archived: false, node_id: null, settings: DEFAULT_CLI_SETTINGS, tasks: [], agent: null, created_at: "2027-01-01T00:00:00Z", purpose: null, color: null, depends_on: [], position: null }] })
  .route("GET /api/v1/cli/workspaces/:id/runs", [])
  .route("GET /api/v1/workflows", []);

const spider = () => screen.findByRole("button", { name: /^Prince, the voice assistant/ });
const says = (fake: FakeTransport, event: object) => act(async () => { fake.emit("lycosa://voice", event); await Promise.resolve(); });
const started = (fake: FakeTransport) => fake.called("voice_start").map((c) => (c.args as { start: { wanted: Record<string, unknown> } & Record<string, unknown> }).start);

async function talking(fake: FakeTransport) {
  localStorage.setItem("lycosa_voice", JSON.stringify({ read: ["g1"], languages: ["ar-SA"] }));
  forgetVoice();
  renderApp(fake);
  await waitFor(async () => { fireEvent.click(await spider()); expect(started(fake)).toHaveLength(1); });
  await says(fake, { kind: "state", state: "listening" });
}
/** What the assistant gets back for something that it wants done in the app. */
async function asked(fake: FakeTransport, name: string, args: object) {
  const before = fake.called("voice_answer").length;
  await says(fake, { kind: "app", id: before + 1, name, arguments: args });
  await waitFor(() => expect(fake.called("voice_answer")).toHaveLength(before + 1), { timeout: 5_000 });
  return fake.called("voice_answer")[before]!.args as { id: number; answer: { status: string; result?: unknown; error?: string } };
}

beforeEach(() => { localStorage.clear(); forgetVoice(); });

describe("a talk", () => {
  it("first says what the provider gets, once for each account, and starts only after that", async () => {
    const fake = ready();
    renderApp(fake);
    await waitFor(async () => { fireEvent.click(await spider()); expect(screen.getByRole("dialog", { name: "Before the first talk" })).toBeInTheDocument(); });
    expect(screen.getByText("On the free quota, Google uses what you send.")).toBeInTheDocument();
    expect(started(fake)).toHaveLength(0);
    await userEvent.click(screen.getByRole("button", { name: "Start talking" }));
    await waitFor(() => expect(started(fake)).toHaveLength(1));
    // the one he tried first, his folder, and no dialect that he didn't write
    expect(started(fake)[0]!.wanted).toMatchObject({ account_id: "g1", model: "gemini-4-live", voice: "Kore", manner: "", asks: "risky", node_id: "n1", workspace: "C:\\lab" });
    await says(fake, { kind: "state", state: "ended" });
    fireEvent.click(await spider());
    await waitFor(() => expect(started(fake)).toHaveLength(2));
  });

  it("shows its state and its words, and why it ended", async () => {
    const fake = ready();
    await talking(fake);
    const panel = await screen.findByRole("region", { name: "Talk with Prince" });
    expect(within(panel).getByRole("status")).toHaveTextContent("Listening");
    await says(fake, { kind: "words", by_user: true, text: "Open the bots" });
    await says(fake, { kind: "words", by_user: false, text: "They are open." });
    expect(within(panel).getByText("Open the bots")).toBeInTheDocument();
    expect(within(panel).getByText("They are open.")).toBeInTheDocument();
    await says(fake, { kind: "acts", tool: "open_program" });
    await says(fake, { kind: "state", state: "working" });
    expect(within(panel).getByRole("status")).toHaveTextContent("Opening a program");
    expect(await spider()).toHaveAccessibleName("Prince, the voice assistant, works");
    await says(fake, { kind: "state", state: "ended", why: "The microphone is not connected any more" });
    expect(within(panel).getByRole("alert")).toHaveTextContent("The microphone is not connected any more");
    expect(await spider()).toHaveAccessibleName("Prince, the voice assistant");
  });

  it("is interrupted by a click while it speaks, and ended by a click otherwise", async () => {
    const fake = ready();
    await talking(fake);
    await says(fake, { kind: "state", state: "speaking" });
    fireEvent.click(await spider());
    expect(fake.called("voice_hush")).toHaveLength(1);
    expect(fake.called("voice_stop")).toHaveLength(0);
    await says(fake, { kind: "state", state: "listening" });
    fireEvent.click(await spider());
    expect(fake.called("voice_stop")).toHaveLength(1);
  });

  it("starts and ends with the keys that work in every program", async () => {
    const fake = ready();
    localStorage.setItem("lycosa_voice", JSON.stringify({ read: ["g1"] }));
    forgetVoice();
    renderApp(fake);
    await waitFor(() => expect(fake.called("voice_shortcut").at(-1)?.args).toEqual({ keys: "Ctrl+Shift+Space" }));
    await waitFor(() => { act(() => fake.emit("lycosa://voice-shortcut", null)); expect(started(fake)).toHaveLength(1); });
    await says(fake, { kind: "state", state: "listening" });
    act(() => fake.emit("lycosa://voice-shortcut", null));
    await waitFor(() => expect(fake.called("voice_stop")).toHaveLength(1));
  });

  it("hears of a click on its question, and shows the question on every page", async () => {
    const fake = ready();
    let waits = true;
    const ask = { session_id: "v1", kind: "voice", place_id: "v1", chat_id: null, who: "Prince", place: "", folder: "C:\\lab", computer: "pc", expires_at: null, event: { seq: 2, kind: "approval_requested", payload: { approval_id: "a1", tool: "delete_file", arguments: { path: "old.txt" }, risk: "destructive" }, created_at: "2027-01-01T00:00:00Z" } };
    fake.route("GET /api/v1/agent/asks", () => (waits ? [ask] : [])).route("POST /api/v1/agent/sessions/:id/approvals/:a", () => { waits = false; return {}; });
    await talking(fake);
    await says(fake, { kind: "state", state: "asks" });
    const card = await screen.findByRole("region", { name: "Waiting for you" });
    expect(card).toHaveTextContent("Prince · الأمير needs your yesvoice assistant");
    expect(fake.called("voice_clicked")).toHaveLength(0);
    await userEvent.click(within(card).getByRole("button", { name: "Yes" }));
    await waitFor(() => expect(fake.called("voice_clicked")).toHaveLength(1));
  });
});

describe("the assistant inside Lycosa", () => {
  it("knows every page, and by the same names as the controller", () => {
    const all = [...SECTIONS.map((s) => s.id), ...SETTINGS.flatMap((g) => g.pages.map((p) => p.id))];
    expect(Object.values(PAGES).sort()).toEqual([...all].sort());
    const controller = readFileSync("../backend/app/agent_runtime/voice.py", "utf8");
    const named = /^PAGES = \(([\s\S]*?)^\)/m.exec(controller)![1]!.match(/"(\w+)"/g)!.map((w) => w.slice(1, -1));
    expect(Object.keys(PAGES).sort()).toEqual(named.sort());
  });

  it("finds a thing by a spoken name only when it is clear", () => {
    const all = [{ name: "Report Writer" }, { name: "Writer" }, { name: "News-Bot" }];
    expect(meant(all, "writer")?.name).toBe("Writer");
    expect(meant(all, "news bot")?.name).toBe("News-Bot");
    expect(meant(all, "report")?.name).toBe("Report Writer");
    expect(meant(all, "bot writer")).toBeUndefined();
    expect(meant([{ name: "A 1" }, { name: "A 2" }], "a")).toBeUndefined();
  });

  it("opens a tab by its name, and says which there are", async () => {
    const fake = ready().route("GET /api/v1/bots", []).route("GET /api/v1/bots/groups", []);
    await talking(fake);
    expect((await asked(fake, "open_in_lycosa", { page: "bots", place: "Templates" })).answer.status).toBe("succeeded");
    expect(screen.getByRole("tab", { name: "Templates" })).toHaveAttribute("aria-selected", "true");
    const wrong = (await asked(fake, "open_in_lycosa", { page: "voice_assistant", place: "Engine" })).answer;
    expect(wrong.status).toBe("failed");
    expect(wrong.error).toContain("On this computer");
  });

  it("finds a view in the list beside the page, by its place or as a name (F-68)", async () => {
    const fake = withWorkflow();
    localStorage.setItem("lycosa-workflows-view", "agents");
    await talking(fake);
    const view = async (name: string) => within(await screen.findByRole("region", { name: "Views" })).getByRole("button", { name: new RegExp(`^${name}`) });
    expect((await asked(fake, "open_in_lycosa", { page: "workflows", place: "Canvas" })).answer).toEqual({ status: "succeeded", result: "Canvas is open" });
    expect(await view("Canvas")).toHaveAttribute("aria-current", "page");
    expect((await asked(fake, "open_in_lycosa", { page: "workflows", name: "Steps" })).answer.status).toBe("succeeded");
    expect(await view("Steps")).toHaveAttribute("aria-current", "page");
    expect((await asked(fake, "open_in_lycosa", { page: "workflows", name: "canvas" })).answer.status).toBe("succeeded");
    expect(await view("Canvas")).toHaveAttribute("aria-current", "page");
    expect((await asked(fake, "open_in_lycosa", { page: "workflows", place: "Writer" })).answer.result).toBe("Writer is open");
    expect(await screen.findByRole("complementary", { name: "Agent: Writer" })).toBeInTheDocument();
    const wrong = (await asked(fake, "open_in_lycosa", { page: "workflows", name: "Cooking" })).answer;
    expect(wrong.error).toBe("There is no thing called Cooking. There are: News");
  }, 15_000);

  it("finds it also when the user hid the list, and hides the list again", async () => {
    const fake = withWorkflow();
    localStorage.setItem("lycosa-workflows-view", "steps");
    localStorage.setItem("lycosa_second_panel", "false");
    await talking(fake);
    expect((await asked(fake, "open_in_lycosa", { page: "workflows", place: "Canvas" })).answer.status).toBe("succeeded");
    expect(await screen.findByRole("article", { name: "Writer" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Workflows" })).toBeNull();
    expect(localStorage.getItem("lycosa_second_panel")).toBe("false");
  });

  it.each([
    ["when it may use the computer", "open_program", [[120, 110], [220, 210]]],
    ["and only brings the window to the front otherwise", "read_file", [null, null]],
  ])("leads the mouse to what it opens, %s (F-68)", async (_, tool, leads) => {
    const box = vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      const at = this.getAttribute("data-page") === "workflows" ? 100 : this.textContent === "Canvas" ? 200 : 300;
      return new DOMRect(at, at, 40, 20);
    });
    try {
      const fake = withWorkflow().route("GET /api/v1/agent/nodes/:id/workspaces", { workspaces: ["C:\\lab"], tools: [{ id: tool, risk: "pc" }], browser: { available: false }, commands: {} });
      await talking(fake);
      await waitFor(() => expect(fake.apiCall("GET", "/api/v1/agent/nodes/n1/workspaces")).not.toHaveLength(0));
      await asked(fake, "open_in_lycosa", { page: "workflows", place: "Canvas" });
      expect(fake.called("voice_lead").map((c) => c.args["place"])).toEqual(leads);
    } finally { box.mockRestore(); }
  });

  const pressing = () => ready().route("GET /api/v1/bots", [bot("b1", "News")]).route("GET /api/v1/bots/groups", []).route("GET /api/v1/knowledge/collections", []);

  it("presses a button by its name, and says what it opened (F-70)", async () => {
    const fake = pressing();
    await talking(fake);
    await asked(fake, "open_in_lycosa", { page: "bots", place: "Group Chat" });
    const opened = (await asked(fake, "press_in_lycosa", { button: "new group chat" })).answer as unknown as { status: string; result: { pressed: string; now: { where: string; buttons: string[] } } };
    expect(opened.status).toBe("succeeded");
    expect(opened.result.now.where).toBe("New Group Chat");
    expect(opened.result.now.buttons).toContain("Cancel");
    // the window lies over the page: nothing behind it can be pressed
    const behind = (await asked(fake, "press_in_lycosa", { button: "Go back" })).answer;
    expect(behind.error).toContain("There is no button called Go back in New Group Chat. There are: ");
    await asked(fake, "press_in_lycosa", { button: "Cancel" });
    expect(screen.queryByRole("dialog")).toBeNull();
    // the bars around the page, without the keys in their names
    expect((await asked(fake, "press_in_lycosa", { button: "Hide the list" })).answer.status).toBe("succeeded");
    expect(screen.getByRole("button", { name: "Show the list" })).toBeInTheDocument();
    expect((await asked(fake, "press_in_lycosa", { button: "Go back" })).answer.status).toBe("succeeded");
    // also when it takes the button for a place
    expect((await asked(fake, "open_in_lycosa", { page: "bots", place: "Create a bot" })).answer.status).toBe("succeeded");
    expect(screen.getByRole("dialog", { name: "New Bot" })).toBeInTheDocument();
  }, 20_000);

  it("presses what may change something only after the user's yes to exactly that", async () => {
    const fake = pressing();
    await talking(fake);
    await userEvent.click(screen.getByRole("button", { name: "Account and controllers" }));
    const first = (await asked(fake, "press_in_lycosa", { button: "Sign out" })).answer;
    expect(first.error).toContain('button "Sign out", where "Account and controllers" and changes true');
    expect((await asked(fake, "press_in_lycosa", { button: "Sign out", where: "bots", changes: true })).answer.status).toBe("failed");
    expect(fake.called("session_logout")).toHaveLength(0);
    expect((await asked(fake, "press_in_lycosa", { button: "Sign out", where: "Account and controllers", changes: true })).answer.status).toBe("succeeded");
    expect(fake.called("session_logout")).toHaveLength(1);
  });

  it("never answers a question for the user, creates what it prepared, or changes its own rights", async () => {
    const fake = pressing();
    await talking(fake);
    await asked(fake, "prepare_bot", { name: "News", job: "Find the news" });
    const dialog = await screen.findByRole("dialog", { name: "New Bot" });
    const create = within(dialog).getAllByRole("button").map((b) => b.textContent!).find((name) => /^create/i.test(name))!;
    expect((await asked(fake, "press_in_lycosa", { button: create, where: "New Bot", changes: true })).answer.error).toContain("Only the user presses");
    expect(fake.apiCall("POST", "/api/v1/bots")).toHaveLength(0);
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));

    await asked(fake, "open_in_lycosa", { page: "voice_assistant", place: "On this computer" });
    const right = (await asked(fake, "press_in_lycosa", { button: screen.getByRole("radio", { name: /^Never/ }).closest("label")!.textContent!, where: "voice_assistant", changes: true })).answer;
    expect(right.status).toBe("failed");
    expect(screen.getByRole("radio", { name: /^Never/ })).not.toBeChecked();

    const rows = document.createElement("div");
    rows.innerHTML = '<div class="cli-approval"><button>Approve</button></div>';
    await openPage("Bots");
    document.querySelector("main")!.append(rows);
    expect((await asked(fake, "press_in_lycosa", { button: "Approve", where: "bots", changes: true })).answer.error).toBe("Only the user presses Approve. Tell them where it is");
  }, 20_000);

  const waiting = (id: string, more: object = {}) => ({ session_id: "g1", kind: "agent", place_id: "w1", chat_id: "a1", who: "Writer", place: "News", folder: "C:\\lab", computer: "pc", expires_at: null, event: { seq: 2, kind: "approval_requested", payload: { approval_id: id, tool: "run_command", risk: "command", arguments: { command: "curl x" }, cwd: ".", suggestions: ["curl *"], ...more }, created_at: "2027-01-01T00:00:00Z" } });

  it.each([["Yes", "yes", { decision: "approve" }], ["No", "no", { decision: "reject" }], ["Always", "always", { decision: "approve", remember: true }]])("presses %s on the card of an agent, by the user's own word (ADR-103)", async (button, said, sent) => {
    let asks = [waiting("p1")];
    const fake = pressing().route("GET /api/v1/agent/asks", () => asks).route("POST /api/v1/agent/sessions/:id/approvals/:a", () => { asks = []; return {}; });
    await talking(fake);
    const card = await screen.findByRole("region", { name: "Waiting for you" });
    const read = ((await asked(fake, "press_in_lycosa", { button: "Hide the list" })).answer.result as { now: { waits_for_the_user: { says: string; buttons: string[] } } }).now;
    expect(read.waits_for_the_user.says).toContain("Writer needs your yes");
    expect(read.waits_for_the_user.buttons).toEqual(expect.arrayContaining(["Yes", "No", "Always for curl *", "Hide this card"]));
    const posts = () => fake.apiCalls.filter((c) => c.method === "POST" && c.path.includes("/approvals/"));
    // one that has only just come was not what he said it to
    expect((await asked(fake, "press_in_lycosa", { button, said })).answer.error).toContain("has only just come");
    card.dataset["since"] = "1";
    // without his word, and with another one, nothing is pressed
    expect((await asked(fake, "press_in_lycosa", { button: read.waits_for_the_user.buttons.find((b) => b.startsWith(button))!, changes: true, where: "nodes" })).answer.error).toBe("Only the user's own words press this");
    expect(posts()).toHaveLength(0);
    expect((await asked(fake, "press_in_lycosa", { button, said })).answer.status).toBe("succeeded");
    await waitFor(() => expect(posts().map((c) => c.body)).toEqual([expect.objectContaining(sent)]));
  }, 20_000);

  it("presses what only opens on that card, and hides it", async () => {
    const fake = pressing().route("GET /api/v1/agent/asks", [waiting("p1"), waiting("p2")]);
    await talking(fake);
    await screen.findByRole("region", { name: "Waiting for you" });
    expect((await asked(fake, "press_in_lycosa", { button: "The next question" })).answer.status).toBe("succeeded");
    expect(screen.getByRole("region", { name: "Waiting for you" })).toHaveTextContent("2 of 2");
    await asked(fake, "press_in_lycosa", { button: "Hide this card" });
    await asked(fake, "press_in_lycosa", { button: "Hide this card" });
    expect(screen.queryByRole("region", { name: "Waiting for you" })).toBeNull();
    expect((await asked(fake, "press_in_lycosa", { button: "Yes", said: "yes" })).answer.error).toBe("No card waits for the user now");
  }, 20_000);

  it("knows the buttons of a workflow: its list, its agents and a new node", async () => {
    const fake = withWorkflow();
    await talking(fake);
    await asked(fake, "open_in_lycosa", { page: "workflows" });
    await screen.findByRole("article", { name: "Writer" });
    // an agent opens, and the list by the words of its title; neither changes anything
    expect((await asked(fake, "press_in_lycosa", { button: "Writer" })).answer.status).toBe("succeeded");
    expect(await screen.findByRole("complementary", { name: "Agent: Writer" })).toBeInTheDocument();
    expect((await asked(fake, "press_in_lycosa", { button: "another workflow" })).answer.status).toBe("succeeded");
    expect(screen.getByRole("menu", { name: "Workflow: News" })).toBeInTheDocument();
    expect((await asked(fake, "press_in_lycosa", { button: "News" })).answer.status).toBe("succeeded");
    expect((await asked(fake, "press_in_lycosa", { button: "Node" })).answer.status).toBe("succeeded");
    const dialog = await screen.findByRole("dialog");
    // its boxes have names too; nothing is saved by writing
    const named = (await asked(fake, "type_in_lycosa", { box: "Name", text: "Checker" })).answer as unknown as { status: string; result: { now: { boxes: string[] } } };
    expect(named.status).toBe("succeeded");
    expect(within(dialog).getByRole("textbox", { name: "Name" })).toHaveValue("Checker");
    expect((await asked(fake, "type_in_lycosa", { box: "Price", text: "1" })).answer.error).toContain("There is no box called Price");
    expect(fake.apiCalls.filter((c) => c.method !== "GET" && c.path.includes("/cli/"))).toHaveLength(0);
  }, 20_000);

  it("ticks the consent of a planned workflow in a group, only after the user's yes to it", async () => {
    const page = EXAMPLE as { group: { id: string }; messages: { plan?: { name: string } | null }[] };
    const fake = ready().route("GET /api/v1/bots", []).route("GET /api/v1/bots/groups", [page.group]).route("GET /api/v1/bots/groups/:id", page);
    await talking(fake);
    await asked(fake, "open_in_lycosa", { page: "bots", place: "Group Chat" });
    const box = await screen.findByRole("checkbox", { name: /^What its steps read in the folder may go to/ });
    const run = () => screen.getByRole("button", { name: "Run Workflow" });
    expect(run()).toBeDisabled();
    const first = (await asked(fake, "press_in_lycosa", { button: "the checkbox" })).answer;
    expect(first.error).toContain("and consent true: Lycosa asks them then");
    const name = /button "([^"]+)"/.exec(first.error!)![1]!;
    expect((await asked(fake, "press_in_lycosa", { button: name, where: "bots", changes: true })).answer.status).toBe("failed");
    expect(box).not.toBeChecked();
    const ticked = (await asked(fake, "press_in_lycosa", { button: name, where: "bots", consent: true })).answer.result as { now: { checkboxes: unknown[] } };
    expect(box).toBeChecked();
    expect(ticked.now.checkboxes).toContainEqual({ name, ticked: true });
    expect(run()).toBeEnabled();
  }, 20_000);

  it("creates the workflow that it planned itself only after a yes of its own", async () => {
    const fake = pressing();
    await talking(fake);
    await asked(fake, "propose_workflow", { name: "News", text: "Do it", steps: [{ name: "Writer", job: "Write", folder: "none" }], schedule: null });
    const dialog = await screen.findByRole("dialog", { name: "News" });
    within(dialog).getByRole("button", { name: "Create" }).removeAttribute("disabled");
    expect((await asked(fake, "press_in_lycosa", { button: "Create", where: "News", changes: true })).answer.error).toContain("consent true");
    expect((await asked(fake, "press_in_lycosa", { button: "Cancel" })).answer.status).toBe("succeeded");
    expect(fake.apiCall("POST", "/api/v1/cli/workspaces/from-plan")).toHaveLength(0);
  }, 20_000);

  it("adds an agent to the open workflow, and writes to one", async () => {
    const made: { body?: unknown }[] = [];
    const writer = { id: "a1", workspace_id: "w1", name: "Writer", archived: false, node_id: null, settings: { ...DEFAULT_CLI_SETTINGS, route: "default", model: "m1" }, tasks: [], agent: null, created_at: "2027-01-01T00:00:00Z", purpose: null, color: null, depends_on: [], position: null };
    const fake = withWorkflow()
      .route("GET /api/v1/cli/workspaces/:id/board", () => ({ run: null, agents: [writer, ...made.map((m) => ({ ...writer, ...(m.body as object), id: "a2" }))] }))
      .route("POST /api/v1/cli/workspaces/:id/sessions", (call: { body?: unknown }) => { made.push(call); return { ...writer, ...(call.body as object), id: "a2" }; })
      .route("POST /api/v1/cli/sessions/:id/tasks", { id: "t1", status: "succeeded", result: { output: "Done so" }, queued_at: "2027-01-01T00:00:00Z", payload: {} });
    await talking(fake);
    const added = (await asked(fake, "create_in_lycosa", { what: "agent", name: "Checker", about: "Checks it", after: "writer" })).answer;
    expect(added.result).toContain("Checker is on the canvas of News and open");
    expect(made[0]!.body).toMatchObject({ name: "Checker", purpose: "Checks it", depends_on: ["a1"], settings: { route: "default", model: "m1", agent: { mode: "chat" } } });
    expect(await screen.findByRole("complementary", { name: "Agent: Checker" })).toBeInTheDocument();
    expect((await asked(fake, "write_to", { what: "agent", name: "writer", text: "Go" })).answer.result).toEqual({ answer: "Done so" });
    expect(await screen.findByRole("complementary", { name: "Agent: Writer" })).toBeInTheDocument();
    expect((await asked(fake, "write_to", { what: "agent", name: "Cook", text: "Go" })).answer.error).toContain("There is no agent called Cook. There are: Writer, Checker");
  }, 20_000);

  it("calls the hidden left bar with the mouse at its edge", async () => {
    const box = vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      const at = this.classList.contains("bar-edge") ? 0 : this.getAttribute("data-page") === "knowledge" ? 50 : 300;
      return new DOMRect(at, 100, 8, 20);
    });
    try {
      localStorage.setItem("lycosa_left_bar", JSON.stringify({ state: "hidden" }));
      const fake = pressing().route("GET /api/v1/agent/nodes/:id/workspaces", { workspaces: ["C:\\lab"], tools: [{ id: "open_program", risk: "pc" }], browser: { available: false }, commands: {} })
        .on("voice_lead", ({ place }: Record<string, unknown>) => { if (place && (place as number[])[0] === 4) fireEvent.mouseEnter(document.querySelector(".bar-edge")!); });
      await talking(fake);
      await asked(fake, "open_in_lycosa", { page: "knowledge" });
      expect(fake.called("voice_lead").map((c) => c.args["place"])).toEqual([[4, 110], [54, 110]]);
    } finally { box.mockRestore(); }
  });

  it("has an Arabic name too", async () => {
    await talking(ready());
    expect((await spider()).title).toMatch(/^Prince · الأمير, the voice assistant/);
  });

  it("makes a collection with a name that Lycosa can use, and opens it", async () => {
    const made: unknown[] = [];
    const fake = ready().route("GET /api/v1/knowledge/collections", () => made)
      .route("POST /api/v1/knowledge/collections", (call: { body?: unknown }) => { const c = { id: "c1", document_count: 0, ...(call.body as object) }; made.push(c); return c; })
      .route("GET /api/v1/knowledge/collections/:id/documents", []);
    await talking(fake);
    expect((await asked(fake, "create_in_lycosa", { what: "collection", name: "My recipes!", about: "Food" })).answer.result).toBe("The collection My-recipes is open");
    expect(fake.apiCall("POST", "/api/v1/knowledge/collections")[0]!.body).toEqual({ name: "My-recipes", description: "Food" });
    expect(await screen.findByRole("heading", { name: "My-recipes" })).toBeInTheDocument();
    const arabic = (await asked(fake, "create_in_lycosa", { what: "collection", name: "وصفات" })).answer;
    expect(arabic.status).toBe("failed");
  });

  it("makes a group of the bots that were named, and never of a wrong one", async () => {
    const fake = ready().route("GET /api/v1/bots", [bot("b1", "Writer"), bot("b2", "Critic")]).route("GET /api/v1/bots/groups", [])
      .route("POST /api/v1/bots/groups", () => ({ group: { id: "g9", name: "Team" }, messages: [] }));
    await talking(fake);
    const wrong = (await asked(fake, "create_in_lycosa", { what: "group", name: "Team", bots: ["Writer", "Painter"] })).answer;
    expect(wrong.error).toBe("There is no bot called Painter. There are: Writer, Critic");
    expect(fake.apiCall("POST", "/api/v1/bots/groups")).toHaveLength(0);
    await asked(fake, "create_in_lycosa", { what: "group", name: "Team", bots: ["writer", "critic"] });
    expect(fake.apiCall("POST", "/api/v1/bots/groups")[0]!.body).toMatchObject({ name: "Team", participants: [{ bot_id: "b1" }, { bot_id: "b2" }] });
  });

  it("writes to a bot in the user's words and gives its answer back", async () => {
    const task = { id: "t1", type: "chat", status: "succeeded", payload: { prompt: "Hi" }, result: { output: "Hello from the writer" }, queued_at: "2027-01-01T00:00:00Z" };
    const fake = ready().route("GET /api/v1/bots", [bot("b1", "Writer")]).route("GET /api/v1/bots/groups", [])
      .route("POST /api/v1/cli/workspaces/:id/sessions", { id: "s1" }).route("POST /api/v1/cli/sessions/:id/tasks", task);
    await talking(fake);
    const { answer } = await asked(fake, "write_to", { what: "bot", name: "writer", text: "Hi" });
    expect(answer.result).toEqual({ answer: "Hello from the writer" });
    expect(fake.apiCall("POST", "/api/v1/cli/sessions/s1/tasks")[0]!.body).toMatchObject({ prompt: "Hi" });
  });

  it("only fills in the form of a new bot", async () => {
    const fake = ready().route("GET /api/v1/bots", []);
    await talking(fake);
    await asked(fake, "prepare_bot", { name: "News", job: "Find the news of today" });
    const dialog = await screen.findByRole("dialog", { name: "New Bot" });
    expect(within(dialog).getByLabelText("Name")).toHaveValue("News");
    expect(within(dialog).getByLabelText("What should this bot do?")).toHaveValue("Find the news of today");
    expect(fake.apiCall("POST", "/api/v1/bots")).toHaveLength(0);
  });

  it("reads the open page", async () => {
    const fake = ready();
    await talking(fake);
    Object.defineProperty(document.querySelector("main")!, "innerText", { configurable: true, value: "Nodes\npc online" });
    const { answer } = await asked(fake, "read_lycosa", {});
    expect(answer.result).toMatchObject({ page: "nodes", shows: "Nodes\npc online", buttons: expect.arrayContaining(["Hide the list", "Add node", "Settings"]) });
  });
});

describe("its settings", () => {
  const open = async (fake: FakeTransport) => { renderApp(fake); await openPage("Voice assistant"); await screen.findByRole("heading", { name: "Voice assistant" }); };

  it("starts without a dialect, and keeps what the user writes", async () => {
    await open(ready());
    const field = screen.getByLabelText("How it speaks");
    expect(field).toHaveValue("");
    expect(field).not.toHaveAttribute("placeholder");
    fireEvent.change(field, { target: { value: "Short and calm" } });
    expect(JSON.parse(localStorage.getItem("lycosa_voice")!)).toMatchObject({ manner: "Short and calm" });
  });

  it("never asks only after a warning", async () => {
    await open(ready());
    await userEvent.click(screen.getByRole("tab", { name: "On this computer" }));
    expect(screen.getByRole("radio", { name: /^Only before deleting/ })).toBeChecked();
    await userEvent.click(screen.getByRole("radio", { name: /^Never/ }));
    await userEvent.click(within(screen.getByRole("dialog", { name: "Never ask?" })).getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("radio", { name: /^Only before deleting/ })).toBeChecked();
    await userEvent.click(screen.getByRole("radio", { name: /^Never/ }));
    await userEvent.click(screen.getByRole("button", { name: "Never ask" }));
    expect(screen.getByRole("radio", { name: /^Never/ })).toBeChecked();
  });

  it("says when another program has the keys", async () => {
    const fake = ready();
    localStorage.setItem("lycosa_voice", JSON.stringify({ keys: false }));
    forgetVoice();
    await open(fake);
    fake.on("voice_shortcut", () => { throw { kind: "invalid", message: "Another program uses Ctrl+Shift+Space already" }; });
    await userEvent.click(screen.getByRole("switch", { name: "Keys in every program" }));
    expect(await screen.findByText(/Another program uses Ctrl\+Shift\+Space already/)).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Keys in every program" })).not.toBeChecked();
  });

  it("says what is missing without an account", async () => {
    await open(signedIn().route("GET /api/v1/voice", { session_id: null, voices: [] }));
    expect(await screen.findByText(/Connect Google Gemini first/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Talk now" })).toBeDisabled();
  });
});

describe("three parts instead of a live model (ADR-099)", () => {
  const GROQ = { ...ACCOUNT, id: "q1", provider: "groq", provider_name: "Groq", label: "Free key" };
  const part = (id: string, capabilities: object) => ({ ...model(id, false), account_id: "q1", account_label: "Free key", capabilities });
  const ORPHEUS = "canopylabs/orpheus-arabic-saudi";
  const both = (voices: object[] = []) => ready()
    .route("GET /api/v1/llm/accounts", [ACCOUNT, GROQ])
    .route("GET /api/v1/llm/accounts/q1/models", { models: [part("whisper-large-v3", { hears: true, chat: false }), part("whisper-large-v3-turbo", { hears: true, chat: false }), part("llama-9", {}), part("no-tools", { tool_calling: false }), part(ORPHEUS, { reads_aloud: true, chat: false })] })
    .route("GET /api/v1/voice", { session_id: null, voices: ["Kore", "Puck"], readers: { [ORPHEUS]: ["fahad", "noura"] } })
    .on("voice_devices", { inputs: [], outputs: [], voices });
  const NAAYF = { id: "v1", name: "Microsoft Naayf", language: "ar-SA" };
  const saved = (more: object) => { localStorage.setItem("lycosa_voice", JSON.stringify({ languages: ["ar-SA", "en-US"], ...more })); forgetVoice(); };
  const open = async (fake: FakeTransport) => { renderApp(fake); await openPage("Voice assistant"); await screen.findByRole("heading", { name: "Voice assistant" }); };

  it("are chosen one by one, and every account is read about before the first talk", async () => {
    const fake = both([NAAYF]);
    saved({});
    await open(fake);
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "How it works" }), "parts");
    // Whisper that is small and fast comes first
    await waitFor(() => expect(screen.getByRole("combobox", { name: "It hears with" })).toHaveValue("q1 whisper-large-v3-turbo"));
    expect(screen.getByText("Choose below which model thinks.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Talk now" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "It thinks with" }));
    const list = await screen.findByRole("listbox", { name: "Models" });
    expect(within(list).queryByText("no-tools")).not.toBeInTheDocument();
    expect(within(list).queryByText("whisper-large-v3")).not.toBeInTheDocument();
    await userEvent.click(within(list).getByText("gemini-9-pro"));
    expect(screen.getByText(/This computer has no voice for American English/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Talk now" }));
    for (const name of ["Groq", "Google Gemini"]) {
      expect(await screen.findByText(new RegExp(`what you say goes to ${name}`))).toBeInTheDocument();
      expect(started(fake)).toHaveLength(0);
      await userEvent.click(screen.getByRole("button", { name: "Start talking" }));
    }
    await waitFor(() => expect(started(fake)).toHaveLength(1));
    expect(started(fake)[0]!.wanted).toMatchObject({ account_id: "g1", model: "gemini-9-pro", parts: { ear: { account_id: "q1", model: "whisper-large-v3-turbo" }, reads: null } });
    expect(started(fake)[0]).toMatchObject({ reader: null });
  });

  it("speak with the voice of a provider where this computer has none", async () => {
    const fake = both();
    saved({ way: "parts", brain: { account: "q1", model: "llama-9", effort: null }, read: ["q1", "g1"] });
    await open(fake);
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Its voice" })).toHaveValue("fahad"));
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Its voice" }), "noura");
    await userEvent.click(screen.getByRole("button", { name: "Talk now" }));
    await waitFor(() => expect(started(fake)).toHaveLength(1));
    expect(started(fake)[0]!.wanted).toMatchObject({ parts: { reads: { account_id: "q1", model: ORPHEUS, voice: "noura" } } });
  });

  it("come by themselves when no account has a live model", async () => {
    const fake = both([NAAYF]).route("GET /api/v1/llm/accounts", [GROQ]);
    saved({});
    await open(fake);
    await waitFor(() => expect(screen.getByRole("combobox", { name: "How it works" })).toHaveValue("parts"));
  });

  it("say what went wrong, and the talk goes on", async () => {
    const fake = both([NAAYF]);
    await talking(fake);
    const panel = await screen.findByRole("region", { name: "Talk with Prince" });
    await says(fake, { kind: "trouble", text: "The provider rate-limited the request" });
    expect(within(panel).getByRole("alert")).toHaveTextContent("rate-limited");
    await says(fake, { kind: "words", by_user: true, text: "Again" });
    expect(within(panel).queryByRole("alert")).not.toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "End the talk" })).toBeInTheDocument();
  });
});

describe("“Hey Prince” (ADR-100)", () => {
  const wakes = (fake: FakeTransport) => fake.called("voice_wake").map((c) => (c.args as { on: boolean }).on);

  it("is off until the user turns it on, starts a talk, and never listens during one", async () => {
    const fake = ready();
    localStorage.setItem("lycosa_voice", JSON.stringify({ read: ["g1"] }));
    forgetVoice();
    renderApp(fake);
    await openPage("Voice assistant");
    const toggle = await screen.findByRole("switch", { name: "“Hey Prince”" });
    expect(toggle).not.toBeChecked();
    expect(wakes(fake)).not.toContain(true);
    await userEvent.click(toggle);
    await waitFor(() => expect(toggle).toBeChecked());
    await waitFor(() => { act(() => fake.emit("lycosa://voice-wake", null)); expect(started(fake)).toHaveLength(1); });
    await says(fake, { kind: "state", state: "listening" });
    await waitFor(() => expect(wakes(fake).at(-1)).toBe(false));
    act(() => fake.emit("lycosa://voice-wake", null));
    expect(fake.called("voice_stop")).toHaveLength(0);
    await says(fake, { kind: "state", state: "ended" });
    await waitFor(() => expect(wakes(fake).at(-1)).toBe(true));
  });

  it("says why this computer can't, and stays off", async () => {
    const fake = ready();
    renderApp(fake);
    await openPage("Voice assistant");
    fake.on("voice_wake", () => { throw { kind: "invalid", message: "Windows needs its English speech for this" }; });
    await userEvent.click(await screen.findByRole("switch", { name: "“Hey Prince”" }));
    expect(await screen.findByText(/Windows needs its English speech for this/)).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "“Hey Prince”" })).not.toBeChecked();
  });
});

describe("Ctrl + N", () => {
  it("opens the window for a new session of the CLI from every page", async () => {
    const fake = ready().route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lab", created_at: "2027-01-01T00:00:00Z" }]).route("GET /api/v1/cli/workspaces/:id/sessions", []);
    renderApp(fake);
    await screen.findByRole("navigation", { name: "Sections" });
    fireEvent.keyDown(window, { key: "n", code: "KeyN", ctrlKey: true });
    expect(await screen.findByRole("dialog", { name: "New session" })).toBeInTheDocument();
  });
});
