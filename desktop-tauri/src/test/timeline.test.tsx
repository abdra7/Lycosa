// What a user reads in the timeline of an agent (Sprint 21, F-13).
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { DEFAULT_CLI_SETTINGS, type CliSession } from "../api/cli";
import { signedIn } from "./fakeTransport";
import { renderApp } from "./render";

const NOW = "2026-12-26T07:00:00Z";
const session = (changes: Partial<CliSession> = {}): CliSession => ({ id: "s1", workspace_id: "w1", name: "Searcher", archived: false, node_id: null, settings: DEFAULT_CLI_SETTINGS, tasks: [], agent: null, created_at: NOW, ...changes });
const open = async (one: CliSession, more: (fake: ReturnType<typeof signedIn>) => void) => {
  const fake = signedIn().route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lycosa", created_at: NOW }]).route("GET /api/v1/cli/workspaces/:id/sessions", [one]);
  more(fake);
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "CLI" }));
  return { fake, user };
};

describe("the timeline", () => {
  const steps = async (...events: { kind: string; payload: Record<string, unknown> }[]) => {
    const settings = { ...DEFAULT_CLI_SETTINGS, agent: { mode: "agent" as const, node_id: "n1", workspace: "/lab", cloud_consent: false } };
    await open(session({ settings, agent: { session_id: "a1", mode: "agent", status: "awaiting_approval", last_error: null } }), (fake) =>
      fake.route("GET /api/v1/agent/sessions/a1/events", events.map((e, i) => ({ ...e, seq: i + 1, created_at: NOW }))));
    const log = await screen.findByRole("log", { name: "Transcript for Searcher" });
    await waitFor(() => expect(log.querySelector(".cli-agent-call, .cli-agent-result, .cli-approval")).not.toBeNull());
    return log;
  };
  const SEARCH = "mcp__lycosa_web__web_search";

  it("says web search, the words, and which engine answered", async () => {
    const log = await steps(
      { kind: "tool_call", payload: { tool: SEARCH, arguments: { query: "ferry times" }, risk: "external" } },
      { kind: "tool_result", payload: { tool: SEARCH, status: "succeeded", engine: "Parallel", affected_paths: [] } },
    );
    expect(log).toHaveTextContent("web search ferry times");
    expect(log).toHaveTextContent("web search: results from Parallel");
    expect(log).not.toHaveTextContent(/mcp__|[{}]/);
  });

  it("asks in words, and shows everything that will be sent", async () => {
    const log = await steps({ kind: "approval_requested", payload: { tool: "mcp__lycosa_web__web_fetch", approval_id: "p1", arguments: { url: "https://example.org/a?b=1" }, risk: "external" } });
    expect(screen.getByRole("group", { name: "Approve web page" })).toHaveTextContent("Approve web page?");
    expect(log).toHaveTextContent("https://example.org/a?b=1");
    expect(log).not.toHaveTextContent("mcp__");
  });

  it("names another server's tool with its server, and its values without JSON", async () => {
    const log = await steps(
      { kind: "tool_call", payload: { tool: "mcp__github__create_issue", arguments: { title: "Bug", labels: ["a", "b"], body: "first\nsecond" }, risk: "external" } },
      { kind: "tool_result", payload: { tool: "mcp__github__create_issue", status: "failed", error: "no access", affected_paths: [] } },
      { kind: "tool_call", payload: { tool: "read_file", arguments: { path: "notes.txt" }, risk: "read" } },
    );
    expect(log).toHaveTextContent('create issue (github) title: Bug · labels: ["a","b"] · body: first…');
    expect(log).toHaveTextContent("create issue (github): no access");
    expect(log).toHaveTextContent("read_file notes.txt");
  });
});
