// Stop for a plain answer that is still being written (Sprint 21, F-08): on the
// CLI page, in a bot's chat and beside an agent of a workflow.
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { agentProblem, agentState, type WorkflowAgent } from "../api/agentWorkflows";
import { DEFAULT_CLI_SETTINGS, type CliSession } from "../api/cli";
import type { TaskInfo } from "../api/types";
import { signedIn } from "./fakeTransport";
import { renderApp } from "./render";

const NOW = "2026-12-26T07:00:00Z";
const running: TaskInfo = { id: "t1", type: "general", status: "running", queued_at: NOW, payload: { prompt: "Count to 1000" } };
const stopped: TaskInfo = { ...running, status: "failed", finished_at: NOW, error: "Stopped.", result: { stopped: true } };
const session = (changes: Partial<CliSession> = {}): CliSession => ({ id: "s1", workspace_id: "w1", name: "Counter", archived: false, node_id: null, settings: DEFAULT_CLI_SETTINGS, tasks: [], agent: null, created_at: NOW, ...changes });
const STOP = "/api/v1/cli/sessions/s1/tasks/stop";

describe("Stop for a plain answer", () => {
  it("is on the session's card from the moment it was sent, and says Stopped, not failed", async () => {
    let now = session();
    let finish!: (task: TaskInfo) => void;
    const fake = signedIn()
      .route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lycosa", created_at: NOW }])
      .route("GET /api/v1/cli/workspaces/:id/sessions", () => structuredClone([now]))
      .route("POST /api/v1/cli/sessions/s1/tasks", () => new Promise<TaskInfo>((resolve) => { finish = resolve; }))
      .route(`POST ${STOP}`, () => { now = session({ tasks: [stopped] }); finish(stopped); return now; });
    renderApp(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "CLI" }));
    const command = await screen.findByLabelText("Command for Counter");
    expect(screen.queryByRole("button", { name: "Stop Counter" })).toBeNull();
    await user.type(command, "Count to 1000{Enter}");
    await user.click(await screen.findByRole("button", { name: "Stop Counter" }));
    await waitFor(() => expect(command).toBeEnabled());
    expect(fake.apiCall("POST", STOP)).toHaveLength(1);
    const log = screen.getByRole("log", { name: "Transcript for Counter" });
    expect(log).toHaveTextContent("› Count to 1000stopped");
    expect(log).not.toHaveTextContent("failed");
    expect(log.querySelector(".error-text")).toBeNull();
    expect(screen.queryByRole("button", { name: "Stop Counter" })).toBeNull();
  });

  it("is in a bot's chat", async () => {
    let now = session({ workspace_id: "b1", tasks: [running] });
    const bot = () => ({ id: "b1", name: "Support", description: "", icon: "chat", color: "#5b8def", instructions: "", settings: DEFAULT_CLI_SETTINGS, node_id: null, stopped: false, created_at: NOW, chat_count: 1, last_chat: now });
    const fake = signedIn()
      .route("GET /api/v1/bots", () => [bot()])
      .route("GET /api/v1/bots/:id", () => ({ bot: bot(), chats: [{ id: "s1", name: "Counter", used_at: NOW, working: true, waiting: false }], chat: now }))
      .route("GET /api/v1/bots/groups", [])
      .route(`POST ${STOP}`, () => { now = session({ workspace_id: "b1", tasks: [stopped] }); return now; });
    renderApp(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Bot" }));
    await user.click(within(await screen.findByRole("article", { name: "Support" })).getByRole("button", { name: "Support" }));
    await user.click(await screen.findByRole("button", { name: "Stop this chat" }));
    const log = await screen.findByRole("log", { name: "Chat with Support" });
    await waitFor(() => expect(log).toHaveTextContent("Stopped."));
    expect(log.querySelector(".error-text")).toBeNull();
    expect(fake.apiCall("POST", STOP)).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Stop this chat" })).toBeNull();
    expect(screen.getByLabelText("Message to Support")).toBeEnabled();
  });

  it("is beside an agent of a workflow", async () => {
    const card = (tasks: TaskInfo[]) => ({ ...session({ tasks }), purpose: "Count", color: null, depends_on: [], position: null }) as WorkflowAgent;
    let agents = [card([running])];
    const fake = signedIn()
      .route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Shop", created_at: "" }])
      .route("GET /api/v1/cli/workspaces/:id/board", () => ({ agents, run: null }))
      .route("GET /api/v1/cli/workspaces/:id/runs", [])
      .route(`POST ${STOP}`, () => { agents = [card([stopped])]; return agents[0]; });
    renderApp(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Workflows" }));
    await user.click(within(await screen.findByRole("article", { name: "Counter" })).getByRole("button", { name: "Counter" }));
    const panel = await screen.findByRole("complementary", { name: "Agent: Counter" });
    await user.click(within(panel).getByRole("button", { name: "Stop Counter" }));
    await waitFor(() => expect(within(panel).getByRole("log")).toHaveTextContent("Stopped."));
    expect(within(panel).getByRole("log").querySelector(".error-text")).toBeNull();
    expect(fake.apiCall("POST", STOP)).toHaveLength(1);
    expect(within(panel).queryByRole("button", { name: "Stop Counter" })).toBeNull();
    const [agent] = agents;
    expect(agentState(agent!, null)).toEqual({ key: "stopped", label: "Stopped" });
    expect(agentProblem(agent!, null)).toEqual({ text: "Stopped before it finished.", again: false });
  });

  it("still stops an agent that works with tools through the agent itself", async () => {
    const agent = { session_id: "a1", mode: "agent" as const, status: "running" as const, last_error: null };
    const settings = { ...DEFAULT_CLI_SETTINGS, agent: { mode: "agent" as const, node_id: "n1", workspace: "/lab", cloud_consent: false } };
    const fake = signedIn()
      .route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lycosa", created_at: NOW }])
      .route("GET /api/v1/cli/workspaces/:id/sessions", [session({ settings, agent })])
      .route("GET /api/v1/agent/sessions/a1/events", [])
      .route("POST /api/v1/agent/sessions/a1/stop", {});
    renderApp(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "CLI" }));
    await act(async () => user.click(await screen.findByRole("button", { name: "Stop Counter" })));
    expect(fake.apiCall("POST", "/api/v1/agent/sessions/a1/stop")).toHaveLength(1);
    expect(fake.apiCall("POST", STOP)).toHaveLength(0);
  });
});
