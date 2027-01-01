// What a / in a box does (ADR-091): Lycosa's commands, the provider's, and a text that only
// begins like one.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import example from "../../../backend/tests/fixtures/bot_group.json";
import type { GroupPage } from "../api/botGroups";
import { DEFAULT_CLI_SETTINGS, type CliSession, type CliSettings } from "../api/cli";
import { fit, fitting, isCommand, typing } from "../components/message/typing";
import { forgetStash } from "../components/message/stash";
import { drafts } from "../features/bots/groups/useGroup";
import { signedIn, type FakeTransport } from "./fakeTransport";
import { renderApp } from "./render";

beforeEach(() => { forgetStash(); drafts.clear(); });

const NOW = "2027-01-01T03:00:00Z";
const account = (id: string, provider_name: string, changes: object = {}) => ({ id, provider: id, provider_name, label: provider_name, is_local: false, usable: true, status: "active", auth_method: "api_key", ...changes });
const ACCOUNTS = [account("claude", "Claude plan", { auth_method: "node_sign_in" }), account("gemini", "Google Gemini", { label: "Work" })];
const MODELS: Record<string, object[]> = {
  claude: [{ id: "opus", display_name: "Claude Opus 5.6", effort_levels: ["low", "high"] }, { id: "sonnet", display_name: "Claude Sonnet 5.6", effort_levels: ["low"] }],
  gemini: [{ id: "flash", display_name: "Gemini Flash", capabilities: { vision: true } }],
};
const NODE = { id: "n1", name: "ABD-PC", status: "online" };
const claude = { ...DEFAULT_CLI_SETTINGS, llm_account_id: "claude", model: "opus" };
const session = (settings: CliSettings = claude): CliSession => ({ id: "s1", workspace_id: "w1", name: "Lab", archived: false, node_id: null, settings, tasks: [], agent: null, created_at: NOW });

async function openCli(one = session(), more: (f: FakeTransport) => unknown = () => {}) {
  let now = one;
  const fake = signedIn()
    .route("GET /api/v1/cli/workspaces", (call: { query?: [string, string][] }) => (call.query?.length ? [{ id: "wf", name: "Shop", created_at: NOW }] : [{ id: "w1", name: "Lab", created_at: NOW }, { id: "w2", name: "Home", created_at: NOW }]))
    .route("GET /api/v1/cli/workspaces/:id/sessions", (_: unknown, [id]: string[]) => (id === "w1" ? [now] : [{ ...now, id: "s9", workspace_id: "w2", name: "Old one" }]))
    .route("PATCH /api/v1/cli/sessions/:id", (call: { body?: unknown }) => { now = { ...now, ...(call.body as object) }; return now; })
    .route("GET /api/v1/llm/accounts", ACCOUNTS)
    .route("GET /api/v1/llm/accounts/:id/models", (_: unknown, [id]: string[]) => ({ models: MODELS[id!] }))
    .route("GET /api/v1/llm/accounts/:id/commands", (_: unknown, [id]: string[]) => (id === "claude" ? [{ name: "usage", description: "Show plan limits" }] : []))
    .route("GET /api/v1/nodes", [NODE]).route("GET /api/v1/nodes/:id/models", { runtimes: [{ name: "ollama", models: [{ name: "qwen3:8b", can_chat: true, tools: true }] }] });
  more(fake);
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "CLI" }));
  return { fake, user, box: await screen.findByLabelText<HTMLTextAreaElement>("Command for Lab") };
}
const names = () => screen.queryAllByRole("option").filter((o) => o.className === "choice").map((o) => within(o).getByText(/.+/, { selector: "strong" }).textContent);

describe("the commands", () => {
  it("come in two groups, and the keys choose", async () => {
    const { user, box } = await openCli();
    await user.type(box, "/");
    const own = await screen.findByRole("group", { name: "Claude plan" });
    await within(own).findByText("/effort");
    expect(names()).toEqual(["/model", "/new", "/clear", "/search", "/routine", "/attach", "/effort", "/usage"]);
    await user.keyboard("{ArrowDown}{ArrowUp}{ArrowUp}");
    expect(screen.getByRole("option", { selected: true, name: /usage/ })).toBeInTheDocument();
    await user.type(box, "rtn");
    expect(names()).toEqual(["/routine"]); // its letters in order
    await user.keyboard("{Escape}");
    expect(names()).toEqual([]);
    expect(box).toHaveValue("/rtn"); // the text stays
  });

  it("a new model changes the chat, and the next / has the commands of its provider", async () => {
    const { fake, user, box } = await openCli();
    await user.type(box, "see this /mod");
    await user.keyboard("{Enter}");
    expect(box).toHaveValue("/model ");
    await user.type(box, "gem");
    await within(await screen.findByRole("group", { name: "Google Gemini · Work" })).findByText("Gemini Flash");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/s1")[0]?.body).toMatchObject({ node_id: null, settings: { llm_account_id: "gemini", model: "flash", route: null } }));
    expect(box).toHaveValue("");
    expect(await screen.findByText("Gemini Flash answers from now on")).toBeInTheDocument();
    await user.type(box, "/");
    await waitFor(() => expect(names()).toEqual(["/model", "/new", "/clear", "/search", "/routine", "/attach"]));
  });

  it("offers the models of the computers too, and keeps how much it thinks where the model has it", async () => {
    const { fake, user, box } = await openCli(session({ ...claude, reasoning_effort: "low" }));
    await user.type(box, "/model ");
    await within(await screen.findByRole("group", { name: "ABD-PC" })).findByText("qwen3:8b");
    expect(screen.getByRole("option", { name: /Claude Opus 5.6 now/ })).toBeInTheDocument();
    await user.click(screen.getByRole("option", { name: /Sonnet/ }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/s1")[0]?.body).toMatchObject({ settings: { model: "sonnet", reasoning_effort: "low" } }));
    await user.type(box, "/model qwen{Enter}");
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/s1")[1]?.body).toMatchObject({ node_id: "n1", settings: { llm_account_id: null, provider: "ollama", model: "qwen3:8b", reasoning_effort: null } }));
  });

  it("an agent with a folder asks before its files go to another provider", async () => {
    const tools = { ...claude, agent: { mode: "agent" as const, node_id: "n1", workspace: "C:\\Work", cloud_consent: true } };
    const { fake, user, box } = await openCli(session(tools));
    await user.type(box, "/model flash");
    await screen.findByRole("option", { name: /Gemini Flash/ });
    await user.keyboard("{Enter}");
    const question = await screen.findByRole("dialog", { name: "Use Gemini Flash?" });
    expect(question).toHaveTextContent("Files the agent reads in C:\\Work, and pictures of web pages it opens, may be sent to Google Gemini.");
    await user.click(within(question).getByRole("button", { name: "Cancel" }));
    expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/s1")).toEqual([]);
  });

  it("asks the provider's own program, and shows what it says", async () => {
    const { user, box, fake } = await openCli(undefined, (f) => f.route("POST /api/v1/llm/accounts/:id/commands/:name", { text: "Current session: 27% used" }));
    await user.type(box, "/usa");
    await screen.findByRole("option", { name: /usage/ });
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("dialog", { name: "Claude plan · /usage" })).toHaveTextContent("Current session: 27% used");
    expect(fake.apiCall("POST", "/api/v1/cli/sessions/s1/tasks")).toEqual([]);
  });

  it("one that doesn't exist is never sent, and with a space before it, it is text", async () => {
    const { fake, user, box } = await openCli(undefined, (f) => f.route("POST /api/v1/cli/sessions/:id/tasks", { id: "t1", status: "succeeded", payload: { prompt: "/sumary" }, result: { output: "ok" }, queued_at: NOW, finished_at: NOW, executions: [] }));
    await user.type(box, "/sumary{Enter}");
    expect(await screen.findByText(/There is no command \/sumary/)).toHaveTextContent("To send it as text, put a space before it.");
    expect(screen.getByRole("button", { name: "Send to Lab" })).toBeDisabled();
    await user.type(box, " all{Enter}");
    expect(fake.apiCall("POST", "/api/v1/cli/sessions/s1/tasks")).toEqual([]);
    await user.clear(box);
    await user.type(box, " /sumary{Enter}");
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/cli/sessions/s1/tasks")[0]?.body).toEqual({ prompt: "/sumary" }));
  });

  it("finds words in the chats, and opens the one that has them", async () => {
    const found = [{ kind: "session", place_id: "w2", place: "Home", session_id: "s9", chat: "Old one", archived: false, mine: true, text: "the invoice of May", at: NOW }];
    const { fake, user, box } = await openCli(undefined, (f) => f.route("GET /api/v1/cli/search", found));
    await user.type(box, "/search invoice");
    await user.click(await screen.findByRole("option", { name: /Home · Old one.*You: the invoice of May/ }));
    expect(await screen.findByRole("region", { name: "Old one" })).toBeInTheDocument();
    expect(fake.apiCall("GET", "/api/v1/cli/search")).toHaveLength(1); // not with every letter
  });

  it("starts a workflow with the same question as its own page", async () => {
    const board = { agents: [{ ...session(), id: "a1", name: "Writer", depends_on: [], branches: {}, block: null }], run: null };
    const { fake, user, box } = await openCli(undefined, (f) => f.route("GET /api/v1/cli/workspaces/:id/board", board).route("POST /api/v1/cli/workspaces/:id/runs", { id: "r1" }));
    await user.type(box, "/routine shop");
    await screen.findByRole("option", { name: "Shop" });
    await user.keyboard("{Enter}");
    const dialog = await screen.findByRole("dialog", { name: "Run Shop" });
    await user.type(within(dialog).getByLabelText("What should they do?"), "/no command here");
    await user.click(within(dialog).getByRole("button", { name: "Run" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/cli/workspaces/wf/runs")[0]?.body).toEqual({ input: "/no command here" }));
  });

  it("a group has its own, and no /model: each bot has its model", async () => {
    const page = { ...(example as unknown as GroupPage), question: null };
    renderApp(signedIn().route("GET /api/v1/bots/groups", [page.group]).route("GET /api/v1/bots", []).route("GET /api/v1/bots/groups/:id", page));
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Bots" }));
    await user.click(await screen.findByRole("tab", { name: /Group Chat/ }));
    await user.type(await screen.findByRole("combobox", { name: /^Message to/ }), "/");
    expect(names().slice(-4)).toEqual(["/settings", "/search", "/routine", "/attach"]);
  });
});

describe("what is typed", () => {
  it("is a command only where a word begins", () => {
    expect(typing("/", 1)).toMatchObject({ kind: "/", from: 0, search: "", rest: null });
    expect(typing("see /mo", 7)).toMatchObject({ kind: "/", from: 4, search: "mo", rest: null });
    expect(typing("/model op", 9)).toMatchObject({ search: "model", rest: "op" });
    expect(typing("/model ", 7)).toMatchObject({ search: "model", rest: "" });
    for (const text of ["see /model op", "1/2", "/etc/hosts", "C:/Work", "and/or"]) expect(typing(text, text.length)).toBeNull();
    expect(["/new", "/x y", " /x", "/etc/hosts is it", "/", "1/2"].map(isCommand)).toEqual([true, true, false, false, true, false]);
  });
  it("finds the best first", () => {
    expect(fitting("e", ["attach", "clear", "effort"], (t) => t)).toEqual(["effort", "clear"]);
    expect([fit("mdl", "model"), fit("x", "model")]).toEqual([2, null]);
  });
});
