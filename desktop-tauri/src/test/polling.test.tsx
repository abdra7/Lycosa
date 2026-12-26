// How often the CLI page asks (Sprint 21, F-19). Lycosa takes 120 requests a
// minute from one computer, the page's and the local agent's together. Two
// agents at work asked for their timelines once a second each, and the page
// was refused, at times also a Stop or an approval.
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";

import { DEFAULT_CLI_SETTINGS, type CliSession } from "../api/cli";
import { signedIn } from "./fakeTransport";
import { renderApp } from "./render";

const NOW = "2026-12-26T08:42:00Z";
const agent = (id: string, status: "running" | "idle"): CliSession => ({
  id, workspace_id: "w1", name: `Agent ${id}`, archived: false, node_id: null, tasks: [], created_at: NOW,
  settings: { ...DEFAULT_CLI_SETTINGS, agent: { mode: "agent", node_id: "n1", workspace: "/lab", cloud_consent: false } },
  agent: { session_id: id, mode: "agent", status, last_error: null },
});

/** Requests for timelines in four seconds, with these agents on the page. */
async function asked(...sessions: CliSession[]) {
  const fake = signedIn()
    .route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lycosa", created_at: NOW }])
    .route("GET /api/v1/cli/workspaces/:id/sessions", sessions)
    .route("GET /api/v1/agent/sessions/:id/events", []);
  renderApp(fake);
  await userEvent.setup().click(await screen.findByRole("button", { name: "CLI" }));
  const count = () => fake.apiCalls.filter((c) => c.path.endsWith("/events")).length;
  await waitFor(() => expect(count()).toBeGreaterThanOrEqual(sessions.length));
  const before = count();
  await new Promise((done) => setTimeout(done, 4_300));
  return count() - before;
}

it("asks once a second for one agent at work", async () => {
  const count = await asked(agent("a", "running"), agent("b", "idle"));
  expect(count).toBeGreaterThanOrEqual(3);
  expect(count).toBeLessThanOrEqual(5);
}, 10_000);

it("asks no more often for all of them together when several work", async () => {
  const count = await asked(agent("a", "running"), agent("b", "running"), agent("c", "running"));
  expect(count).toBeGreaterThanOrEqual(3); // each of them once in this time
  expect(count).toBeLessThanOrEqual(6);
}, 10_000);

it("shows a question of an agent at once, though it asks for the list less often", async () => {
  let asking = false;
  const fake = signedIn()
    .route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lycosa", created_at: NOW }])
    .route("GET /api/v1/cli/workspaces/:id/sessions", () => [asking ? { ...agent("a", "running"), agent: { ...agent("a", "running").agent!, status: "awaiting_approval" } } : agent("a", "running")])
    .route("GET /api/v1/agent/sessions/:id/events", () => (asking ? [{ seq: 1, kind: "approval_requested", created_at: NOW, payload: { tool: "create_file", approval_id: "p1", arguments: { path: "a.txt" }, risk: "write" } }] : []));
  renderApp(fake);
  await userEvent.setup().click(await screen.findByRole("button", { name: "CLI" }));
  await screen.findByRole("button", { name: "Stop Agent a" });
  asking = true;
  expect(await screen.findByRole("button", { name: "Approve" }, { timeout: 1_800 })).toBeInTheDocument();
  const lists = () => fake.apiCalls.filter((c) => c.path.endsWith("/sessions")).length;
  const before = lists();
  await new Promise((done) => setTimeout(done, 2_500));
  expect(lists() - before).toBeLessThanOrEqual(1); // and it doesn't ask again and again
}, 10_000);
