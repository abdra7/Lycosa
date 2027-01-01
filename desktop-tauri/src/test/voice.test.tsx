// The voice assistant in the app (ADR-095): starting and ending a talk, what the page shows of
// it, and what the assistant does inside Lycosa.

import { readFileSync } from "node:fs";
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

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
    expect(card).toHaveTextContent("Prince needs your yesvoice assistant");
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
    expect(answer.result).toEqual({ page: "nodes", shows: "Nodes\npc online" });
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

describe("Ctrl + N", () => {
  it("opens the window for a new session of the CLI from every page", async () => {
    const fake = ready().route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lab", created_at: "2027-01-01T00:00:00Z" }]).route("GET /api/v1/cli/workspaces/:id/sessions", []);
    renderApp(fake);
    await screen.findByRole("navigation", { name: "Sections" });
    fireEvent.keyDown(window, { key: "n", code: "KeyN", ctrlKey: true });
    expect(await screen.findByRole("dialog", { name: "New session" })).toBeInTheDocument();
  });
});
