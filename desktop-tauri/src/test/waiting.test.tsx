// Writing while something works, and putting drafts aside (ADR-089), in every chat.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import example from "../../../backend/tests/fixtures/bot_group.json";
import type { GroupPage } from "../api/botGroups";
import { DEFAULT_CLI_SETTINGS, type CliSession } from "../api/cli";
import type { Waiting } from "../api/waiting";
import { forgetStash } from "../components/message/stash";
import { drafts } from "../features/bots/groups/useGroup";
import { apiError, signedIn, type FakeTransport } from "./fakeTransport";
import { renderApp } from "./render";

beforeEach(() => { forgetStash(); drafts.clear(); });

const NOW = "2027-01-01T03:00:00Z";
const TOOLS = { ...DEFAULT_CLI_SETTINGS, llm_account_id: "a1", model: "m", agent: { mode: "agent" as const, node_id: "n1", workspace: "C:\\lab", cloud_consent: true } };
const session = (changes: Partial<CliSession> = {}): CliSession => ({ id: "s1", workspace_id: "w1", name: "Lab", archived: false, node_id: null, settings: DEFAULT_CLI_SETTINGS, tasks: [], agent: null, created_at: NOW, ...changes });
const working = { session_id: "g1", mode: "agent" as const, status: "running" as const, last_error: null };
const waits = (changes: Partial<Waiting> = {}): Waiting => ({ id: "q1", text: "then the next", steer: false, held: false, problem: null, created_at: NOW, ...changes });

async function openCli(one: CliSession, more: (f: FakeTransport) => unknown = () => {}) {
  const fake = signedIn().route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lab", created_at: NOW }]).route("GET /api/v1/cli/workspaces/:id/sessions", () => [{ ...one }]).route("GET /api/v1/agent/sessions/:id/events", []);
  more(fake);
  const { client } = renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "CLI" }));
  return { fake, user, client, box: await screen.findByLabelText<HTMLTextAreaElement>("Command for Lab") };
}

describe("writing while it works", () => {
  it("Enter puts a message in the queue, and Ctrl + Enter tells the agent now", async () => {
    const { fake, user, box } = await openCli(session({ settings: TOOLS, agent: working }), (f) => f.route("POST /api/v1/waiting", waits()));
    await user.type(box, "next one{Enter}");
    await user.type(box, "shorter{Control>}{Enter}{/Control}");
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/waiting").map((c) => c.body)).toEqual([{ session_id: "s1", text: "next one" }, { session_id: "s1", text: "shorter", steer: true }]));
    expect(box).toHaveValue("");
    await user.type(box, "x");
    expect(screen.getByText("tell it now", { exact: false })).toBeInTheDocument();
  });

  it("shows a turn of a waiting message that was over between two looks", async () => {
    const one = session({ settings: TOOLS, agent: { ...working, status: "idle", events: 2 } });
    const said: unknown[] = [];
    const { client } = await openCli(one, (f) => f.route("GET /api/v1/agent/sessions/:id/events", () => [...said]));
    said.push({ seq: 2, kind: "assistant", payload: { text: "All done." }, created_at: NOW });
    one.agent = { ...one.agent!, events: 3 }; // idle before, and idle again
    await client.invalidateQueries({ queryKey: ["cli"] });
    expect(await screen.findByText("All done.")).toBeInTheDocument();
  });

  it("gives the text back when it can't wait", async () => {
    const { user, box } = await openCli(session({ settings: TOOLS, agent: working }), (f) => f.route("POST /api/v1/waiting", () => { throw apiError(409, "20 messages wait here already."); }));
    await user.type(box, "one more{Enter}");
    expect(await screen.findByText(/20 messages wait/)).toBeInTheDocument();
    expect(box).toHaveValue("one more");
  });

  it("shows what waits and why, sends it after a stop, and takes it back into the box whole", async () => {
    const one = session({ settings: TOOLS, agent: { ...working, status: "stopped" }, waiting: [waits({ held: true }), waits({ id: "q2", text: "read me", steer: true }), waits({ id: "q3", text: "no", held: true, problem: "This bot is stopped." })] });
    const { fake, user, box } = await openCli(one, (f) => f.route("POST /api/v1/waiting/:id/send", waits()).route("DELETE /api/v1/waiting/:id", { text: "then [pasted-text-1.txt]", attachments: [{ name: "pasted-text-1.txt", text: "long" }] }));
    const list = within(await screen.findByRole("group", { name: "Messages that wait" }));
    expect(list.getByText("Waits, because you stopped the agent")).toBeInTheDocument();
    expect(list.getByText("Waiting to be read")).toBeInTheDocument();
    expect(list.getByText("This bot is stopped.")).toBeInTheDocument();
    await user.click(list.getAllByRole("button", { name: "Send now" })[0]!);
    expect(fake.apiCall("POST", "/api/v1/waiting/q1/send")).toHaveLength(1);
    await user.type(box, "something else");
    await user.click(list.getAllByRole("button", { name: "Change it" })[1]!);
    await waitFor(() => expect(box.value).toMatch(/^then .*pasted.text.1/));
    await user.click(screen.getByRole("button", { name: "Stash 1" })); // what was in the box isn't lost
    expect(screen.getByText("something else")).toBeInTheDocument();
  });

  it("works in a group, where the next bot reads it", async () => {
    const page = { ...(example as unknown as GroupPage), question: null, waiting: [waits()] };
    const fake = signedIn().route("GET /api/v1/bots/groups", [page.group]).route("GET /api/v1/bots", []).route("GET /api/v1/bots/groups/:id", page).route("POST /api/v1/waiting", waits());
    renderApp(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Bots" }));
    await user.click(await screen.findByRole("tab", { name: /Group Chat/ }));
    expect(await screen.findByText("Next, when the group is done")).toBeInTheDocument();
    await user.type(screen.getByRole("combobox"), "only 2026{Control>}{Enter}{/Control}");
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/waiting")[0]?.body).toEqual({ group_id: page.group.id, text: "only 2026", steer: true }));
  });
});

describe("the stash", () => {
  const aside = "{Control>}[KeyS]{/Control}";

  it("puts a draft aside with its pasted text, and brings the last one back", async () => {
    const { user, box } = await openCli(session());
    await user.type(box, "see ");
    await user.paste("x".repeat(5_000));
    await user.keyboard(aside);
    expect(box).toHaveValue("");
    await user.type(box, `second${aside}`);
    expect(screen.getByRole("button", { name: "Stash 2" })).toBeInTheDocument();
    await user.keyboard(aside);
    expect(box).toHaveValue("second");
    await user.clear(box);
    await user.keyboard(aside);
    expect(box.value).toMatch(/^see .*pasted.text.1/);
    expect(screen.queryByRole("button", { name: /Stash/ })).toBeNull();
  });

  it("is one list for all chats, with arrows and a delete", async () => {
    const fake = signedIn().route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Shop", created_at: NOW }]).route("GET /api/v1/cli/workspaces/:id/sessions", [session()]).route("GET /api/v1/cli/workspaces/:id/runs", [])
      .route("GET /api/v1/cli/workspaces/:id/board", { agents: [{ ...session({ id: "n1", name: "Planner" }), purpose: "", color: null, depends_on: [], position: null, block: null }], run: null });
    renderApp(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "CLI" }));
    const box = await screen.findByLabelText("Command for Lab");
    await user.type(box, `one${aside}two${aside}`);
    await user.click(screen.getByRole("button", { name: "Workflows" }));
    await user.click(await screen.findByLabelText("Prompt for Planner"));
    await user.click(screen.getByRole("button", { name: "Stash 2" }));
    await user.keyboard("{ArrowDown}{Enter}");
    expect(screen.getByLabelText("Prompt for Planner")).toHaveValue("one");
    await user.click(screen.getByRole("button", { name: "Stash 1" }));
    await user.click(screen.getByRole("button", { name: "Delete this draft" }));
    expect(screen.queryByRole("group", { name: "Stash" })).toBeNull();
  });

  it("holds 20, and says so without losing the next one", async () => {
    const { user, box } = await openCli(session());
    for (let n = 0; n < 20; n++) await user.type(box, `${n}${aside}`);
    await user.type(box, `too many${aside}`);
    expect(await screen.findByText(/The stash holds 20 drafts/)).toBeInTheDocument();
    expect(box).toHaveValue("too many");
  });
});
