import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { WorkflowAgent } from "../api/agentWorkflows";
import { DEFAULT_CLI_SETTINGS, type CliSettings } from "../api/cli";
import type { NodeModel, NodeModels } from "../api/types";
import { signedIn } from "./fakeTransport";
import { HARDWARE, recommendations } from "./hwFixtures";
import { renderApp } from "./render";

const model = (name: string, more: Partial<NodeModel> = {}): NodeModel => ({ name, can_chat: true, tools: true, vision: false, thinking: false, remote: false, size_gb: null, context_length: null, parameters: null, quantization: null, ...more });
const listing = (runtimes: NodeModels["runtimes"], more: Partial<NodeModels> = {}): NodeModels => ({ default_model: null, default_installed: false, used_when_blank: null, runtimes, ...more });
const unknown = { can_chat: null, tools: null, vision: null, thinking: null };
const DESK = { id: "n1", name: "Desk", status: "online", has_model: true };
const LAPTOP = { id: "n2", name: "Laptop", status: "online", has_model: true };

const names = (select: HTMLElement) => within(select).getAllByRole("option").map((o) => o.textContent);

// --- the page of a computer ----------------------------------------------------

function nodePage(models: NodeModels, node = LAPTOP, recs: Record<string, unknown> = {}) {
  const fake = signedIn()
    .route("GET /api/v1/nodes", [node])
    .route("GET /api/v1/nodes/:id", node)
    .route("GET /api/v1/nodes/:id/hardware", HARDWARE)
    .route("GET /api/v1/nodes/:id/models", models)
    .route("GET /api/v1/nodes/:id/recommendations", recommendations(recs))
    .on("open_official_link", true);
  renderApp(fake);
  return fake;
}

describe("what a model can do", () => {
  it("lets the user say it when the program doesn't, and take it back", async () => {
    let said = model("qwen", unknown);
    const fake = nodePage(listing([]));
    fake
      .route("GET /api/v1/nodes/:id/models", () => listing([{ name: "vllm", label: "vLLM", version: null, answering: true, message: null, models: [said, model("known")] }]))
      .route("PUT /api/v1/nodes/:id/models/abilities", (call: { body?: unknown }) => {
        const abilities = (call.body as { abilities: string[] | null }).abilities;
        said = abilities ? model("qwen", { can_chat: true, tools: abilities.includes("tools"), set_by_you: true }) : model("qwen", unknown);
        return listing([]);
      });
    const user = userEvent.setup();
    await user.click(await screen.findByText("Laptop"));
    const row = await screen.findByTestId("installed-qwen");
    expect(within(screen.getByTestId("installed-known")).queryByRole("button")).toBeNull(); // its program tells
    await user.click(within(row).getByRole("button", { name: "Set what qwen can do" }));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByLabelText("Answers prompts")).toBeChecked();
    await user.click(dialog.getByLabelText("Uses tools"));
    await user.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(fake.apiCall("PUT", "/api/v1/nodes/n2/models/abilities")[0]!.body).toEqual({ runtime: "vllm", name: "qwen", abilities: ["completion", "tools"] }));
    expect(await within(screen.getByTestId("installed-qwen")).findByText("set by you")).toBeInTheDocument();
    expect(within(screen.getByTestId("installed-qwen")).getByText("tools")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Set what qwen can do" }));
    const again = within(screen.getByRole("dialog"));
    expect(again.getByLabelText("Uses tools")).toBeChecked();
    await user.click(again.getByRole("button", { name: "Forget" }));
    await waitFor(() => expect(fake.apiCall("PUT", "/api/v1/nodes/n2/models/abilities")[1]!.body).toMatchObject({ abilities: null }));
  });

  it("says whether it fits, what the owner limits, and how to start a closed program", async () => {
    const closed = "LM Studio is installed, but its server isn't running. Run there: lms server start";
    nodePage(listing([
      { name: "ollama", label: "Ollama", version: "1", answering: true, message: null, models: [model("small", { fit: "gpu" }), model("huge", { fit: "no" })] },
      { name: "lmstudio", label: "LM Studio", version: null, answering: false, message: closed, models: [] },
    ], { limited: true }));
    await userEvent.setup().click(await screen.findByText("Laptop"));
    expect(within(await screen.findByTestId("installed-small")).getByText("Fits on the GPU")).toBeInTheDocument();
    expect(within(screen.getByTestId("installed-huge")).getByText("Doesn't fit")).toBeInTheDocument();
    expect(screen.getByText(closed)).toBeInTheDocument();
    expect(screen.getByText(/lets Lycosa use only some of its models/)).toBeInTheDocument();
  });
});

describe("a computer without a model", () => {
  const empty = { ...LAPTOP, has_model: false };

  it("is named at once with the best model for it, until one appears", async () => {
    const fake = nodePage(listing([]), empty);
    expect(await screen.findByText(/Laptop has no local model that can answer now\. Best for its hardware: Qwen3\.6 27B\./)).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "See what to do" }));
    expect(await screen.findByText("Models on this computer")).toBeInTheDocument();
    fake.route("GET /api/v1/nodes", [LAPTOP]).route("GET /api/v1/nodes/:id", LAPTOP);
    await user.click(screen.getByRole("button", { name: "Back" }));
    await user.click(await screen.findByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(screen.queryByText(/has no local model/)).toBeNull());
  });

  it("gets the command for Ollama, and the file for a program that loads one", async () => {
    nodePage(listing([]), empty, { programs: [{ id: "ollama", label: "Ollama", takes: "ollama" }, { id: "lmstudio", label: "LM Studio", takes: "gguf" }] });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "See what to do" }));
    const pick = within(await screen.findByTestId("model-qwen3.6-27b"));
    expect(pick.getByText("ollama pull qwen3.6:27b-q4_K_M")).toBeInTheDocument();
    expect(pick.getByText("Lycosa's list has no official GGUF file of it for LM Studio.")).toBeInTheDocument();
    await user.click(pick.getByRole("button", { name: "Copy the command for Qwen3.6 27B" }));
    expect(await navigator.clipboard.readText()).toBe("ollama pull qwen3.6:27b-q4_K_M");
    expect(screen.queryByRole("button", { name: "Get Ollama" })).toBeNull();
  });

  it("whose hardware suits none is sent to another computer or a cloud account", async () => {
    const all = recommendations();
    nodePage(listing([]), empty, { top_picks: {}, models: all.models.map((m) => ({ ...m, verdict: "no", top_pick_for: [] })) });
    expect(await screen.findByText(/No model in Lycosa's list fits its hardware\. Use another computer/)).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "See what to do" }));
    expect(await screen.findByText(/No model in Lycosa's list fits this computer\. Use another computer/)).toBeInTheDocument();
  });
});

// --- an agent on a computer's own model ------------------------------------------

const MODELS = listing([{ name: "ollama", label: "Ollama", version: "1", answering: true, message: null, models: [model("small:1b"), model("away", { remote: true })] }], { used_when_blank: { runtime: "ollama", name: "small:1b" } });

function withAgent(settings: Partial<CliSettings> = {}, node_id: string | null = null) {
  let agent = {
    id: "a1", workspace_id: "w1", name: "Coder", archived: false, node_id, settings: { ...DEFAULT_CLI_SETTINGS, ...settings }, tasks: [], agent: null,
    created_at: "2026-12-24T08:00:00Z", purpose: null, color: null, depends_on: [], position: null,
  } as unknown as WorkflowAgent;
  const spaces = (call: { query?: [string, string][] }) => (call.query?.[0]?.[1] === "workflow" ? [{ id: "w1", name: "Shop", created_at: "" }] : [{ id: "c1", name: "lab", created_at: "" }]);
  const fake = signedIn()
    .route("GET /api/v1/cli/workspaces", spaces)
    .route("GET /api/v1/cli/workspaces/:id/board", () => ({ agents: [structuredClone(agent)], run: null }))
    .route("GET /api/v1/cli/workspaces/:id/sessions", () => [structuredClone(agent)])
    .route("PATCH /api/v1/cli/sessions/:id", (call: { body?: unknown }) => (agent = { ...agent, ...(call.body as object) }))
    .route("GET /api/v1/nodes", [DESK, LAPTOP])
    .route("GET /api/v1/nodes/:id/models", MODELS)
    .route("GET /api/v1/agent/nodes/:id/workspaces", { workspaces: ["C:\\lab"], tools: [], commands: { available: false } });
  renderApp(fake);
  return fake;
}

async function agentSettings(page: "Workflows" | "CLI") {
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: page }));
  if (page === "CLI") await user.click(await screen.findByRole("button", { name: "Settings for Coder" }));
  else {
    await user.click((await screen.findAllByText("Coder"))[0]!);
    await user.click(await screen.findByRole("button", { name: "Change" }));
  }
  const dialog = within(screen.getByRole("dialog"));
  const mode = dialog.getByLabelText("Mode");
  await user.selectOptions(mode, "agent");
  return { user, dialog };
}

describe("an agent in Workflows on a computer's own model", () => {
  it("chooses the model's computer apart from the tools' computer, and says what travels", async () => {
    const fake = withAgent();
    const { user, dialog } = await agentSettings("Workflows");
    expect(dialog.queryByText(/Agent modes need/)).toBeNull();
    await user.selectOptions(dialog.getByLabelText("Computer (runs the tools)"), "n1");
    await user.click(dialog.getByRole("button", { name: "Save settings" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("Choose the computer that runs the model.");
    await user.selectOptions(dialog.getByLabelText("Computer (runs the model)"), "n2");
    expect(dialog.getByText(/The model runs on Laptop\. The tools run on Desk, and only there\..*without encryption/)).toBeInTheDocument();
    await waitFor(() => expect(names(dialog.getByLabelText("Model"))).toContain("small:1b · tools"));
    await user.selectOptions(dialog.getByLabelText("Model"), "small:1b");
    await user.click(dialog.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/a1")[0]!.body).toMatchObject({
      node_id: "n2",
      settings: { provider: "ollama", route: null, llm_account_id: null, model: "small:1b", agent: { mode: "agent", node_id: "n1", workspace: "C:\\lab" } },
    }));
    expect(await screen.findByText("small:1b on Laptop")).toBeInTheDocument();
    expect(screen.getByText("Tools run on Desk")).toBeInTheDocument();
    expect(screen.getByTitle("small:1b on Laptop")).toBeInTheDocument(); // on its card
  });

  it("says before the choice which computer's files can't be used yet, and still offers its models", async () => {
    const fake = withAgent();
    fake.route("GET /api/v1/nodes", [{ ...LAPTOP, tools_refused: "Lycosa can't work on Laptop's files yet." }, DESK]);
    const { user, dialog } = await agentSettings("Workflows");
    const tools = dialog.getByLabelText("Computer (runs the tools)");
    expect(within(tools).getByRole("option", { name: "Laptop (not encrypted yet: only its models)" })).toBeDisabled();
    expect(tools).toHaveValue("n1"); // the first one that can
    await user.selectOptions(dialog.getByLabelText("Computer (runs the model)"), "n2");
    expect(dialog.getByLabelText("Computer (runs the model)")).toHaveValue("n2");
  });

  it("asks before files go to a model that can answer elsewhere", async () => {
    const fake = withAgent({}, "n2");
    const { user, dialog } = await agentSettings("Workflows");
    await waitFor(() => expect(names(dialog.getByLabelText("Model")).some((n) => n?.startsWith("away"))).toBe(true));
    await user.selectOptions(dialog.getByLabelText("Model"), "away");
    await user.click(dialog.getByRole("button", { name: "Save settings" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("somebody else's servers");
    await user.click(dialog.getByLabelText(/can answer on somebody else's servers/));
    await user.click(dialog.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/a1")[0]!.body).toMatchObject({ settings: { agent: { cloud_consent: true } } }));
  });
});

describe("the CLI page", () => {
  it("offers a computer's own model to an agent too, on one computer or two", async () => {
    const fake = withAgent();
    const { user, dialog } = await agentSettings("CLI");
    expect(dialog.queryByText(/Agent modes need/)).toBeNull();
    await user.selectOptions(dialog.getByLabelText("Computer (runs the tools)"), "n1");
    await user.click(dialog.getByRole("button", { name: "Save settings" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("Choose the computer that runs the model.");
    await user.selectOptions(dialog.getByLabelText("Computer (runs the model)"), "n1");
    expect(dialog.getByText("The model and the tools run on Desk. Nothing leaves it.")).toBeInTheDocument();
    await waitFor(() => expect(names(dialog.getByLabelText("Model"))).toContain("small:1b · tools"));
    await user.selectOptions(dialog.getByLabelText("Model"), "small:1b");
    await user.click(dialog.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/a1")[0]!.body).toMatchObject({
      node_id: "n1",
      settings: { provider: "ollama", route: null, llm_account_id: null, model: "small:1b", agent: { mode: "agent", node_id: "n1", workspace: "C:\\lab" } },
    }));
  });

  it("asks before files go to a model that can answer elsewhere", async () => {
    const fake = withAgent({}, "n2");
    const { user, dialog } = await agentSettings("CLI");
    await waitFor(() => expect(names(dialog.getByLabelText("Model")).some((n) => n?.startsWith("away"))).toBe(true));
    await user.selectOptions(dialog.getByLabelText("Model"), "away");
    await user.click(dialog.getByRole("button", { name: "Save settings" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("somebody else's servers");
    expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/a1")).toHaveLength(0);
  });

  it("still refuses an agent without a model that can use tools", async () => {
    const fake = withAgent({ provider: "anthropic" }, "n2");
    const { user, dialog } = await agentSettings("CLI");
    await user.click(dialog.getByRole("button", { name: "Save settings" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("Choose the provider Ollama (local) for that.");
    expect(fake.apiCall("PATCH", "/api/v1/cli/sessions/a1")).toHaveLength(0);
  });
});
