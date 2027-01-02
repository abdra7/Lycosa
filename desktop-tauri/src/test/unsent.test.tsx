// What was typed and not sent stays (F-67): on another page, in another chat, and after a restart.
import "fake-indexeddb/auto";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import example from "../../../backend/tests/fixtures/bot_group.json";
import { DEFAULT_CLI_SETTINGS, type CliSession } from "../api/cli";
import { work } from "../components/message/store";
import { forgetUnsent } from "../components/message/unsent";
import { signedIn, type FakeTransport } from "./fakeTransport";
import { openPage, renderApp } from "./render";

const NOW = "2027-01-01T03:00:00Z";
const session = (id: string, name: string, changes: Partial<CliSession> = {}): CliSession => ({ id, workspace_id: "w1", name, archived: false, node_id: null, settings: DEFAULT_CLI_SETTINGS, tasks: [], agent: null, created_at: NOW, ...changes });
const bot = { id: "b1", name: "Support", description: "", icon: "chat", color: "#5b8def", instructions: "", settings: DEFAULT_CLI_SETTINGS, node_id: null, stopped: false, created_at: NOW, chat_count: 1, last_chat: session("c1", "First chat") };
const group = { ...example, question: null, group: { ...example.group, members: example.group.members.map((m) => ({ ...m, state: "running" })) } };

const controller = (): FakeTransport => signedIn()
  .route("GET /api/v1/cli/workspaces", (call: { query?: [string, string][] }) => (call.query?.[0]?.[1] === "workflow" ? [{ id: "wf", name: "Shop", created_at: NOW }] : [{ id: "w1", name: "Lab", created_at: NOW }]))
  .route("GET /api/v1/cli/workspaces/:id/sessions", () => [session("s1", "Lab")])
  .route("GET /api/v1/cli/workspaces/:id/runs", [])
  .route("GET /api/v1/cli/workspaces/:id/board", { agents: [{ ...session("a1", "Planner", { workspace_id: "wf" }), purpose: "", color: null, depends_on: [], position: null, block: null }], run: null })
  .route("GET /api/v1/bots", [bot])
  .route("GET /api/v1/bots/groups", [group.group])
  .route("GET /api/v1/bots/groups/:id", group)
  .route("GET /api/v1/bots/:id", (_: unknown, [id]: string[]) => (id === "groups" ? [group.group] : { bot, chats: [{ id: "c1", name: "First chat", used_at: NOW, working: false, waiting: false }], chat: bot.last_chat }));

const PLACES: { place: string; open: (user: ReturnType<typeof userEvent.setup>) => Promise<unknown>; box: () => Promise<HTMLElement> }[] = [
  { place: "the CLI", open: () => openPage("CLI"), box: () => screen.findByLabelText("Command for Lab") },
  { place: "a bot", open: async (user) => { await openPage("Bots"); await user.click(await screen.findByRole("button", { name: "Support" })); }, box: () => screen.findByLabelText("Message to Support") },
  { place: "an agent of a workflow", open: () => openPage("Workflows"), box: () => screen.findByLabelText("Prompt for Planner") },
  { place: "a group of bots", open: async (user) => { await openPage("Bots"); await user.click(await screen.findByRole("tab", { name: /Group Chat/ })); }, box: () => screen.findByLabelText(/Message to Weekly/) },
];

describe.each(PLACES)("what was typed in $place", ({ open, box }) => {
  it("is still there after another page", async () => {
    renderApp(controller());
    const user = userEvent.setup();
    await open(user);
    await user.type(await box(), "half a sentence");
    await openPage("Nodes");
    await screen.findByRole("heading", { name: "Nodes", level: 1 });
    await open(user);
    expect(await box()).toHaveValue("half a sentence");
  });

  it("is still there after Lycosa was closed", async () => {
    await work("lycosa-unsent", "readwrite", (t) => t.clear()); // of the place before
    const first = renderApp(controller());
    const user = userEvent.setup();
    await open(user);
    await user.type(await box(), "for tomorrow");
    window.dispatchEvent(new Event("pagehide"));
    first.unmount();
    // written, however busy this computer is
    await waitFor(async () => expect(JSON.stringify(await work<unknown[]>("lycosa-unsent", "readonly", (t) => t.getAll()))).toContain("for tomorrow"), { timeout: 5_000 });
    forgetUnsent(); // the memory of the window is gone
    renderApp(controller());
    await open(user);
    const now = await box();
    await waitFor(() => expect(now).toHaveValue("for tomorrow"));
  });
});
