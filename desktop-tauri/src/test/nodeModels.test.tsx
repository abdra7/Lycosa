import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { DEFAULT_CLI_SETTINGS, type CliSession } from "../api/cli";
import type { NodeModels } from "../api/types";
import { apiError, signedIn } from "./fakeTransport";
import { renderApp } from "./render";

const model = (name: string, more = {}) => ({ name, can_chat: true, tools: false, vision: false, thinking: false, remote: false, size_gb: null, context_length: null, parameters: null, quantization: null, ...more });
const MODELS: NodeModels = {
  default_model: null,
  default_installed: false,
  used_when_blank: { runtime: "ollama", name: "big:14b" },
  runtimes: [{ name: "ollama", version: "0.12.0", models: [
    model("big:14b", { size_gb: 9, thinking: true }),
    model("small:1b", { size_gb: 1.3, tools: true }),
    model("embed", { can_chat: false }),
    model("mystery:7b", { can_chat: null, tools: null, vision: null, thinking: null }),
  ] }],
};
const node = (id: string, name: string, models: string[], status = "online") => ({ id, name, status, hardware_profile: { runtimes: [{ name: "ollama", models }] } });
const NODES = [node("n1", "Desk", ["big:14b"]), node("n2", "Laptop", ["big:14b", "small:1b"]), node("n3", "Attic", ["old:1b"], "offline")];

function setup(session: Partial<CliSession> = {}) {
  let current: CliSession = { id: "s1", workspace_id: "w1", name: "Session 1", archived: false, node_id: null, settings: { ...DEFAULT_CLI_SETTINGS }, tasks: [], agent: null, created_at: "2026-11-06T10:00:00Z", ...session };
  return signedIn()
    .route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lycosa", created_at: "2026-11-06T10:00:00Z" }])
    .route("GET /api/v1/cli/workspaces/:id/sessions", () => [structuredClone(current)])
    .route("PATCH /api/v1/cli/sessions/:id", (call: { body?: unknown }) => (current = { ...current, ...(call.body as Partial<CliSession>) }))
    .route("GET /api/v1/nodes", NODES)
    .route("GET /api/v1/nodes/:id", NODES[1])
    .route("GET /api/v1/nodes/:id/models", MODELS);
}

async function openSettings(fake: ReturnType<typeof setup>) {
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "CLI" }));
  await user.click(await screen.findByRole("button", { name: "Settings for Session 1" }));
  return { user, dialog: within(screen.getByRole("dialog")) };
}
const options = (select: HTMLElement) => within(select).getAllByRole("option").map((o) => o.textContent);

describe("choosing a computer's model", () => {
  it("lists the models installed on the chosen computer and saves the choice", async () => {
    const fake = setup();
    const { user, dialog } = await openSettings(fake);
    await user.selectOptions(await dialog.findByLabelText("Computer"), "n2");
    const list = await dialog.findByLabelText("Model");
    await waitFor(() => expect(options(list)).toEqual([
      "Default: big:14b",
      "big:14b · 9 GB · reasoning",
      "small:1b · 1.3 GB · tools",
      "embed (can't answer prompts)",
      "mystery:7b",
    ]));
    expect(within(list).getByRole("option", { name: /embed/ })).toBeDisabled();
    await user.selectOptions(list, "small:1b");
    await user.click(dialog.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/s1")[0]!.body).toMatchObject({ node_id: "n2", settings: { provider: "ollama", model: "small:1b" } }));
  });

  it("with Auto-select, offers what the online computers have and says where", async () => {
    const { dialog } = await openSettings(setup());
    const list = await dialog.findByLabelText("Model");
    await waitFor(() => expect(options(list)).toEqual(["Each computer's default", "big:14b · Desk, Laptop", "small:1b · Laptop"]));
    expect(within(dialog.getByLabelText("Computer")).getByRole("option", { name: "Attic (offline)" })).toBeDisabled();
  });

  it("keeps showing a saved model that is no longer installed", async () => {
    const fake = setup({ node_id: "n2", settings: { ...DEFAULT_CLI_SETTINGS, model: "gone:7b" } });
    const { dialog } = await openSettings(fake);
    const list = await dialog.findByLabelText("Model");
    await waitFor(() => expect(options(list)).toContain("gone:7b (not on this computer)"));
    expect(list).toHaveValue("gone:7b");
  });

  it("falls back to typing the name with an older controller", async () => {
    const fake = setup({ node_id: "n2" }).route("GET /api/v1/nodes/:id/models", () => { throw apiError(405, "Method Not Allowed"); });
    const { dialog } = await openSettings(fake);
    expect(await dialog.findByRole("textbox", { name: "Model (optional)" })).toBeInTheDocument();
  });

  it("shows which computer answered", async () => {
    const tasks = [{ id: "t1", type: "general", status: "succeeded", queued_at: "2026-11-06T10:00:00Z", payload: { prompt: "hi" }, result: { output: "hello", model: "small:1b", node_name: "Laptop" } }];
    renderApp(setup({ tasks }));
    await userEvent.setup().click(await screen.findByRole("button", { name: "CLI" }));
    expect(await screen.findByText("succeeded · small:1b on Laptop")).toBeInTheDocument();
  });
});

describe("the node page", () => {
  it("shows the models with what they can do, and sets or clears the default", async () => {
    let current = MODELS;
    const fake = setup()
      .route("GET /api/v1/nodes/:id/models", () => current)
      .route("PATCH /api/v1/nodes/:id", (call: { body?: unknown }) => {
        const choice = (call.body as { default_model: NodeModels["default_model"] }).default_model;
        current = { ...MODELS, default_model: choice, default_installed: !!choice, used_when_blank: choice ?? MODELS.used_when_blank };
        return NODES[1];
      });
    renderApp(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByText("Laptop"));
    const row = within(await screen.findByTestId("installed-small:1b"));
    expect(row.getByText("tools")).toBeInTheDocument();
    expect(within(screen.getByTestId("installed-embed")).getByText("can't answer prompts")).toBeInTheDocument();
    expect(within(screen.getByTestId("installed-mystery:7b")).getByText("abilities unknown")).toBeInTheDocument();
    const select = screen.getByLabelText("Default model");
    expect(options(select)[0]).toBe("Automatic: big:14b");
    await user.selectOptions(select, "small:1b");
    await user.click(screen.getByRole("button", { name: "Save default model" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/nodes/n2")[0]!.body).toEqual({ default_model: { runtime: "ollama", name: "small:1b" } }));
    expect(await screen.findByText("Laptop now uses small:1b by default")).toBeInTheDocument();
    await user.selectOptions(select, "");
    await user.click(screen.getByRole("button", { name: "Save default model" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/nodes/n2")[1]!.body).toEqual({ default_model: null }));
  });

  it("says so when the default is gone or there is no model", async () => {
    const fake = setup().route("GET /api/v1/nodes/:id/models", { ...MODELS, default_model: { runtime: "ollama", name: "gone:7b" } });
    renderApp(fake);
    await userEvent.setup().click(await screen.findByText("Laptop"));
    expect(await screen.findByText(/gone:7b is no longer on this computer/)).toBeInTheDocument();
  });
});

describe("more programs than Ollama on one computer", () => {
  const both: NodeModels = {
    default_model: null,
    default_installed: false,
    used_when_blank: { runtime: "ollama", name: "small:1b" },
    runtimes: [
      { name: "ollama", label: "Ollama", version: "0.32.6", answering: true, message: null, models: [model("small:1b")] },
      { name: "custom-localhost-11434", label: "Ollama (localhost:11434)", version: null, answering: true, message: null, models: [model("small:1b")] },
      { name: "lmstudio", label: "LM Studio", version: null, answering: false, message: "LM Studio isn't answering. Start it there, then try again.", models: [model("gemma", { tools: true })] },
      { name: "litellm", label: "LiteLLM", version: null, answering: false, message: "LiteLLM can send your prompts to other companies.", models: [] },
    ],
  };

  it("names the program, and saves it only when two hold the same model", async () => {
    const fake = setup({ node_id: "n2" }).route("GET /api/v1/nodes/:id/models", both);
    const { user, dialog } = await openSettings(fake);
    const list = await dialog.findByLabelText("Model");
    await waitFor(() => expect(options(list)).toEqual([
      "Default: small:1b",
      "small:1b · Ollama",
      "small:1b · Ollama (localhost:11434)",
      "gemma · tools · LM Studio · not answering",
    ]));
    await user.selectOptions(list, "small:1b · Ollama (localhost:11434)");
    await user.click(dialog.getByRole("button", { name: "Save settings" }));
    const saved = () => fake.apiCall("PATCH", "/api/v1/cli/sessions/s1").map((c) => (c.body as { settings: unknown }).settings);
    await waitFor(() => expect(saved()[0]).toMatchObject({ model: "small:1b", model_runtime: "custom-localhost-11434" }));

    await user.click(await screen.findByRole("button", { name: "Settings for Session 1" }));
    const again = within(screen.getByRole("dialog"));
    const second = await again.findByLabelText("Model");
    await waitFor(() => expect(within(second).getByRole("option", { name: "small:1b · Ollama (localhost:11434)" })).toHaveProperty("selected", true));
    await user.selectOptions(second, "gemma · tools · LM Studio · not answering");
    await user.click(again.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(saved()[1]).toMatchObject({ model: "gemma", model_runtime: null }));
  });

  it("shows each program on the node page, with what is wrong and what to do", async () => {
    const fake = setup().route("GET /api/v1/nodes/:id/models", both);
    renderApp(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByText("Laptop"));
    expect(await screen.findByText("Ollama 0.32.6")).toBeInTheDocument();
    expect(screen.getByText("LM Studio isn't answering. Start it there, then try again.")).toBeInTheDocument();
    expect(screen.getByText("LiteLLM can send your prompts to other companies.")).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Default model"), "small:1b · Ollama (localhost:11434)");
    await user.click(screen.getByRole("button", { name: "Save default model" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/nodes/n2")[0]!.body).toEqual({ default_model: { runtime: "custom-localhost-11434", name: "small:1b" } }));
  });

  it("says why there is no model yet", async () => {
    const fake = setup().route("GET /api/v1/nodes/:id/models", { ...both, used_when_blank: null, runtimes: [{ name: "jan", label: "Jan", version: null, answering: false, message: "Jan asks for a key.", models: [] }] });
    renderApp(fake);
    await userEvent.setup().click(await screen.findByText("Laptop"));
    expect(await screen.findByText("Jan asks for a key.")).toBeInTheDocument();
    expect(screen.getByText(/No local model found here yet/)).toBeInTheDocument();
  });
});
