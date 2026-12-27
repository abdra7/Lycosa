// Lycosa takes 120 requests a minute from one computer. In a test with one
// agent and quick answers the page came to it, and a Yes was refused (F-38).
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";

import { DEFAULT_CLI_SETTINGS, type CliSession } from "../api/cli";
import { apiError, signedIn } from "./fakeTransport";
import { renderApp } from "./render";

const NOW = "2026-12-28T00:51:23Z";
const FULL = apiError(429, "Rate limit exceeded", "rate_limited");
const waiting: CliSession = {
  id: "a", workspace_id: "w1", name: "Agent a", archived: false, node_id: null, tasks: [], created_at: NOW,
  settings: { ...DEFAULT_CLI_SETTINGS, agent: { mode: "agent", node_id: "n1", workspace: "/lab", cloud_consent: false } },
  agent: { session_id: "a", mode: "agent", status: "awaiting_approval", last_error: null },
};
const question = { seq: 1, kind: "approval_requested", created_at: NOW, payload: { tool: "create_file", approval_id: "p1", arguments: { path: "a.txt" }, risk: "write" } };
const YES = "/api/v1/agent/sessions/a/approvals/p1";

const page = () => signedIn()
  .route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lycosa", created_at: NOW }])
  .route("GET /api/v1/cli/workspaces/:id/sessions", [waiting])
  .route("GET /api/v1/agent/sessions/:id/events", [question]);

it("a yes that came at a full minute is sent again, and the user sees no error", async () => {
  let tries = 0;
  const fake = page().route("POST /api/v1/agent/sessions/:id/approvals/:approval", () => {
    tries += 1;
    if (tries < 3) throw FULL;
    return {};
  });
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "CLI" }));
  await user.click(await screen.findByRole("button", { name: "Approve" }));
  await waitFor(() => expect(fake.apiCall("POST", YES)).toHaveLength(3), { timeout: 5_000 });
  expect(screen.queryByText(/Rate limit exceeded/)).toBeNull();
}, 10_000);

it("another refusal is not sent again", async () => {
  const fake = page().route("POST /api/v1/agent/sessions/:id/approvals/:approval", () => { throw apiError(429, "The provider is busy", "provider_rate_limited"); });
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "CLI" }));
  await user.click(await screen.findByRole("button", { name: "Approve" }));
  await new Promise((done) => setTimeout(done, 1_800));
  expect(fake.apiCall("POST", YES)).toHaveLength(1);
}, 10_000);

it("asks less often for the timeline while the agent only waits for the user", async () => {
  const fake = page();
  renderApp(fake);
  await userEvent.setup().click(await screen.findByRole("button", { name: "CLI" }));
  await screen.findByRole("button", { name: "Approve" });
  const asked = () => fake.apiCalls.filter((c) => c.path.endsWith("/events")).length;
  const before = asked();
  await new Promise((done) => setTimeout(done, 4_300));
  expect(asked() - before).toBeLessThanOrEqual(2);
}, 10_000);
