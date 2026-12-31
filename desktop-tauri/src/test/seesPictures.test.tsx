import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { DEFAULT_CLI_SETTINGS, type CliSettings } from "../api/cli";
import { signedIn } from "./fakeTransport";
import { renderApp } from "./render";

// the settings say whether the chosen model can look at web pages (ADR-080)

const SEES = /This model can see pictures/;
const BLIND = /This model can't see pictures/;
const UNKNOWN = /It isn't known whether this model can see pictures/;
const at = "2026-12-30T10:00:00Z";
const agent = { mode: "agent" as const, node_id: "n1", workspace: "C:\\lab", cloud_consent: true };

async function openSettings(settings: Partial<CliSettings>, node_id: string | null = null) {
  const session = { id: "s1", workspace_id: "w1", name: "One", archived: false, node_id, tasks: [], agent: null, created_at: at, settings: { ...DEFAULT_CLI_SETTINGS, agent, ...settings } };
  const listed = (id: string, vision: boolean | null) => ({ ref: `g1:${id}`, id, provider: "gemini", account_id: "g1", account_label: "Personal", display_name: id, capabilities: { vision } });
  const own = (name: string, vision: boolean | null) => ({ name, can_chat: true, tools: true, vision, thinking: false, remote: false, size_gb: null, context_length: null, parameters: null, quantization: null });
  const program = (name: string, models: unknown[]) => ({ name, label: name, version: "1", answering: true, message: null, models });
  const fake = signedIn()
    .route("GET /api/v1/cli/workspaces", (call: { query?: [string, string][] }) => (call.query?.[0]?.[1] === "workflow" ? [] : [{ id: "w1", name: "lab", created_at: at }]))
    .route("GET /api/v1/cli/workspaces/:id/sessions", [session])
    .route("GET /api/v1/llm/accounts", [{ id: "g1", provider: "gemini", provider_name: "Google Gemini", label: "Personal", usable: true, auth_method: "api_key", status: "active", is_local: false }])
    .route("GET /api/v1/llm/accounts/:id/models", { models: [listed("eyes", true), listed("text", false), listed("quiet", null)] })
    .route("GET /api/v1/nodes", [{ id: "n1", name: "Desk", status: "online" }])
    .route("GET /api/v1/nodes/:id/models", { default_model: null, default_installed: false, used_when_blank: null, runtimes: [program("ollama", [own("eyes:4b", true), own("both", false)]), program("lmstudio", [own("both", true)])] })
    .route("GET /api/v1/agent/nodes/:id/workspaces", { workspaces: ["C:\\lab"], tools: [], commands: {} });
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "CLI" }));
  await user.click(await screen.findByRole("button", { name: "Settings for One" }));
  return { user, fake, dialog: within(screen.getByRole("dialog")) };
}

describe("whether the agent's model can see pictures", () => {
  it("is said for each model of an account, and only said: no button and no request", async () => {
    const { user, fake, dialog } = await openSettings({ llm_account_id: "g1", model: "eyes" });
    expect(await dialog.findByText(SEES)).toBeInTheDocument();
    await user.selectOptions(dialog.getByRole("combobox", { name: "Model" }), "text");
    expect(dialog.getByText(BLIND)).toBeInTheDocument();
    expect(dialog.queryByText(SEES)).toBeNull();
    await user.selectOptions(dialog.getByRole("combobox", { name: "Model" }), "quiet");
    expect(dialog.getByText(UNKNOWN)).toBeInTheDocument();
    expect(dialog.getAllByRole("button").map((b) => b.textContent)).toEqual(["Cancel", "Save settings"]);
    expect(fake.apiCalls.filter((c) => c.method !== "GET" && c.path.startsWith("/api/v1/llm"))).toEqual([]);
  });

  it("is not guessed for a model that the account doesn't list", async () => {
    const { dialog } = await openSettings({ llm_account_id: "g1", model: "a-saved-one" });
    expect(await dialog.findByText(UNKNOWN)).toBeInTheDocument();
  });

  it("is said for a computer's own model, by the program that has it", async () => {
    const { dialog } = await openSettings({ model: "both", model_runtime: "lmstudio" }, "n1");
    expect(await dialog.findByText(SEES)).toBeInTheDocument();
    expect(dialog.queryByText(BLIND)).toBeNull();
  });

  it("isn't there in Chat mode, which has no web pages, or before a model is chosen", async () => {
    const { user, dialog } = await openSettings({ llm_account_id: "g1", model: "eyes" });
    await dialog.findByText(SEES);
    await user.selectOptions(dialog.getByLabelText("Mode"), "chat");
    expect(dialog.queryByText(SEES)).toBeNull();
    await user.selectOptions(dialog.getByLabelText("Mode"), "agent");
    await user.selectOptions(dialog.getByLabelText("Route"), "node");
    for (const line of [SEES, BLIND, UNKNOWN]) expect(dialog.queryByText(line)).toBeNull();
  });
});
