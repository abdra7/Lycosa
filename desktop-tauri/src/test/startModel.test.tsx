// The model that a session's settings start with (Sprint 21, F-05): the first of
// the list could be a paid one.
import { screen } from "@testing-library/react";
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

describe("the model that the settings start with", () => {
  const model = (id: string) => ({ ref: `o1:${id}`, id, provider: "openrouter", account_id: "o1", account_label: "Mine", display_name: id, capabilities: {} });
  const picked = async (...ids: string[]) => {
    const { user } = await open(session(), (fake) => {
      fake.route("GET /api/v1/llm/accounts", [{ id: "o1", provider: "openrouter", provider_name: "OpenRouter", label: "Mine", usable: true, auth_method: "api_key", status: "active", is_local: false }])
        .route("GET /api/v1/llm/accounts/:id/models", { models: ids.map(model) });
    });
    await user.click(await screen.findByRole("button", { name: "Settings for Searcher" }));
    await user.selectOptions(screen.getByLabelText("Route"), "account:o1");
    return screen.findByRole("combobox", { name: "Model" });
  };

  it("is a free one, when the account has one", async () => {
    expect(await picked("acme/expensive", "acme/small:free", "openrouter/free")).toHaveValue("openrouter/free");
  });
  it("is any free one before a paid one", async () => {
    expect(await picked("acme/expensive", "acme/small:free")).toHaveValue("acme/small:free");
  });
  it("is the first one, when none is free", async () => {
    expect(await picked("acme/a", "acme/b")).toHaveValue("acme/a");
  });
});
