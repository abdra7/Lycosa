// What a model remembers (ADR-092): clearing it, its limit, and one model and mode for all
// agents of a workflow.
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import type { WorkflowAgent } from "../api/agentWorkflows";
import { DEFAULT_CLI_SETTINGS } from "../api/cli";
import { short } from "../features/commands/Memory";
import { signedIn } from "./fakeTransport";
import { renderApp } from "./render";

beforeEach(() => localStorage.clear());

const NOW = "2027-01-01T03:00:00Z";
const tools = (workspace: string | null, mode: "agent" | "autonomous" = "agent") => ({ ...DEFAULT_CLI_SETTINGS, llm_account_id: "a1", model: "flash", agent: { mode, node_id: "n1", workspace, cloud_consent: true } });
const agent = (id: string, name: string, more: Partial<WorkflowAgent> = {}): WorkflowAgent => ({
  id, workspace_id: "w1", name, archived: false, node_id: null, settings: DEFAULT_CLI_SETTINGS, tasks: [], agent: null, created_at: NOW, purpose: "Writes", color: null, depends_on: [], position: null,
  memory: { used: 0, estimated: false, limit: null, since: null }, clears: [], token_limit: null, next_model: null, ...more,
});
const WRITER = agent("a", "Writer", { memory: { used: 465_200, estimated: false, limit: 500_000, since: NOW }, clears: [{ at: NOW, by: "limit", limit: 500_000 }] });
const at_work = (one: WorkflowAgent): WorkflowAgent => ({ ...one, agent: { session_id: "s9", mode: "agent", status: "running", last_error: null } });

async function openBoard(agents: WorkflowAgent[], limit: number | null = null) {
  const state = { agents, limit };
  const fake = signedIn()
    .route("GET /api/v1/cli/workspaces", () => [{ id: "w1", name: "Shop", token_limit: state.limit, created_at: NOW }])
    .route("GET /api/v1/cli/workspaces/:id/board", () => ({ agents: state.agents, run: null }))
    .route("PATCH /api/v1/cli/workspaces/:id", (call: { body?: unknown }) => { state.limit = (call.body as { token_limit: number | null }).token_limit; return {}; })
    .route("PATCH /api/v1/cli/sessions/:id", (call: { body?: unknown }, [id]: string[]) => { state.agents = state.agents.map((a) => (a.id === id ? { ...a, ...(call.body as object) } : a)); return state.agents.find((a) => a.id === id); })
    .route("POST /api/v1/cli/sessions/:id/clear", {}).route("GET /api/v1/agent/sessions/:id/events", []).route("GET /api/v1/agent/sessions/:id/commands", [])
    .route("POST /api/v1/cli/workspaces/:id/clear", { cleared: [], working: [] });
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Workflows" }));
  await screen.findByRole("article", { name: agents[0]!.name });
  return { fake, user };
}

describe("the memory of an agent", () => {
  it("shows on its card and in its chat, and is cleared after a question", async () => {
    const { fake, user } = await openBoard([WRITER]);
    const card = screen.getByRole("article", { name: "Writer" });
    expect(within(card).getByText("465k / 500k")).toBeInTheDocument();
    await user.click(within(card).getByText("Writer"));
    expect(await screen.findByText("Cleared by itself at 500k tokens")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "Settings" }));
    await user.click(screen.getByRole("button", { name: "Clear now" }));
    const dialog = screen.getByRole("dialog", { name: "Clear what Writer remembers?" });
    expect(dialog).toHaveTextContent("Goes: what the model knows of this chat.");
    expect(dialog).toHaveTextContent("Stays: agents, models, modes, folders, connections, settings, files, and all that you see in the chats.");
    await user.click(within(dialog).getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/cli/sessions/a/clear")).toHaveLength(1));
  });

  it("has a limit of its own, the workflow's or none", async () => {
    const { fake, user } = await openBoard([WRITER], 500_000);
    await user.click(within(screen.getByRole("article", { name: "Writer" })).getByText("Writer"));
    await user.click(await screen.findByRole("tab", { name: "Settings" }));
    const choice = () => within(screen.getByRole("group", { name: "Clear it by itself at" }));
    expect(choice().getByRole("button", { name: "Like the workflow (500k)" })).toHaveAttribute("aria-pressed", "true");
    const sent = () => fake.apiCall("PATCH", "/api/v1/cli/sessions/a").map((c) => c.body);
    await user.click(choice().getByRole("button", { name: "Off" }));
    await user.click(choice().getByRole("button", { name: "250k" }));
    await user.type(choice().getByLabelText("Other number of tokens"), "12{Enter}");
    expect(choice().getByText("Write a number from 1,000 to 100,000,000.")).toBeInTheDocument();
    await user.type(choice().getByLabelText("Other number of tokens"), "0,000{Enter}");
    await waitFor(() => expect(sent()).toEqual([{ token_limit: 0 }, { token_limit: 250_000 }, { token_limit: 120_000 }]));
    await user.click(await screen.findByRole("button", { name: "Like the workflow (500k)" }));
    await waitFor(() => expect(sent().at(-1)).toEqual({ token_limit: null }));
  });

  it("is set for the whole workflow, and all are cleared but those at work", async () => {
    const { fake, user } = await openBoard([WRITER, at_work(agent("b", "Coder"))]);
    await user.click(screen.getByRole("button", { name: "Workflow: Shop" }));
    await user.click(screen.getByRole("menuitem", { name: "Memory of its agents…" }));
    await user.click(screen.getByRole("button", { name: "1M" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/workspaces/w1")[0]?.body).toEqual({ token_limit: 1_000_000 }));
    await user.click(screen.getByRole("button", { name: "Clear all now…" }));
    const dialog = screen.getByRole("dialog", { name: "Clear what 2 agents remember?" });
    expect(dialog).toHaveTextContent("Coder works now, so it isn't cleared.");
    await user.click(within(dialog).getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/cli/workspaces/w1/clear")).toHaveLength(1));
  });
});

describe("one model and mode for all agents", () => {
  it("asks once, with every folder, and says what became of each", async () => {
    const all = [agent("a", "Source", { settings: tools("C:\\Work\\reports", "autonomous") }), agent("b", "Coder", { settings: tools("C:\\Work\\site"), next_model: { model: "flash", mode: "autonomous" } }), agent("c", "Planner")];
    const { fake, user } = await openBoard(all);
    fake.route("GET /api/v1/cli/picture-readers/:id", [{ name: "Source", sees: true, goes_to: "Google Gemini" }])
      .route("POST /api/v1/cli/workspaces/:id/model", { changed: [], queued: ["b"], needs_setup: [{ id: "c", why: "It has no computer or folder for its tools yet." }] });
    await user.click(within(screen.getByRole("article", { name: "Source" })).getByText("Source"));
    await user.click(await screen.findByRole("tab", { name: "Settings" }));
    await user.click(screen.getByRole("button", { name: "Copy this model and mode to all agents" }));
    const dialog = screen.getByRole("dialog", { name: "Give all agents the model and mode of Source?" });
    const consent = await within(dialog).findByRole("checkbox", { name: /may go to Google Gemini/ });
    expect(dialog).toHaveTextContent("Mode Autonomous");
    expect(dialog).toHaveTextContent("Coder: C:\\Work\\site");
    expect(dialog).toHaveTextContent("Planner: no folder yet");
    const copy = within(dialog).getByRole("button", { name: "Copy to 2 agents" });
    expect(copy).toBeDisabled();
    await user.click(consent);
    await user.click(copy);
    const result = await screen.findByRole("dialog", { name: "Model and mode copied" });
    expect(fake.apiCall("POST", "/api/v1/cli/workspaces/w1/model")[0]!.body).toEqual({ agent_id: "a", cloud_consent: true });
    expect(result).toHaveTextContent("Coderworks now, and changes with its next turn");
    expect(result).toHaveTextContent("PlannerIt has no computer or folder for its tools yet.");
    await user.click(within(result).getByRole("button", { name: "Set up" }));
    expect(screen.getByRole("dialog", { name: "Settings · Planner" })).toBeInTheDocument();
  });
});

it("writes a number short", () => {
  expect([950, 1_000, 312_480, 1_000_000, 2_500_000].map(short)).toEqual(["950", "1k", "312k", "1M", "2.5M"]);
});
