import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { DEFAULT_CLI_SETTINGS, sessionTokens, type CliSession, type CliSettings, type CliWorkspace } from "../api/cli";
import type { ApiCall } from "../ipc/transport";
import type { TaskInfo } from "../api/types";
import { apiError, signedIn } from "./fakeTransport";
import { openPage, openSteps, renderApp } from "./render";

const workspace: CliWorkspace = { id: "w1", name: "Lycosa", created_at: "2026-11-06T10:00:00Z" };
const makeSession = (id = "s1", name = "Session 1"): CliSession => ({ id, workspace_id: "w1", name, archived: false, node_id: null, settings: { ...DEFAULT_CLI_SETTINGS }, tasks: [], agent: null, created_at: "2026-11-06T10:00:00Z" });
const answer = (id: string, prompt: string): TaskInfo => ({ id, type: "general", status: "succeeded", queued_at: "2026-11-06T10:00:00Z", payload: { prompt }, result: { output: `Answer: ${prompt}`, usage: { total_tokens: 124 } } });

function setupCli(initial = [makeSession()], initialWorkspaces = [workspace]) {
  let sessions = initial;
  let workspaces = initialWorkspaces;
  const fake = signedIn()
    .route("GET /api/v1/cli/workspaces", () => structuredClone(workspaces))
    .route("POST /api/v1/cli/workspaces", (call: ApiCall) => {
      const { name } = call.body as { name: string };
      if (workspaces.some((w) => w.name.toLowerCase() === name.toLowerCase())) throw apiError(409, "A workspace with this name already exists");
      const next = { ...workspace, id: `w${workspaces.length + 1}`, name }; workspaces = [...workspaces, next]; return next;
    })
    .route("GET /api/v1/cli/workspaces/:id/sessions", (_call: ApiCall, [id]: string[]) => structuredClone(sessions.filter((s) => s.workspace_id === id)))
    .route("POST /api/v1/cli/workspaces/:id/sessions", (call: ApiCall, [id]: string[]) => {
      const body = call.body as { name: string; settings: CliSettings };
      const next = { ...makeSession(`s${sessions.length + 1}`, body.name), workspace_id: id!, settings: body.settings }; sessions = [...sessions, next]; return next;
    })
    .route("PATCH /api/v1/cli/sessions/:id", (call: ApiCall, [id]: string[]) => {
      const next = { ...sessions.find((s) => s.id === id)!, ...call.body as Partial<CliSession> };
      sessions = sessions.map((s) => s.id === id ? next : s); return structuredClone(next);
    })
    .route("DELETE /api/v1/cli/sessions/:id", (_call: ApiCall, [id]: string[]) => { sessions = sessions.filter((s) => s.id !== id); return null; })
    .route("POST /api/v1/cli/sessions/:id/tasks", (call: ApiCall, [id]: string[]) => {
      const task = answer(`t${Date.now()}`, (call.body as { prompt: string }).prompt);
      sessions = sessions.map((s) => s.id === id ? { ...s, tasks: [...s.tasks, task] } : s); return task;
    });
  return { fake, sessions: () => sessions };
}

const openCli = async () => userEvent.setup().click(await screen.findByRole("button", { name: "CLI" }));
const menuAction = async (name: string | RegExp, of = "Workspace and session actions") => {
  const user = userEvent.setup();
  await user.click(screen.getByRole("button", { name: of }));
  await user.click(screen.getByRole("menuitem", { name }));
};
const list = () => within(screen.getByRole("navigation", { name: "Sessions" }));
const openSession = async (name: string) => userEvent.setup().click(list().getByRole("button", { name: new RegExp(`^${name} ·`) }));

describe("CLI sessions", () => {
  it("creates real workspaces and sessions, preselects the default route, and runs through the session API", async () => {
    const { fake } = setupCli([], []);
    fake.route("GET /api/v1/llm/routing", { purposes: ["default"], personal: [{ purpose: "default", scope: "personal", chain: [{ account_id: "a1", model: "m" }] }], deployment: [] });
    renderApp(fake); await openCli(); const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add workspace" }));
    await user.type(screen.getByLabelText("Workspace name"), "Product");
    await user.click(screen.getByRole("button", { name: "Create" }));
    await screen.findByText("Start your first session");
    await user.click(screen.getAllByRole("button", { name: "New session" })[0]!);
    await user.type(screen.getByLabelText("Session name"), "Login");
    await user.click(screen.getByRole("button", { name: "Create" }));
    const command = await screen.findByLabelText("Command for Login");
    expect(fake.apiCall("POST", "/api/v1/cli/workspaces/w1/sessions")[0]!.body).toMatchObject({ name: "Login", settings: { route: "default" } });
    await user.type(command, "Find the login component"); await user.click(screen.getByRole("button", { name: "Send to Login" }));
    expect(await screen.findByText("Answer: Find the login component")).toBeInTheDocument();
    expect(fake.apiCall("POST", "/api/v1/cli/sessions/s1/tasks")[0]!.body).toEqual({ prompt: "Find the login component" });
    await user.click(screen.getByRole("button", { name: /^Show the cards at the right/ }));
    expect(screen.getByRole("region", { name: "This session" })).toHaveTextContent("Tokens124");
  });

  it("returns a refused instruction to the box", async () => {
    const { fake } = setupCli();
    fake.route("POST /api/v1/cli/sessions/:id/tasks", () => { throw apiError(422, "Selected node is unavailable"); });
    renderApp(fake); await openCli(); const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Command for Session 1"), "Keep my instruction");
    await user.click(screen.getByRole("button", { name: "Send to Session 1" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Selected node is unavailable");
    expect(screen.getByLabelText("Command for Session 1")).toHaveValue("Keep my instruction");
  });

  it("shows one session at a time, and the others go on working", async () => {
    const { fake } = setupCli([{ ...makeSession(), used_at: "2026-11-07T10:00:00Z" }, makeSession("s2", "Session 2")]);
    let finish!: (task: TaskInfo) => void;
    fake.route("POST /api/v1/cli/sessions/s1/tasks", () => new Promise<TaskInfo>((resolve) => { finish = resolve; }));
    renderApp(fake); await openCli(); const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Command for Session 1"), "Slow job"); // the one used last
    await user.click(screen.getByRole("button", { name: "Send to Session 1" }));
    expect(screen.getByLabelText("Command for Session 1")).toBeEnabled(); // the next message can be written
    expect(screen.getByRole("button", { name: "Settings for Session 1" })).toBeDisabled();
    await openSession("Session 2");
    expect(screen.queryByLabelText("Command for Session 1")).toBeNull();
    expect(list().getByRole("button", { name: /^Session 1 ·/ })).toHaveAccessibleDescription("Working");
    await user.type(screen.getByLabelText("Command for Session 2"), "Quick job");
    await user.click(screen.getByRole("button", { name: "Send to Session 2" }));
    expect(await screen.findByText("Answer: Quick job")).toBeInTheDocument();
    await act(async () => finish(answer("t1", "Slow job")));
    await waitFor(() => expect(list().getByRole("button", { name: /^Session 1 ·/ })).not.toHaveAccessibleDescription("Working"));
  });

  it("says so when a session that isn't open any more was refused, and keeps its instruction", async () => {
    const { fake } = setupCli([{ ...makeSession(), used_at: "2026-11-07T10:00:00Z" }, makeSession("s2", "Session 2")]);
    let refuse!: (error: unknown) => void;
    fake.route("POST /api/v1/cli/sessions/s1/tasks", () => new Promise((_, reject) => { refuse = reject; }));
    renderApp(fake); await openCli(); const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Command for Session 1"), "Slow job{Enter}");
    await openSession("Session 2");
    await act(async () => refuse(apiError(422, "No model there")));
    expect(await screen.findByText("Session 1: No model there")).toBeInTheDocument();
    await openSession("Session 1");
    expect(screen.getByLabelText("Command for Session 1")).toHaveValue("Slow job");
  });

  it("puts those that wait for the user first, finds by name, and comes back to the one that was open", async () => {
    const asks = { session_id: "ag", mode: "agent" as const, status: "awaiting_approval" as const, last_error: null };
    const { fake } = setupCli([{ ...makeSession("s1", "Old one"), used_at: "2026-11-01T10:00:00Z" }, { ...makeSession("s2", "Waiting one"), agent: asks, used_at: "2026-11-01T09:00:00Z" }, { ...makeSession("s3", "New one"), used_at: new Date().toISOString() }]);
    fake.route("GET /api/v1/agent/sessions/:id/events", []);
    renderApp(fake); await openCli(); const user = userEvent.setup();
    await screen.findByLabelText("Command for New one");
    const groups = list().getAllByRole("region").map((g) => [g.getAttribute("aria-label"), within(g).getAllByRole("button", { name: / ·/ }).map((b) => b.textContent!.split(" ·")[0])]);
    expect(groups).toEqual([["Needs you", ["Waiting one"]], ["Today", ["New one"]], ["Earlier", ["Old one"]]]);
    await user.keyboard("{Escape}");
    await user.type(screen.getByRole("searchbox", { name: "Search sessions" }), "old{Enter}");
    expect(await screen.findByLabelText("Command for Old one")).toBeInTheDocument();
    await openPage("Nodes"); await screen.findByRole("heading", { name: "Nodes", level: 1 });
    await openCli();
    expect(await screen.findByLabelText("Command for Old one")).toBeInTheDocument();
  });

  it("archives multiple sessions, restores them, and confirms deletion without affecting task history", async () => {
    const { fake, sessions } = setupCli([makeSession(), makeSession("s2", "Session 2")]);
    renderApp(fake); await openCli(); await screen.findByLabelText("Command for Session 1"); const user = userEvent.setup();
    await menuAction("Archive sessions…");
    await user.click(screen.getByRole("checkbox", { name: "Session 1" })); await user.click(screen.getByRole("checkbox", { name: "Session 2" }));
    await user.click(screen.getByRole("button", { name: "Archive selected" }));
    await screen.findByText("Start your first session"); expect(sessions().every((s) => s.archived)).toBe(true);
    await user.click(screen.getByRole("button", { name: "Archived (2)" }));
    await openSession("Session 1");
    expect(screen.queryByLabelText("Command for Session 1")).not.toBeInTheDocument();
    expect(screen.getByText("This session is archived.")).toBeInTheDocument();
    await menuAction("Restore sessions…"); await user.click(screen.getByRole("checkbox", { name: "Session 1" }));
    await user.click(screen.getByRole("button", { name: "Restore selected" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(await screen.findByLabelText("Command for Session 1")).toBeInTheDocument();
    await menuAction("Archive", "Actions for Session 1");
    await user.click(await screen.findByRole("button", { name: "Restore it" }));
    await screen.findByLabelText("Command for Session 1");
    await menuAction("Delete…", "Actions for Session 1");
    await user.click(screen.getByRole("button", { name: "Cancel" })); expect(fake.apiCall("DELETE", "/api/v1/cli/sessions/s1")).toHaveLength(0);
    await menuAction("Delete…", "Actions for Session 1");
    await user.click(screen.getByRole("button", { name: "Delete session" }));
    await waitFor(() => expect(fake.apiCall("DELETE", "/api/v1/cli/sessions/s1")).toHaveLength(1));
  });

  it("saves account/model and knowledge settings, rejecting an API account with no model", async () => {
    const accounts = [
      { id: "a1", provider: "openai", provider_name: "OpenAI", label: "Work", usable: true, auth_method: "api_key", status: "active" },
      { id: "c1", provider: "claude_subscription", provider_name: "Claude subscription", label: "My Claude", usable: true, auth_method: "node_sign_in", status: "active", node_name: "desk" },
    ];
    const { fake } = setupCli([{ ...makeSession(), node_id: "n1" }]); fake.route("GET /api/v1/llm/accounts", accounts)
      .route("GET /api/v1/knowledge/collections", [{ id: "k1", name: "docs", embedding_backend: "keyword" }]);
    renderApp(fake); await openCli(); const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Settings for Session 1" }));
    await user.selectOptions(screen.getByLabelText("Route"), "account:a1");
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Enter the model to use with Work.");
    await user.selectOptions(screen.getByLabelText("Route"), "account:c1");
    expect(screen.getByText(/Runs Claude Code on desk/)).toBeInTheDocument();
    expect(await screen.findByRole("option", { name: "Collection: docs" })).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Knowledge"), "docs");
    expect(screen.getByText("Leave blank to search the collection for each prompt.")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Knowledge query (optional)"), "auth");
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/s1")[0]!.body).toMatchObject({ node_id: null, settings: { llm_account_id: "c1", model: "default", knowledge_query: "auth", knowledge_collection: "docs" } }));
  });

  it("keeps a timeout instruction visible while the controller may still be running it", async () => {
    const { fake } = setupCli(); fake.route("POST /api/v1/cli/sessions/:id/tasks", () => { throw { kind: "unreachable", base_url: "http://controller", message: "timeout" }; });
    renderApp(fake); await openCli(); const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Command for Session 1"), "Long job"); await user.click(screen.getByRole("button", { name: "Send to Session 1" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("the task may still be running");
    expect(screen.getByText("Long job")).toBeInTheDocument();
  });

  it("reconciles a timed-out submission with its newly polled task, even after an identical earlier instruction", async () => {
    const initial = { ...makeSession(), tasks: [answer("old", "Repeat")] };
    const { fake } = setupCli([initial]);
    fake.route("POST /api/v1/cli/sessions/:id/tasks", () => { throw { kind: "unreachable", base_url: "http://controller", message: "timeout" }; });
    const { client } = renderApp(fake); await openCli(); const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Command for Session 1"), "Repeat"); await user.click(screen.getByRole("button", { name: "Send to Session 1" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("the task may still be running");
    expect(screen.getAllByText("Repeat")).toHaveLength(2);
    fake.route("GET /api/v1/cli/workspaces/:id/sessions", [{ ...initial, tasks: [...initial.tasks, answer("recovered", "Repeat")] }]);
    await act(async () => { await client.invalidateQueries({ queryKey: ["cli"] }); });
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    expect(screen.getAllByText("Repeat")).toHaveLength(2);
    expect(screen.getAllByText("Answer: Repeat")).toHaveLength(2);
  });

  it("switches between server-backed workspaces and rejects duplicate workspace names", async () => {
    const { fake } = setupCli([makeSession(), { ...makeSession("s2", "Research session"), workspace_id: "w2" }], [workspace, { ...workspace, id: "w2", name: "Research" }]);
    renderApp(fake); await openCli(); const user = userEvent.setup(); await screen.findByLabelText("Command for Session 1");
    await user.click(screen.getByRole("button", { name: "Open: Session 1, workspace: Lycosa" }));
    await user.click(screen.getByRole("menuitemradio", { name: "Research" }));
    expect(await screen.findByLabelText("Command for Research session")).toBeInTheDocument();
    expect(screen.queryByLabelText("Command for Session 1")).not.toBeInTheDocument();
    await menuAction("Add workspace…");
    await user.type(screen.getByLabelText("Workspace name"), "research"); await user.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already exists");
  });

  it("preserves task history with execution trace and Phantom entry", async () => {
    const { fake } = setupCli(); fake.route("GET /api/v1/tasks", [{ id: "t", type: "coding", status: "failed", queued_at: "", payload: { prompt: "fix it" }, error: "all nodes failed", executions: [{ node_id: "n1", attempt: 1, status: "failed", error: "timeout" }] }]);
    fake.route("GET /api/v1/phantom/capabilities", { enabled: false, models: [] });
    renderApp(fake); await openCli(); await screen.findByLabelText("Command for Session 1");
    await menuAction("Task history");
    expect(await screen.findByText("failed · coding · 1 attempt(s)")).toBeInTheDocument();
    expect(screen.getByText("attempt 1: failed — timeout")).toBeInTheDocument();
    await userEvent.setup().click(within(screen.getByRole("dialog")).getByRole("button", { name: "Close" }));
    await menuAction("Phantom task (no history)");
    expect(await screen.findByText("Ask the controller administrator to configure an isolated local model.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run Phantom" })).toBeDisabled();
  });

  it("shows a recoverable backend-load error and does not substitute demo sessions", async () => {
    const { fake } = setupCli(); fake.route("GET /api/v1/cli/workspaces", () => { throw apiError(503, "Controller upgrading"); });
    renderApp(fake); await openCli(); expect(await screen.findByRole("alert")).toHaveTextContent("Controller upgrading");
    expect(screen.queryByLabelText("Command for Session 1")).not.toBeInTheDocument();
    fake.route("GET /api/v1/cli/workspaces", [workspace]); await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByLabelText("Command for Session 1")).toBeInTheDocument();
  });

  it("uses reported token usage instead of a fabricated model-size badge", () => {
    expect(sessionTokens(makeSession())).toBeNull();
    expect(sessionTokens({ ...makeSession(), tasks: [answer("t1", "one"), answer("t2", "two")] })).toBe(248);
  });
});

describe("the agent inside CLI sessions (Sprint 17 §13)", () => {
  const LAB = "/home/me/lab";
  const toolSettings = (mode: "plan" | "agent" | "autonomous" = "agent"): CliSettings => ({ ...DEFAULT_CLI_SETTINGS, llm_account_id: "c1", model: "default", agent: { mode, node_id: "n1", workspace: LAB, cloud_consent: true } });
  const agentSession = (status: NonNullable<CliSession["agent"]>["status"] = "idle"): CliSession => ({ ...makeSession(), settings: toolSettings(), agent: { session_id: "ag1", mode: "agent", status, last_error: null } });
  const at = (minute: number) => `2026-12-15T10:${String(minute).padStart(2, "0")}:00Z`;
  const CLAUDE = { id: "c1", provider: "claude_subscription", provider_name: "Claude subscription", label: "My Claude", usable: true, auth_method: "node_sign_in", status: "active", node_name: "desk", is_local: false };

  it("has no separate Agent screen", async () => {
    const { fake } = setupCli(); renderApp(fake);
    await screen.findByRole("button", { name: "CLI" });
    expect(screen.queryByRole("button", { name: "Agent" })).not.toBeInTheDocument();
  });

  it("sets a tool mode, computer, allowed folder and cloud consent in the session settings", async () => {
    const { fake } = setupCli();
    fake.route("GET /api/v1/llm/accounts", [CLAUDE])
      .route("GET /api/v1/nodes", [{ id: "n1", name: "Desk", status: "online" }])
      .route("GET /api/v1/agent/nodes/:id/workspaces", { workspaces: [LAB], tools: [], commands: {} });
    renderApp(fake); await openCli(); const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Settings for Session 1" }));
    await user.selectOptions(screen.getByLabelText("Mode"), "agent");
    expect(screen.getByText(/Choose the computer whose own model the agent uses/)).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Route"), "account:c1");
    expect(screen.getByText(/Your Claude plan works through JSON tool calls/)).toBeInTheDocument();
    expect(await screen.findByDisplayValue(LAB)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("runs in the cloud");
    // his yes covers pictures too, so the words beside it say so (Sprint 23)
    expect(screen.getByRole("checkbox", { name: /runs in the cloud/ })).toHaveAccessibleName(/pictures of web pages it opens, may be sent to the provider/);
    expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/s1")).toHaveLength(0);
    await user.click(screen.getByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/s1")[0]!.body).toMatchObject({
      node_id: null,
      settings: { llm_account_id: "c1", model: "default", agent: { mode: "agent", node_id: "n1", workspace: LAB, cloud_consent: true } },
    }));
  });

  it("leaves out the models that can't chat, in the settings and where a model is chosen (F-66)", async () => {
    const listed = (id: string, name: string, capabilities: object, more: object = {}) => ({ id, ref: `g1:${id}`, provider: "gemini", account_id: "g1", account_label: "Mine", display_name: name, capabilities, ...more });
    const { fake } = setupCli([{ ...makeSession(), settings: { ...DEFAULT_CLI_SETTINGS, llm_account_id: "g1", model: "flash" } }]);
    fake.route("GET /api/v1/llm/accounts", [{ id: "g1", provider: "gemini", provider_name: "Google Gemini", label: "Mine", usable: true, auth_method: "api_key", status: "active", is_local: false }])
      .route("GET /api/v1/llm/accounts/:id/models", { models: [listed("flash", "Flash", { chat: true }, { effort_levels: ["low", "high"] }), listed("other", "Other", {}), listed("live", "Live", { chat: false, live: true }), listed("speech", "Speech", { chat: false })] })
      .route("PATCH /api/v1/cli/sessions/:id", (call: { body?: unknown }) => ({ ...makeSession(), ...(call.body as object) }));
    renderApp(fake);
    const user = userEvent.setup();
    await openPage("CLI");
    await user.click(await screen.findByRole("button", { name: /^Model of Session 1/ }));
    const picker = await screen.findByRole("dialog", { name: "Choose a model" });
    await within(picker).findByRole("option", { name: "Flash" });
    expect(within(picker).getAllByRole("option").map((o) => o.textContent)).toEqual(["Flash", "Other"]);
    await user.type(within(picker).getByLabelText("Search models"), "oth{Enter}");
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/s1")[0]!.body).toMatchObject({ settings: { llm_account_id: "g1", model: "other" } }));
    // how much it thinks stands below the one that is used now
    await user.click(screen.getByRole("button", { name: /^Model of Session 1/ }));
    await user.click(await within(await screen.findByRole("dialog", { name: "Choose a model" })).findByRole("button", { name: "High" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/s1")[1]!.body).toMatchObject({ settings: { reasoning_effort: "high" } }));
    await user.click(screen.getByRole("button", { name: "Settings for Session 1" }));
    const choices = within(await screen.findByRole("dialog", { name: "Settings · Session 1" })).getByLabelText("Model");
    expect(within(choices).getAllByRole("option").map((o) => o.textContent)).toEqual(["Flash", "Other"]);
  });

  it("says why the model list is empty and offers Update key", async () => {
    const { fake } = setupCli([{ ...makeSession(), settings: { ...DEFAULT_CLI_SETTINGS, llm_account_id: "g1" } }]);
    fake.route("GET /api/v1/llm/accounts", [{ id: "g1", provider: "groq", provider_name: "Groq", label: "Broken", usable: true, manageable: true, auth_method: "api_key", status: "active", is_local: false }])
      .route("GET /api/v1/llm/providers", [])
      .route("GET /api/v1/llm/accounts/:id/models", () => {
        throw { ...apiError(502, "The provider rejected the credential; check or replace the API key", "provider_auth_failed"), account_id: "g1", fix: "update_key" };
      });
    renderApp(fake); await openCli(); const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Settings for Session 1" }));
    const note = (await screen.findByText(/Could not list this account's models: The provider rejected the credential/)).parentElement!;
    await user.click(within(note).getByRole("button", { name: "Update key" }));
    expect(await screen.findByRole("dialog", { name: "Update key · Broken" })).toBeInTheDocument();
  });

  it("picks the model from the account's list, like Chat, and keeps a saved one", async () => {
    const OPENROUTER = { id: "o1", provider: "openrouter", provider_name: "OpenRouter", label: "Personal", usable: true, auth_method: "api_key", status: "active", is_local: false };
    const model = (id: string, display: string, tools: boolean | null) => ({ ref: `o1:${id}`, id, provider: "openrouter", account_id: "o1", account_label: "Personal", display_name: display, capabilities: { tool_calling: tools } });
    const { fake } = setupCli([{ ...makeSession(), settings: { ...DEFAULT_CLI_SETTINGS, llm_account_id: "o1", model: "meta/muse-ember-1.1:free" } }]);
    fake.route("GET /api/v1/llm/accounts", [OPENROUTER])
      .route("GET /api/v1/llm/accounts/:id/models", { models: [model("deepseek/deepseek-v4.1-flash-1214", "DeepSeek V4.1 Flash", true), model("meta/muse-ember-1.1:free", "Muse Ember (free)", true), model("old/text-only", "Text only", false)] })
      .route("GET /api/v1/nodes", [{ id: "n1", name: "Desk", status: "online" }])
      .route("GET /api/v1/agent/nodes/:id/workspaces", { workspaces: [LAB], tools: [], commands: {} });
    renderApp(fake); await openCli(); const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Settings for Session 1" }));
    const picker = await screen.findByRole("combobox", { name: "Model" });
    expect(picker).toHaveValue("meta/muse-ember-1.1:free");
    expect(screen.queryByRole("textbox", { name: "Model (optional)" })).not.toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Mode"), "plan");
    expect(screen.getByRole("option", { name: "Text only (no native tools: JSON tool calls)" })).toBeInTheDocument();
    await user.selectOptions(picker, "deepseek/deepseek-v4.1-flash-1214");
    await user.click(screen.getByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/s1")[0]!.body).toMatchObject({ settings: { llm_account_id: "o1", model: "deepseek/deepseek-v4.1-flash-1214", agent: { mode: "plan" } } }));
  });

  describe("the models of a plan and their effort (ADR-069)", () => {
    const EVERY = ["low", "medium", "high", "xhigh", "max"];
    const plan = (id: string, display_name: string, effort_levels: string[]) => ({ ref: `c1:${id}`, id, provider: "claude_subscription", account_id: "c1", account_label: "My Claude", display_name, capabilities: { tool_calling: false }, effort_levels });
    const MODELS = [plan("default", "Plan default (Claude Opus 5.6)", EVERY), plan("opus", "Claude Opus 5.6 (latest)", EVERY), plan("claude-opus-4-6", "Claude Opus 4.6", ["low", "medium", "high", "max"]), plan("old", "An old one", [])];
    const open = async (settings: Partial<CliSettings>, models: unknown = { models: MODELS }) => {
      const { fake } = setupCli([{ ...makeSession(), settings: { ...DEFAULT_CLI_SETTINGS, ...settings } }]);
      fake.route("GET /api/v1/llm/accounts", [CLAUDE])
        .route("GET /api/v1/llm/accounts/:id/models", typeof models === "function" ? (models as () => never) : models)
        .route("GET /api/v1/nodes", [{ id: "n1", name: "Desk", status: "online" }])
        .route("GET /api/v1/agent/nodes/:id/workspaces", { workspaces: [LAB], tools: [], commands: {} });
      renderApp(fake); await openCli(); const user = userEvent.setup();
      await user.click(await screen.findByRole("button", { name: "Settings for Session 1" }));
      const save = async () => {
        await user.click(screen.getByRole("button", { name: "Save settings" }));
        await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/s1")).toHaveLength(1));
        return (fake.apiCall("PATCH", "/api/v1/cli/sessions/s1")[0]!.body as { settings: CliSettings }).settings;
      };
      return { user, save };
    };
    const names = (label: string) => within(screen.getByRole("combobox", { name: label })).getAllByRole("option").map((o) => o.textContent);

    it("shows each model once, by its real name, and saves the effort", async () => {
      const { user, save } = await open(toolSettings());
      expect(await screen.findByRole("combobox", { name: "Model" })).toHaveValue("default");
      expect(names("Model")).toEqual(["Plan default (Claude Opus 5.6)", "Claude Opus 5.6 (latest)", "Claude Opus 4.6", "An old one"]);
      expect(names("Effort")).toEqual(["Default", "Low", "Medium", "High", "Extra", "Max"]);
      await user.selectOptions(screen.getByLabelText("Model"), "opus");
      await user.selectOptions(screen.getByLabelText("Effort"), "Extra");
      expect(await save()).toMatchObject({ llm_account_id: "c1", model: "opus", reasoning_effort: "xhigh" });
    });

    it("offers only the levels of the chosen model, and drops one it lacks", async () => {
      const { user, save } = await open({ ...toolSettings(), model: "opus", reasoning_effort: "xhigh" });
      expect(await screen.findByRole("combobox", { name: "Effort" })).toHaveValue("xhigh");
      await user.selectOptions(screen.getByLabelText("Model"), "claude-opus-4-6");
      expect(names("Effort")).toEqual(["Default", "Low", "Medium", "High", "Max"]);
      expect(screen.getByLabelText("Effort")).toHaveValue("");
      await user.selectOptions(screen.getByLabelText("Model"), "old");
      expect(screen.queryByLabelText("Effort")).toBeNull();
      expect(await save()).toMatchObject({ model: "old", reasoning_effort: null });
    });

    it("starts a fresh Claude session on the plan default", async () => {
      const { user, save } = await open({});
      await user.selectOptions(screen.getByLabelText("Route"), "account:c1");
      expect(await screen.findByRole("combobox", { name: "Model" })).toHaveValue("default");
      expect(await save()).toMatchObject({ model: "default", reasoning_effort: null });
    });

    it("forgets the effort without an account", async () => {
      const { user, save } = await open({ llm_account_id: "c1", model: "opus", reasoning_effort: "low" });
      await user.selectOptions(screen.getByLabelText("Route"), "auto");
      expect(screen.queryByLabelText("Effort")).toBeNull();
      expect(await save()).toMatchObject({ llm_account_id: null, route: "auto", reasoning_effort: null });
    });

    it("keeps the saved effort when the list can't be read", async () => {
      const { save } = await open({ llm_account_id: "c1", model: "opus", reasoning_effort: "low" }, () => { throw apiError(503, "The computer is offline"); });
      await screen.findByText(/Could not list this account's models/);
      expect(await save()).toMatchObject({ model: "opus", reasoning_effort: "low" });
    });
  });

  it("preselects the account's first model when none is saved", async () => {
    const { fake } = setupCli();
    fake.route("GET /api/v1/llm/accounts", [{ id: "o1", provider: "openrouter", provider_name: "OpenRouter", label: "Personal", usable: true, auth_method: "api_key", status: "active", is_local: false }])
      .route("GET /api/v1/llm/accounts/:id/models", { models: [{ ref: "o1:a/one", id: "a/one", provider: "openrouter", account_id: "o1", account_label: "Personal", display_name: "One" }] });
    renderApp(fake); await openCli(); const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Settings for Session 1" }));
    await user.selectOptions(screen.getByLabelText("Route"), "account:o1");
    expect(await screen.findByRole("combobox", { name: "Model" })).toHaveValue("a/one");
    await user.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/s1")[0]!.body).toMatchObject({ settings: { llm_account_id: "o1", model: "a/one" } }));
  });

  it("counts the agent's tokens in the session badge", () => {
    const session = { ...agentSession("idle"), tasks: [answer("t1", "one")], agent: { ...agentSession("idle").agent!, tokens: { prompt: 250, completion: 50, total: 300 } } };
    expect(sessionTokens(session)).toBe(124 + 300);
    expect(sessionTokens({ ...agentSession("idle"), agent: { ...agentSession("idle").agent!, tokens: { prompt: 10, completion: 5, total: 15 } } })).toBe(15);
  });

  it("shows no estimate in the session badge, which says reported usage", () => {
    const guessed = answer("t1", "one");
    guessed.result = { ...guessed.result, usage: { total_tokens: 50, estimated: true } };
    expect(sessionTokens({ ...makeSession(), tasks: [guessed] })).toBeNull();
    expect(sessionTokens({ ...makeSession(), tasks: [guessed, answer("t2", "two")] })).toBe(124);
    expect(sessionTokens({ ...agentSession("idle"), agent: { ...agentSession("idle").agent!, tokens: { total: 15, estimated: true } } })).toBeNull();
  });

  it("offers Approve only while the agent waits, shows file content readably, and hides Undo once used", async () => {
    const { fake } = setupCli([agentSession("stopped")]);
    fake.route("GET /api/v1/agent/sessions/:id/events", [
      { seq: 1, kind: "approval_requested", payload: { approval_id: "ap1", call_id: "c1", tool: "create_file", arguments: { path: "store.css", content: "body {\n  margin: 0;\n}" }, risk: "write" }, created_at: at(1) },
      { seq: 2, kind: "stopped", payload: {}, created_at: at(2) },
      { seq: 3, kind: "tool_result", payload: { call_id: "c0", tool: "edit_file", status: "succeeded", affected_paths: [{ path: "x.txt", change: "modified" }], checkpoint_id: "b".repeat(32) }, created_at: at(3) },
      { seq: 4, kind: "rollback", payload: { checkpoint_id: "b".repeat(32), outcome: { restored: ["x.txt"], removed: [], conflicts: [] } }, created_at: at(4) },
    ]);
    renderApp(fake); await openCli();
    expect(await screen.findByText("Create this file?")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.getByText("store.css")).toBeInTheDocument();
    expect(screen.getByText((_, el) => el?.tagName === "PRE" && el.textContent === "body {\n  margin: 0;\n}")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Undo" })).not.toBeInTheDocument();
    await openSteps(screen.getByRole("log"));
    expect(screen.getByText(/Undone: restored 1/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Undo" })).not.toBeInTheDocument();
  });

  it("shows each edit of a question about several files, with its real lines", async () => {
    const { fake } = setupCli([agentSession("awaiting_approval")]);
    const edits = [{ path: "menu.txt", old_text: "tea\ncoffee", new_text: "tea\nespresso" }, { path: "prices.txt", old_text: "3", new_text: "4", replace_all: true }];
    fake.route("GET /api/v1/agent/sessions/:id/events", [
      { seq: 1, kind: "approval_requested", payload: { approval_id: "ap1", call_id: "c1", tool: "edit_files", arguments: { edits }, risk: "write" }, created_at: at(1) },
      { seq: 2, kind: "tool_call", payload: { call_id: "c0", tool: "edit_files", arguments: { edits }, risk: "write" }, created_at: at(2) },
    ]);
    renderApp(fake); await openCli();
    const card = await screen.findByRole("group", { name: "Approve edit_files" });
    expect(within(card).getByText("edit 1 of 2")).toBeInTheDocument();
    expect(within(card).getByText((_, el) => el?.tagName === "PRE" && el.textContent === "tea\nespresso")).toBeInTheDocument();
    expect(within(card).getByText("prices.txt")).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Approve" })).toBeEnabled();
    expect(card.textContent).not.toContain('{"');
    await openSteps(screen.getByRole("log"));
    expect(screen.getByText("2 edits: menu.txt, prices.txt")).toBeInTheDocument();
  });

  it("shows which knowledge files the agent's turn started with", async () => {
    const { fake } = setupCli([agentSession("idle")]);
    fake.route("GET /api/v1/agent/sessions/:id/events", [
      { seq: 1, kind: "user", payload: { text: "Is it dangerous?" }, created_at: at(1) },
      { seq: 2, kind: "knowledge", payload: { sources: [{ collection: "test", file: "venom.txt", score: 0.7 }, { collection: "test", file: "venom.txt", score: 0.5 }, { collection: "test", file: "paper.pdf", score: 0.3 }] }, created_at: at(2) },
    ]);
    renderApp(fake); await openCli();
    expect(await screen.findByRole("button", { name: "Used 2 documents" })).toBeInTheDocument();
    await openSteps(screen.getByRole("log"));
    expect(screen.getByText("Knowledge: test/venom.txt, test/paper.pdf")).toBeInTheDocument();
  });

  it("offers Update key when the agent's turn ends on a rejected key", async () => {
    const { fake } = setupCli([agentSession("failed")]);
    fake.route("GET /api/v1/agent/sessions/:id/events", [
      { seq: 1, kind: "user", payload: { text: "read it" }, created_at: at(1) },
      { seq: 2, kind: "error", payload: { message: "The provider rejected the credential; check or replace the API key", account_id: "o1", fix: "update_key" }, created_at: at(2) },
    ]).route("GET /api/v1/llm/accounts", [{ id: "o1", provider: "openrouter", provider_name: "OpenRouter", label: "Personal", scope: "personal", mine: true, usable: true, manageable: true, auth_method: "oauth_pkce", base_url: "https://openrouter.ai/api/v1", is_local: false, status: "active", api_access: "unknown", credential_configured: true }]);
    renderApp(fake); await openCli();
    expect(await screen.findByText(/rejected the credential/)).toBeInTheDocument();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Update key" }));
    expect(await screen.findByRole("dialog", { name: "Update key · Personal" })).toBeInTheDocument();
  });

  it("offers Update key on a chat turn that failed on a rejected key", async () => {
    const failed: TaskInfo = { id: "t1", type: "general", status: "failed", queued_at: "2026-11-06T10:00:00Z", payload: { prompt: "hi" }, error: "The provider rejected the credential; check or replace the API key (1 route entry tried)", result: { error_code: "provider_auth_failed", account_id: "o1", fix: "update_key" } };
    const { fake } = setupCli([{ ...makeSession(), tasks: [failed] }]);
    fake.route("GET /api/v1/llm/accounts", [{ id: "o1", provider: "openrouter", provider_name: "OpenRouter", label: "Personal", scope: "personal", mine: true, usable: true, manageable: true, auth_method: "api_key", base_url: "https://openrouter.ai/api/v1", is_local: false, status: "active", api_access: "unknown", credential_configured: true }]);
    renderApp(fake); await openCli();
    expect(await screen.findByText(/rejected the credential/)).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Update key" })).toBeInTheDocument();
    expect(screen.queryByText(/error_code/)).toBeNull();
  });

  it("sends prompts in a tool mode to the agent, not the task path", async () => {
    const { fake } = setupCli([{ ...makeSession(), settings: toolSettings("plan") }]);
    fake.route("POST /api/v1/cli/sessions/:id/agent/messages", { ...agentSession("running"), settings: toolSettings("plan") })
      .route("GET /api/v1/agent/sessions/:id/events", [{ seq: 1, kind: "user", payload: { text: "List the files" }, created_at: at(1) }]);
    renderApp(fake); await openCli(); const user = userEvent.setup();
    expect(await screen.findByText(`Tell the agent what to do in ${LAB}.`)).toBeInTheDocument();
    await user.type(screen.getByLabelText("Command for Session 1"), "List the files");
    await user.click(screen.getByRole("button", { name: "Send to Session 1" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/cli/sessions/s1/agent/messages")[0]!.body).toEqual({ prompt: "List the files" }));
    expect(fake.apiCall("POST", "/api/v1/cli/sessions/s1/tasks")).toHaveLength(0);
  });

  it("shows the agent timeline inline, approves a pending change and stops the agent", async () => {
    const { fake } = setupCli([agentSession("awaiting_approval")]);
    fake.route("GET /api/v1/agent/sessions/:id/events", [
      { seq: 1, kind: "user", payload: { text: "make a.txt" }, created_at: at(1) },
      { seq: 2, kind: "tool_mode", payload: { strategy: "prompt_json", message: "This model has no native tool calling." }, created_at: at(1) },
      { seq: 3, kind: "approval_requested", payload: { approval_id: "ap1", call_id: "pj-1", tool: "create_file", arguments: { path: "a.txt", content: "1" }, risk: "write" }, created_at: at(2) },
    ]).route("POST /api/v1/agent/sessions/:id/approvals/:approval", { id: "ag1", status: "running" })
      .route("POST /api/v1/agent/sessions/:id/stop", { id: "ag1", status: "stopped" });
    renderApp(fake); await openCli(); const user = userEvent.setup();
    expect(await screen.findByText("Create this file?")).toBeInTheDocument();
    expect(screen.getByText("make a.txt")).toBeInTheDocument();
    expect(screen.getByText(/no native tool calling/)).toBeInTheDocument();
    expect(screen.getByText("a.txt")).toBeInTheDocument();
    expect(screen.getByLabelText("Command for Session 1")).toBeEnabled();
    expect(screen.getByRole("button", { name: "Settings for Session 1" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/agent/sessions/ag1/approvals/ap1")[0]!.body).toEqual({ decision: "approve" }));
    await user.click(screen.getByRole("button", { name: "Stop Session 1" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/agent/sessions/ag1/stop")).toHaveLength(1));
  });

  it("undoes a change with a checkpoint and keeps chat turns and agent steps in order", async () => {
    const { fake } = setupCli([{ ...agentSession("idle"), tasks: [{ ...answer("t1", "Earlier question"), queued_at: at(0) }] }]);
    fake.route("GET /api/v1/agent/sessions/:id/events", [
      { seq: 1, kind: "user", payload: { text: "make x.txt" }, created_at: at(3) },
      { seq: 2, kind: "tool_call", payload: { call_id: "c1", tool: "create_file", arguments: { path: "x.txt" }, risk: "write" }, created_at: at(3) },
      { seq: 3, kind: "tool_result", payload: { call_id: "c1", tool: "create_file", status: "succeeded", affected_paths: [{ path: "x.txt", change: "created" }], checkpoint_id: "a".repeat(32) }, created_at: at(3) },
      { seq: 4, kind: "assistant", payload: { text: "Created x.txt." }, created_at: at(4) },
    ]).route("POST /api/v1/agent/sessions/:id/rollback", { restored: [], removed: ["x.txt"], conflicts: [] });
    renderApp(fake); await openCli(); const user = userEvent.setup();
    expect(await screen.findByText("Created x.txt.")).toBeInTheDocument();
    const log = screen.getByRole("log", { name: "Transcript for Session 1" });
    const text = log.textContent ?? "";
    expect(text.indexOf("Earlier question")).toBeLessThan(text.indexOf("make x.txt"));
    expect(text.indexOf("make x.txt")).toBeLessThan(text.indexOf("Created x.txt."));
    await openSteps(log);
    expect(screen.getByText(/created x\.txt/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/agent/sessions/ag1/rollback")[0]!.body).toEqual({ checkpoint_id: "a".repeat(32) }));
  });

  describe("terminal commands (ADR-049)", () => {
    const asked = (extra: Record<string, unknown> = {}) => ({ seq: 2, kind: "approval_requested", payload: { approval_id: "ap1", call_id: "c1", tool: "run_command", arguments: { command: "npm run build && ls" }, risk: "command", suggestions: ["npm run *"], parts: ["npm run build", "ls"], cwd: "src", shell: "bash", ...extra }, created_at: at(2) });

    it("asks like Claude Code: Yes, don't ask again, or No with feedback", async () => {
      const { fake } = setupCli([agentSession("awaiting_approval")]);
      fake.route("GET /api/v1/agent/sessions/:id/events", [{ seq: 1, kind: "user", payload: { text: "build" }, created_at: at(1) }, asked()])
        .route("POST /api/v1/agent/sessions/:id/approvals/:approval", { id: "ag1", status: "running" });
      renderApp(fake); await openCli(); const user = userEvent.setup();
      expect(await screen.findByText("Run this command?")).toBeInTheDocument();
      expect(screen.getByText("$ npm run build && ls")).toBeInTheDocument();
      expect(screen.getByText(/in src · Git Bash/)).toBeInTheDocument();
      expect(screen.getByText(/Not sandboxed/)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Yes" })).toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Yes, and don't ask again for npm run *" }));
      await waitFor(() => expect(fake.apiCall("POST", "/api/v1/agent/sessions/ag1/approvals/ap1")[0]!.body).toEqual({ decision: "approve", remember: true }));
    });

    it("No opens a note for the agent and sends it with the rejection", async () => {
      const { fake } = setupCli([agentSession("awaiting_approval")]);
      fake.route("GET /api/v1/agent/sessions/:id/events", [asked({ suggestions: [] })])
        .route("POST /api/v1/agent/sessions/:id/approvals/:approval", { id: "ag1", status: "running" });
      renderApp(fake); await openCli(); const user = userEvent.setup();
      expect(await screen.findByText("Run this command?")).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /don't ask again/ })).not.toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "No…" }));
      await user.type(screen.getByRole("textbox", { name: "Tell the agent what to do differently" }), "use npm run clean");
      await user.click(screen.getByRole("button", { name: "Send" }));
      await waitFor(() => expect(fake.apiCall("POST", "/api/v1/agent/sessions/ag1/approvals/ap1")[0]!.body).toEqual({ decision: "reject", feedback: "use npm run clean" }));
    });

    it("shows the command, its exit code and output, collapsed when long", async () => {
      const { fake } = setupCli([agentSession("idle")]);
      const output = Array.from({ length: 30 }, (_, i) => `line ${i + 1}`).join("\n");
      fake.route("GET /api/v1/agent/sessions/:id/events", [
        { seq: 1, kind: "tool_call", payload: { call_id: "c1", tool: "run_command", arguments: { command: "npm test" }, risk: "command" }, created_at: at(1) },
        { seq: 2, kind: "tool_result", payload: { call_id: "c1", tool: "run_command", status: "succeeded", affected_paths: [], command: { command: "npm test", exit_code: 1, output, cwd: "." } }, created_at: at(2) },
      ]);
      renderApp(fake); await openCli(); const user = userEvent.setup();
      expect(await screen.findByText("· 1 failed")).toBeInTheDocument();
      await openSteps(screen.getByRole("log"));
      expect(screen.getByText("$ npm test")).toBeInTheDocument();
      expect(screen.getByText("exit 1")).toBeInTheDocument();
      expect(screen.getByText(/line 20/)).toBeInTheDocument();
      expect(screen.queryByText(/line 30/)).not.toBeInTheDocument();
      await user.click(screen.getByRole("button", { name: "Show all 30 lines" }));
      expect(screen.getByText(/line 30/)).toBeInTheDocument();
    });

    it("lists background commands with a Stop button", async () => {
      const { fake } = setupCli([agentSession("idle")]);
      fake.route("GET /api/v1/agent/sessions/:id/events", [
        { seq: 1, kind: "tool_result", payload: { call_id: "c1", tool: "run_command", status: "succeeded", affected_paths: [], command: { command: "npm run dev", task_id: "bg-0123456789ab", status: "running", output: "" } }, created_at: at(1) },
      ]).route("GET /api/v1/agent/sessions/:id/commands", [{ task_id: "bg-0123456789ab", command: "npm run dev", status: "running" }])
        .route("POST /api/v1/agent/sessions/:id/commands/:task/stop", { status: "killed" });
      renderApp(fake); await openCli(); const user = userEvent.setup();
      const running = await screen.findByRole("group", { name: "Background commands" });
      expect(running).toHaveTextContent("npm run dev");
      await user.click(screen.getByRole("button", { name: "Stop npm run dev" }));
      await waitFor(() => expect(fake.apiCall("POST", "/api/v1/agent/sessions/ag1/commands/bg-0123456789ab/stop")).toHaveLength(1));
    });
  });
});
