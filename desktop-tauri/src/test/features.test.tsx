import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { displayPath } from "../api/format";
import { OPERATOR, STANDALONE_OFF, apiError, session, signedIn } from "./fakeTransport";
import { HARDWARE, recommendations } from "./hwFixtures";
import { openPage, openNode, renderApp } from "./render";

const NODE = {
  id: "n1",
  name: "gpu-box",
  status: "online",
  role: null,
  recommended_role: "ai_compute",
  recommendation_confidence: 0.82,
  recommendation_rationale: ["has a GPU"],
  cpu_cores: 16,
  ram_gb: 64,
  storage_gb: 1000,
  os_name: "Windows 11",
  hardware_profile: { cpu_model: "Ryzen 9", gpus: [{ model: "RTX 4090", vram_gb: 24 }], runtimes: [{ name: "ollama", models: ["llama3.2:1b"] }] },
  last_heartbeat_at: new Date().toISOString(),
  metrics: { cpu_percent: 12.4, ram_percent: 40, disk_percent: 70, running_tasks: 1, gpus: [{ index: 0, name: "RTX 4090", utilization_percent: 55, memory_percent: 30, memory_used_mb: 7372, memory_total_mb: 24576, temperature_c: 61 }] },
  agent_url: "http://10.0.0.7:8010",
};

const go = openPage;

describe("nodes", () => {
  it("lists nodes and opens a node's details", async () => {
    const fake = signedIn()
      .route("GET /api/v1/nodes", [NODE])
      .route("GET /api/v1/nodes/:id", NODE)
      .route("GET /api/v1/nodes/:id/hardware", HARDWARE)
      .route("GET /api/v1/nodes/:id/recommendations", recommendations());
    localStorage.setItem("lycosa_nodes_list", "1");
    renderApp(fake);
    const row = (await screen.findByRole("cell", { name: "gpu-box" })).closest("tr")!;
    expect(within(row).getByText("ai_compute (82%)")).toBeInTheDocument();
    expect(within(row).getByText("12%")).toBeInTheDocument();
    await userEvent.setup().click(row);
    expect(await screen.findByText("Hardware")).toBeInTheDocument();
    expect(await screen.findByText(/Ryzen 9 \(16 cores \/ 32 threads\)/)).toBeInTheDocument();
    expect(screen.getByText("NVIDIA GeForce RTX 4090")).toBeInTheDocument();
    expect(screen.getByText("GPU 0: RTX 4090")).toBeInTheDocument();
    expect(await screen.findByText("Best models for this computer")).toBeInTheDocument();
    expect(await screen.findByText("Qwen3.6 27B")).toBeInTheDocument();
  });

  it("sets a role, opens the official download page, then rescans", async () => {
    const fake = signedIn()
      .route("GET /api/v1/nodes", [NODE])
      .route("GET /api/v1/nodes/:id", NODE)
      .route("PATCH /api/v1/nodes/:id", { ...NODE, role: "ai_compute" })
      .route("POST /api/v1/nodes/:id/models/rescan", { models: ["qwen3.6:27b"] })
      .route("GET /api/v1/nodes/:id/hardware", HARDWARE)
      .route("GET /api/v1/nodes/:id/recommendations", recommendations())
      .on("open_official_link", true);
    renderApp(fake);
    const user = userEvent.setup();
    await openNode("gpu-box");
    await user.click(await screen.findByRole("button", { name: "Save" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/nodes/n1")[0]!.body).toEqual({ role: "ai_compute" }));
    expect(await screen.findByText("Role set to ai_compute")).toBeInTheDocument();
    // Lycosa never installs: no Install button, only the official page
    expect(screen.queryByRole("button", { name: "Install" })).toBeNull();
    await user.click(await screen.findByRole("button", { name: "Get Qwen3.6 27B" }));
    await waitFor(() => expect(fake.called("open_official_link")[0]!.args).toEqual({ url: "https://ollama.com/library/qwen3.6:27b-q4_K_M" }));
    expect(fake.apiCall("POST", "/api/v1/nodes/n1/models")).toHaveLength(0);
    await user.click(await screen.findByRole("button", { name: "Rescan models" }));
    expect(await screen.findByText("gpu-box has 1 model installed")).toBeInTheDocument();
    expect(fake.apiCall("POST", "/api/v1/nodes/n1/models/rescan")).toHaveLength(1);
  });

  it("deletes a node after confirmation (admin only)", async () => {
    const fake = signedIn()
      .route("GET /api/v1/nodes", [NODE])
      .route("GET /api/v1/nodes/:id", NODE)
      .route("GET /api/v1/nodes/:id/hardware", HARDWARE)
      .route("GET /api/v1/nodes/:id/recommendations", recommendations())
      .route("DELETE /api/v1/nodes/:id", null);
    renderApp(fake);
    const user = userEvent.setup();
    await openNode("gpu-box");
    await user.click(await screen.findByRole("button", { name: "Delete node" }));
    expect(screen.getByRole("dialog", { name: "Delete gpu-box?" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("gpu-box deleted")).toBeInTheDocument();
    expect(fake.apiCall("DELETE", "/api/v1/nodes/n1")).toHaveLength(1);
  });

  it("operators get no add or delete controls", async () => {
    const fake = signedIn(OPERATOR).route("GET /api/v1/nodes", [NODE]);
    renderApp(fake);
    await within(await screen.findByRole("navigation", { name: "Nodes" })).findByRole("button", { name: "gpu-box" });
    expect(screen.queryByRole("button", { name: "Add node" })).not.toBeInTheDocument();
  });

  it("scans the LAN and flags unregistered agents", async () => {
    const fake = signedIn()
      .route("GET /api/v1/nodes", [NODE])
      .on("lan_scan", [
        { name: "gpu-box", address: "10.0.0.7", port: 8010, version: "0.5.0" },
        { name: "laptop", address: "10.0.0.9", port: 8010, version: null },
      ]);
    renderApp(fake);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Find on the network" }));
    const found = await screen.findByRole("region", { name: "Found on the network" });
    expect(within(found).getByText("10.0.0.7:8010 · v0.5.0 · is one of your nodes")).toBeInTheDocument();
    expect(within(found).getByText("10.0.0.9:8010 · not registered")).toBeInTheDocument();
    await userEvent.setup().click(within(found).getByRole("button", { name: "Add" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("explains a failed scan", async () => {
    const fake = signedIn().on("lan_scan", () => {
      throw { kind: "internal", message: "LAN scan failed: no interfaces" };
    });
    renderApp(fake);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Find on the network" }));
    expect(await screen.findByText(/no interfaces — mDNS needs UDP 5353/)).toBeInTheDocument();
  });

  it("mints a node key once and shows the command with the LAN IP for a localhost controller", async () => {
    const local = [{ id: "p1", name: "Docker here", baseUrl: "http://localhost:8000", kind: "remote", signedIn: true }];
    const fake = signedIn()
      .on("session_restore", session({ profiles: local }))
      .on("lan_ipv4", "192.168.1.20")
      .route("POST /api/v1/admin/api-keys", { id: "k", name: "garage", api_key: "lyc_abcd1234_SECRET" });
    renderApp(fake);
    const user = userEvent.setup();
    fake.route("GET /healthz", { status: "ok", version: "0.8.0" });
    await user.click(await screen.findByRole("button", { name: "Add node" }));
    await user.type(screen.getByLabelText("Key name"), "garage");
    await user.click(screen.getByRole("button", { name: "Create key" }));
    expect(await screen.findByText("Copy this key now — it will not be shown again.")).toBeInTheDocument();
    expect(fake.apiCall("POST", "/api/v1/admin/api-keys")[0]!.body).toEqual({ name: "garage", role: "node" });
    expect(screen.getByText("lycosa-agent run --controller-url http://192.168.1.20:8000 --api-key lyc_abcd1234_SECRET")).toBeInTheDocument();
    expect(screen.getByText(/Chat apps can remove the _ signs/)).toBeInTheDocument();
    expect(await screen.findByText(/\/Lycosa\/v0\.8\.0\/scripts\/install-agent\.ps1/)).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("New device operating system"), "unix");
    expect(screen.getByText(/install-agent\.sh/)).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("New device operating system"), "windows");
    expect(screen.getByText(/install-agent\.ps1/)).toBeInTheDocument();
    expect(fake.apiCall("POST", "/api/v1/admin/api-keys")).toHaveLength(1);
  });

  const HERE = [{ id: "p1", name: "This computer", baseUrl: "http://127.0.0.1:18000", kind: "local", signedIn: true }];
  const RUNNING = { ...STANDALONE_OFF, phase: "running", enabled: true, apiUrl: "http://127.0.0.1:18000" };

  it("makes no key until other computers can reach this one, and offers the switch", async () => {
    const fake = signedIn()
      .on("session_restore", session({ profiles: HERE }))
      .on("standalone_status", RUNNING)
      .on("lan_ipv4", "192.168.1.20")
      .on("firewall_allowed", false)
      .on("firewall_allow", null)
      .on("standalone_set_network", () => null)
      .route("POST /api/v1/admin/api-keys", { id: "k", name: "garage", api_key: "lyc_abcd1234_SECRET" });
    renderApp(fake);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add node" }));
    const dialog = within(await screen.findByRole("dialog"));
    expect(dialog.getByText(/because Network is off/)).toBeInTheDocument();
    expect(dialog.queryByRole("button", { name: "Create key" })).not.toBeInTheDocument();
    expect(dialog.queryByText(/18000/)).not.toBeInTheDocument();

    await user.click(dialog.getByRole("button", { name: "Turn on Network" }));
    expect(fake.called("standalone_set_network")[0]!.args).toEqual({ exposeOnLan: true, lanPort: 8000 });
    act(() => fake.emit("lycosa://standalone", { ...RUNNING, exposeOnLan: true, phase: "starting" }));
    expect(await dialog.findByText(/restarts with Network on/)).toBeInTheDocument();
    act(() => fake.emit("lycosa://standalone", { ...RUNNING, exposeOnLan: true }));

    // the firewall can be allowed right here, too
    await user.click(await dialog.findByRole("button", { name: "Allow in Windows Firewall" }));
    expect(fake.called("firewall_allow")).toHaveLength(1);
    await user.type(dialog.getByLabelText("Key name"), "garage");
    await user.click(dialog.getByRole("button", { name: "Create key" }));
    expect(await dialog.findByText("lycosa-agent run --controller-url http://192.168.1.20:8000 --api-key lyc_abcd1234_SECRET")).toBeInTheDocument();
  });

  it("prints no address when this computer isn't on a network", async () => {
    const fake = signedIn().on("session_restore", session({ profiles: HERE })).on("standalone_status", { ...RUNNING, exposeOnLan: true }).on("lan_ipv4", null);
    renderApp(fake);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Add node" }));
    expect(await screen.findByText(/found no network address/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create key" })).not.toBeInTheDocument();
  });

  it("says when an online computer can't receive tasks, and when its agent is old", async () => {
    const cut = { ...NODE, unreachable: "gpu-box refused the connection at http://10.0.0.7:8010.", agent_version: "0.6.0", agent_outdated: true };
    const fake = signedIn()
      .route("GET /api/v1/nodes", [cut])
      .route("GET /api/v1/nodes/:id", cut)
      .route("GET /api/v1/nodes/:id/hardware", HARDWARE)
      .route("GET /api/v1/nodes/:id/recommendations", recommendations());
    localStorage.setItem("lycosa_nodes_list", "1");
    renderApp(fake);
    expect(await screen.findByText(/online, but it can't receive tasks\. gpu-box refused the connection/)).toBeInTheDocument();
    const cell = await screen.findByRole("cell", { name: "gpu-box" });
    expect(cell.closest("tr")).toHaveTextContent("online, no tasks");
    await userEvent.setup().click(cell);
    expect(await screen.findByText(/lycosa-agent 0\.6\.0/)).toBeInTheDocument();
    expect(screen.getByText(/older than this controller\. Install it again on gpu-box/)).toBeInTheDocument();
  });
});

// CLI session, task history and Phantom flows are covered in cli.test.tsx.

// The board of agents is covered in workflows.test.tsx.
const openSteps = async () => {
  await go("Workflows");
  await go("Steps");
};

describe("step workflows", () => {
  const WF = { id: "w1", name: "Plan and do", description: null, definition: { steps: [{ id: "plan", kind: "task" }, { id: "gate", kind: "approval" }] } };

  it("refuses invalid JSON before calling the controller", async () => {
    const fake = signedIn().route("GET /api/v1/workflows", []);
    renderApp(fake);
    await openSteps();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "New step workflow" }));
    const definition = screen.getByLabelText("Definition (JSON)");
    await user.clear(definition);
    await user.type(definition, "{{not json");
    await user.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByText(/Definition is not valid JSON/)).toBeInTheDocument();
    expect(fake.apiCall("POST", "/api/v1/workflows")).toHaveLength(0);
  });

  it("shows the controller's reason when a delete is refused", async () => {
    const fake = signedIn()
      .route("GET /api/v1/workflows", [WF])
      .route("DELETE /api/v1/workflows/:id", () => {
        throw apiError(409, "A run is waiting for approval; approve or reject it first");
      });
    renderApp(fake);
    await openSteps();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Delete workflow" }));
    await user.click(screen.getByRole("button", { name: "Delete" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("approve or reject it first");
  });

  it("views a definition", async () => {
    renderApp(signedIn().route("GET /api/v1/workflows", [WF]));
    await openSteps();
    await userEvent.setup().click(await screen.findByRole("button", { name: "View" }));
    const dialog = screen.getByRole("dialog", { name: "Plan and do" });
    expect(within(dialog).getByText("2. gate · approval")).toBeInTheDocument();
  });

  it("runs, then approves a paused run", async () => {
    const paused = { id: "r1", workflow_id: "w1", status: "paused", input: "ship it", current_step: "gate", step_runs: [{ step_id: "plan", kind: "task", status: "succeeded", attempt: 1, output: "the plan" }, { step_id: "gate", kind: "approval", status: "pending_approval", attempt: 1 }] };
    const fake = signedIn()
      .route("GET /api/v1/workflows", [WF])
      .route("POST /api/v1/workflows/:id/run", paused)
      .route("GET /api/v1/workflows/:id/runs/:run", paused)
      .route("POST /api/v1/workflows/:id/runs/:run/approve", { ...paused, status: "succeeded" });
    renderApp(fake);
    await openSteps();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Run" }));
    await user.type(screen.getByLabelText("Input"), "ship it");
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Run" }));
    expect(await screen.findByText("Status: paused (at gate)")).toBeInTheDocument();
    expect(screen.getByText("task · succeeded")).toBeInTheDocument();
    fake.route("GET /api/v1/workflows/:id/runs/:run", { ...paused, status: "succeeded", current_step: null });
    await user.click(screen.getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/workflows/w1/runs/r1/approve")[0]!.body).toEqual({ approved: true }));
    expect(await screen.findByText("Status: succeeded")).toBeInTheDocument();
  });
});

describe("knowledge", () => {
  it("creates a collection, uploads through the picker and retrieves", async () => {
    const fake = signedIn()
      .route("GET /api/v1/knowledge/collections", [{ id: "c1", name: "docs", description: "Manuals", embedding_backend: "hashing" }])
      .route("POST /api/v1/knowledge/collections", { id: "c2", name: "new", embedding_backend: "hashing" })
      .route("GET /api/v1/knowledge/collections/:id/documents", [{ id: "d1", filename: "guide.pdf", status: "embedded", chunk_count: 4, size_bytes: 2048 }])
      .on("knowledge_upload", [
        { filename: "notes.txt", document: { id: "d2", filename: "notes.txt", status: "embedded", chunk_count: 1, size_bytes: 10 } },
        { filename: "sheet.xlsx", document: { id: "d3", filename: "sheet.xlsx", status: "failed", chunk_count: 0, size_bytes: 10, error: "contained no extractable text" } },
        { filename: "huge.pdf", error: "the file is 90 MB; uploads are limited to 64 MB" },
      ])
      .route("POST /api/v1/knowledge/retrieve", { chunks: [{ text: "Reset the router", source: "guide.pdf", collection: "docs", score: 0.91 }] });
    renderApp(fake);
    await go("Knowledge");
    expect(await screen.findByText("1 document · Manuals")).toBeInTheDocument();
    const user = userEvent.setup();
    expect(screen.getByText("2.0 KB · 4 chunks")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add files" }));
    const results = await screen.findByRole("alert");
    expect(within(results).getByText("1 of 3 documents added")).toBeInTheDocument();
    expect(results).toHaveTextContent("sheet.xlsx: contained no extractable text");
    expect(results).toHaveTextContent("huge.pdf: the file is 90 MB; uploads are limited to 64 MB");
    expect(fake.called("knowledge_upload")[0]!.args).toEqual({ collectionId: "c1" });
    await user.click(screen.getByRole("tab", { name: "Try a question" }));
    await user.type(screen.getByLabelText("Query"), "router");
    await user.click(screen.getByRole("button", { name: "Retrieve" }));
    expect(await screen.findByText("Reset the router")).toBeInTheDocument();
    expect(fake.apiCall("POST", "/api/v1/knowledge/retrieve")[0]!.body).toEqual({ query: "router", collection: "docs", top_k: 5 });
    await user.click(screen.getByRole("button", { name: "New collection" }));
    await user.type(screen.getByLabelText("Name"), "new");
    await user.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/knowledge/collections")[0]!.body).toEqual({ name: "new" }));
  });
});

describe("dialogs", () => {
  it("stay open when Escape closes a list inside them", async () => {
    renderApp(signedIn().route("GET /api/v1/llm/providers", []));
    await go("Providers");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Test a route/ }));
    const list = within(await screen.findByRole("dialog")).getByLabelText<HTMLSelectElement>("Route");
    // while its list is open, the focus is on one of its options
    fireEvent.keyDown(list.options[0]!, { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.keyDown(list, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("upload results", () => {
  const doc = (filename: string, extra = {}) => ({ id: filename, filename, status: "embedded", chunk_count: 2, size_bytes: 10, ...extra });
  const open = async (outcomes: unknown) => {
    const fake = signedIn()
      .route("GET /api/v1/knowledge/collections", [{ id: "c1", name: "docs", embedding_backend: "hashing" }])
      .route("GET /api/v1/knowledge/collections/:id/documents", [])
      .on("knowledge_upload", outcomes);
    renderApp(fake);
    await go("Knowledge");
    const user = userEvent.setup();
    await screen.findByRole("heading", { name: "docs" });
    await user.click(screen.getByRole("button", { name: "Add files" }));
    return user;
  };

  it("keeps every failure of a big upload on screen until dismissed", async () => {
    // toasts kept only the last four: the missing first file went unnoticed
    const added = Array.from({ length: 10 }, (_, i) => ({ filename: `f${i}.txt`, document: doc(`f${i}.txt`) }));
    const user = await open([{ filename: "gone.pdf", error: "The system cannot find the file specified." }, ...added]);
    const results = await screen.findByRole("alert");
    expect(results).toHaveTextContent("10 of 11 documents added");
    expect(results).toHaveTextContent("gone.pdf: The system cannot find the file specified.");
    await user.click(screen.getByRole("button", { name: "Dismiss upload results" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("says what one file became, and nothing when the picker is cancelled", async () => {
    await open([{ filename: "notes.md", document: doc("notes.md") }]);
    expect(await screen.findByText("notes.md: embedded as 2 chunks")).toBeInTheDocument();
    cleanup();
    await open(null);
    await waitFor(() => expect(screen.getByRole("button", { name: "Add files" })).toBeEnabled());
    expect(screen.queryByRole("button", { name: "Dismiss upload results" })).not.toBeInTheDocument();
  });
});

describe("folder paths", () => {
  it("are shown as people write them", () => {
    expect(displayPath("\\\\?\\C:\\Users\\me\\lab")).toBe("C:\\Users\\me\\lab");
    expect(displayPath("\\\\?\\UNC\\server\\share")).toBe("\\\\server\\share");
    expect(displayPath("/home/me/lab")).toBe("/home/me/lab");
  });

  it("keep their stored form when one is removed on This computer", async () => {
    const fake = signedIn().on("standalone_status", { ...STANDALONE_OFF, localNode: true, workspaceFolders: ["\\\\?\\C:\\lab", "\\\\?\\C:\\old"] });
    fake.on("standalone_set_workspace_folders", { ...STANDALONE_OFF, localNode: true, workspaceFolders: [] });
    renderApp(fake);
    await go("This computer");
    expect(await screen.findByText("C:\\lab")).toBeInTheDocument();
    await userEvent.setup().click(screen.getAllByRole("button", { name: "Remove" })[1]!);
    await waitFor(() => expect(fake.called("standalone_set_workspace_folders")[0]!.args).toEqual({ folders: ["\\\\?\\C:\\lab"] }));
  });
});

describe("providers", () => {
  const OPENAI = { id: "openai", display_name: "OpenAI", kind: "cloud", auth_methods: ["api_key"], credential_required: true, base_url_mode: "fixed", default_base_url: "https://api.openai.com/v1", capabilities: { streaming: true, vision: null, tool_calling: false }, docs_url: "" };
  const CLAUDE = { id: "claude_subscription", display_name: "Claude subscription", kind: "node", auth_methods: ["node_sign_in"], credential_required: false, base_url_mode: "fixed", default_base_url: "", capabilities: { streaming: true }, docs_url: "", notes: ["Runs Claude Code on your node"] };
  const ACCOUNT = { id: "a1", provider: "openai", provider_name: "OpenAI", label: "Work", scope: "personal", mine: true, usable: true, manageable: true, auth_method: "api_key", base_url: "https://api.openai.com/v1", is_local: false, status: "active", api_access: "unknown", credential_configured: true };

  /** Open a provider on the Providers page, where its kind stands. */
  const openProvider = async (kind: "API keys" | "Local" | null, name: string, button: "Manage" | "About" | "Connect" = "Manage") => {
    await go("Providers");
    const user = userEvent.setup();
    if (kind) await user.click(await screen.findByRole("tab", { name: kind }));
    const line = await screen.findByRole("region", { name });
    await user.click(within(line).getByRole("button", { name: button === "Connect" ? "Connect" : `${button} ${name}` }));
    return { user, line };
  };

  it("lists providers with capability chips and tests an account", async () => {
    const fake = signedIn()
      .route("GET /api/v1/llm/providers", [OPENAI])
      .route("GET /api/v1/llm/accounts", [ACCOUNT])
      .route("POST /api/v1/llm/accounts/:id/test", { status: "unauthorized", api_access: "unavailable", detail: "key refused", subscription_note: "ChatGPT Plus is not API access" });
    renderApp(fake);
    const { user } = await openProvider("API keys", "OpenAI");
    expect(await screen.findByText("✓ Streaming")).toBeInTheDocument();
    expect(screen.getByText("? Vision")).toBeInTheDocument();
    expect(screen.getByText("✗ Tools")).toBeInTheDocument();
    expect(screen.getByText(/Personal · API access: not tested yet/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Test" }));
    const dialog = await screen.findByRole("dialog", { name: "Test · Work" });
    expect(dialog).toHaveTextContent("OpenAI rejected this key. Check that it was copied whole, or replace it with Update key.");
    expect(dialog).not.toHaveTextContent(/connected/i); // "Account connected" sat above the rejection
    expect(dialog).toHaveTextContent("ChatGPT Plus is not API access");
  });

  it("labels billing, flags a rejected key and replaces it in place with Update key", async () => {
    const PROVIDER = { ...OPENAI, billing_label: "API key, billed by the provider" };
    const REJECTED = { ...ACCOUNT, billing_label: "API key, billed by the provider", credential_status: "invalid", credential_fix: "update_key", last_test_detail: "The provider rejected the credential; check or replace the API key" };
    const fake = signedIn()
      .route("GET /api/v1/llm/providers", [PROVIDER])
      .route("GET /api/v1/llm/accounts", [REJECTED])
      .route("PATCH /api/v1/llm/accounts/:id", { ...REJECTED, credential_status: "untested" })
      .route("POST /api/v1/llm/accounts/:id/test", { status: "ready", models_available: 3, latency_ms: 40 });
    renderApp(fake);
    const { user, line } = await openProvider("API keys", "OpenAI");
    expect(within(line).getByText("Needs a look")).toBeInTheDocument();
    expect(line).toHaveTextContent("API key, billed by the provider");
    expect(screen.getByText("The provider rejected this key. Update the key.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Update key" }));
    const dialog = await screen.findByRole("dialog", { name: "Update key · Work" });
    expect(within(dialog).getByRole("button", { name: "Save key" })).toBeDisabled();
    await user.type(within(dialog).getByLabelText("New API key"), "sk-new-key-1234");
    await user.click(within(dialog).getByRole("button", { name: "Save key" }));
    expect(await within(dialog).findByText("Connected. 3 model(s) available (40 ms).")).toBeInTheDocument();
    const sent = fake.apiCall("PATCH", "/api/v1/llm/accounts/a1")[0]!;
    expect(sent.body).toEqual({ api_key: "sk-new-key-1234" });
    expect(sent.secret).toBe(true);
    expect(within(dialog).queryByLabelText("New API key")).toBeNull(); // the key is not kept on screen
  });

  it("shows a free tier that may train on your data, and no Update key for sign-in plans", async () => {
    const GEMINI = { ...OPENAI, id: "gemini", display_name: "Google Gemini", billing_label: "API key, billed by the provider", free_may_train: true, free_may_train_label: "Free, may train on your data", data_notice: "Free quota prompts may be used." };
    const CHATGPT = { ...OPENAI, id: "chatgpt", display_name: "ChatGPT plan", group: "plans", auth_methods: ["oauth_subscription"], billing_label: "Plan sign-in (your subscription)" };
    const PLAN = { ...ACCOUNT, id: "c1", provider: "chatgpt", provider_name: "ChatGPT plan", label: "Plus", auth_method: "oauth_subscription", credential_status: "invalid", credential_fix: "sign_in_again" };
    renderApp(signedIn().route("GET /api/v1/llm/providers", [GEMINI, CHATGPT]).route("GET /api/v1/llm/accounts", [PLAN]));
    const { user, line } = await openProvider(null, "ChatGPT plan");
    expect(line).toHaveTextContent("Plan sign-in (your subscription)");
    expect(screen.getByText("The provider rejected this key. Sign in again.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Update key" })).toBeNull();
    await user.click(screen.getByRole("tab", { name: "API keys" }));
    expect(await screen.findByText("Free, may train on your data")).toBeInTheDocument();
  });

  it("connects an account with a key sent as a secret", async () => {
    const fake = signedIn().route("GET /api/v1/llm/providers", [OPENAI]).route("POST /api/v1/llm/accounts", ACCOUNT);
    renderApp(fake);
    await go("Providers");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("tab", { name: "API keys" }));
    await user.click(await screen.findByRole("button", { name: "Connect" }));
    const dialog = screen.getByRole("dialog", { name: "Connect OpenAI" });
    await user.click(within(dialog).getByRole("button", { name: "Connect" }));
    expect(within(dialog).getByText("OpenAI needs an API key.")).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("API key"), "sk-test");
    await user.click(within(dialog).getByRole("button", { name: "Connect" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/llm/accounts")).toHaveLength(1));
    const call = fake.apiCall("POST", "/api/v1/llm/accounts")[0]!;
    expect(call.secret).toBe(true);
    expect(call.body).toEqual({ provider: "openai", label: "Personal", scope: "personal", api_key: "sk-test" });
  });

  it("connects a ChatGPT plan through Sign in with ChatGPT, never an API key", async () => {
    const CHATGPT = { id: "chatgpt", display_name: "ChatGPT plan (Sign in with ChatGPT)", kind: "cloud", auth_methods: ["oauth_subscription"], credential_required: true, base_url_mode: "fixed", default_base_url: "https://api.openai.com/v1", capabilities: { streaming: true }, docs_url: "", notes: ["Uses your own ChatGPT Plus or Pro plan"] };
    const authorize = "https://auth.openai.com/api/accounts/authorize?client_id=dynamic_agent_client";
    const fake = signedIn()
      .route("GET /api/v1/llm/providers", [CHATGPT])
      .route("POST /api/v1/llm/oauth/chatgpt/start", { authorization_url: authorize, flow: "sealed-flow", expires_in: 600 })
      .route("POST /api/v1/llm/oauth/chatgpt/complete", { ...ACCOUNT, id: "g1", provider: "chatgpt" })
      .route("POST /api/v1/llm/accounts/:id/test", { status: "ready", api_access: "available", models_available: 4 })
      .on("oauth_loopback_start", { id: "L1", callbackUrl: "http://127.0.0.1:1455/auth/callback" })
      .on("open_sign_in_page", true)
      .on("oauth_loopback_wait", { code: "the-code", state: "the-state", clientId: "oaiapp_1" });
    renderApp(fake);
    await go("Providers");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Connect" }));
    const dialog = await screen.findByRole("dialog", { name: "Connect ChatGPT plan (Sign in with ChatGPT)" });
    expect(within(dialog).queryByLabelText("API key")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Continue with ChatGPT" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/llm/oauth/chatgpt/complete")).toHaveLength(1));
    expect(fake.called("oauth_loopback_start")[0]!.args).toEqual({ path: "/auth/callback" });
    expect(fake.apiCall("POST", "/api/v1/llm/oauth/chatgpt/start")[0]!.body).toEqual({ callback_url: "http://127.0.0.1:1455/auth/callback" });
    expect(fake.called("open_sign_in_page")[0]!.args).toEqual({ url: authorize });
    const complete = fake.apiCall("POST", "/api/v1/llm/oauth/chatgpt/complete")[0]!;
    expect(complete.secret).toBe(true);
    expect(complete.body).toEqual({ flow: "sealed-flow", code: "the-code", state: "the-state", client_id: "oaiapp_1", label: "ChatGPT plan" });
    // the plan is asked for its models before the window says it is connected
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(fake.apiCall("POST", "/api/v1/llm/accounts/g1/test")).toHaveLength(1);
  });

  const CHATGPT_PLAN = { id: "chatgpt", display_name: "ChatGPT plan", kind: "cloud", auth_methods: ["oauth_subscription"], credential_required: true, base_url_mode: "fixed", default_base_url: "https://api.openai.com/v1", capabilities: {}, docs_url: "" };
  const chatGptSignIn = () =>
    signedIn()
      .route("GET /api/v1/llm/providers", [CHATGPT_PLAN])
      .route("POST /api/v1/llm/oauth/chatgpt/start", { authorization_url: "https://auth.openai.com/api/accounts/authorize", flow: "f", expires_in: 600 })
      .route("POST /api/v1/llm/oauth/chatgpt/complete", { ...ACCOUNT, id: "g1", provider: "chatgpt" })
      .on("oauth_loopback_start", { id: "L1", callbackUrl: "http://127.0.0.1:1455/auth/callback" })
      .on("open_sign_in_page", true)
      .on("oauth_loopback_wait", { code: "c", state: "s", clientId: "oaiapp_1" });

  it("doesn't call a ChatGPT sign-in connected when the plan can't be used", async () => {
    const detail = "OpenAI doesn't let this ChatGPT account use its plan in other apps.";
    const fake = chatGptSignIn().route("POST /api/v1/llm/accounts/:id/test", { status: "unauthorized", api_access: "unavailable", credential_rejected: false, detail });
    renderApp(fake);
    await go("Providers");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Connect" }));
    const dialog = await screen.findByRole("dialog", { name: "Connect ChatGPT plan" });
    await user.click(within(dialog).getByRole("button", { name: "Continue with ChatGPT" }));
    expect(await within(dialog).findByText(`You are signed in, but Lycosa can't use the plan yet. ${detail}`)).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Continue with ChatGPT" })).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("can cancel while it waits for the browser", async () => {
    const fake = chatGptSignIn().on("oauth_loopback_wait", () => new Promise(() => {}));
    renderApp(fake);
    await go("Providers");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Connect" }));
    const dialog = await screen.findByRole("dialog", { name: "Connect ChatGPT plan" });
    await user.click(within(dialog).getByRole("button", { name: "Continue with ChatGPT" }));
    expect(await within(dialog).findByText(/If the page shows an error, press Cancel/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(fake.called("oauth_loopback_cancel")[0]!.args).toEqual({ id: "L1" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(fake.apiCall("POST", "/api/v1/llm/oauth/chatgpt/complete")).toHaveLength(0);
  });

  it("says so and closes the port when the controller can't be reached", async () => {
    const fake = chatGptSignIn().route("POST /api/v1/llm/oauth/chatgpt/start", () => {
      throw { kind: "unreachable", base_url: "http://127.0.0.1:8000", message: "refused" };
    });
    renderApp(fake);
    await go("Providers");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Connect" }));
    const dialog = await screen.findByRole("dialog", { name: "Connect ChatGPT plan" });
    await user.click(within(dialog).getByRole("button", { name: "Continue with ChatGPT" }));
    expect(await within(dialog).findByText("Could not reach controller at http://127.0.0.1:8000")).toBeInTheDocument();
    expect(fake.called("open_sign_in_page")).toHaveLength(0);
    await waitFor(() => expect(fake.called("oauth_loopback_cancel")[0]!.args).toEqual({ id: "L1" }));
    expect(within(dialog).getByRole("button", { name: "Continue with ChatGPT" })).toBeEnabled();
  });

  it("tells a plan that may not be used from a refused sign-in", async () => {
    const PLAN = { ...ACCOUNT, id: "c1", provider: "chatgpt", provider_name: "ChatGPT plan", label: "Plus", auth_method: "oauth_subscription", credential_fix: "sign_in_again" };
    const fake = signedIn()
      .route("GET /api/v1/llm/providers", [CHATGPT_PLAN])
      .route("GET /api/v1/llm/accounts", [PLAN])
      .route("POST /api/v1/llm/accounts/:id/test", { status: "unauthorized", api_access: "unavailable", credential_rejected: false, detail: "The ChatGPT plan's usage limit is reached" });
    renderApp(fake);
    await openProvider(null, "ChatGPT plan");
    expect(await screen.findByText(/Plan: not tested yet/)).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Test" }));
    const dialog = await screen.findByRole("dialog", { name: "Test · Plus" });
    expect(dialog).toHaveTextContent("The ChatGPT plan's usage limit is reached");
    expect(dialog).not.toHaveTextContent(/no longer accepts/);
  });

  it("reports a cancelled ChatGPT sign-in without completing it", async () => {
    const CHATGPT = { id: "chatgpt", display_name: "ChatGPT plan", kind: "cloud", auth_methods: ["oauth_subscription"], credential_required: true, base_url_mode: "fixed", default_base_url: "https://api.openai.com/v1", capabilities: {}, docs_url: "" };
    const fake = signedIn()
      .route("GET /api/v1/llm/providers", [CHATGPT])
      .route("POST /api/v1/llm/oauth/chatgpt/start", { authorization_url: "https://auth.openai.com/api/accounts/authorize", flow: "f", expires_in: 600 })
      .on("oauth_loopback_start", { id: "L1", callbackUrl: "http://127.0.0.1:1455/auth/callback" })
      .on("open_sign_in_page", true)
      .on("oauth_loopback_wait", { error: "access_denied", state: "s" });
    renderApp(fake);
    await go("Providers");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Connect" }));
    const dialog = await screen.findByRole("dialog", { name: "Connect ChatGPT plan" });
    await user.click(within(dialog).getByRole("button", { name: "Continue with ChatGPT" }));
    expect(await within(dialog).findByText("Sign-in was cancelled.")).toBeInTheDocument();
    expect(fake.apiCall("POST", "/api/v1/llm/oauth/chatgpt/complete")).toHaveLength(0);
  });

  it("groups providers, searches them and opens only their own pages", async () => {
    const GROQ = { ...OPENAI, id: "groq", display_name: "Groq", group: "cloud", default_base_url: "https://api.groq.com/openai/v1", capabilities: { chat: true }, docs_url: "https://console.groq.com/docs/openai", key_url: "https://console.groq.com/keys", verified_date: "2026-12-20" };
    const SGLANG = { ...OPENAI, id: "sglang", display_name: "SGLang", kind: "local", group: "network", auth_methods: ["none", "api_key"], credential_required: false, base_url_mode: "user", default_base_url: "http://localhost:30000/v1", capabilities: { chat: true }, docs_url: "https://docs.sglang.ai/basic_usage/openai_api_completions.html" };
    const GEMINI = { ...OPENAI, id: "gemini", display_name: "Google Gemini", group: "cloud", docs_url: "https://ai.google.dev/api/generate-content", data_notice: "On the free (unpaid) quota, Google uses your prompts to improve its products.", data_source: "https://ai.google.dev/gemini-api/terms" };
    const PLAN = { ...OPENAI, id: "alibaba_coding_plan", display_name: "Alibaba Cloud Coding Plan", group: "plans", personal_only: true, base_url_mode: "official_choice", official_base_urls: ["https://coding-intl.dashscope.aliyuncs.com/v1", "https://coding.dashscope.aliyuncs.com/v1"], default_base_url: "https://coding-intl.dashscope.aliyuncs.com/v1", docs_url: "" };
    const fake = signedIn()
      .route("GET /api/v1/llm/providers", [GROQ, SGLANG, GEMINI, PLAN])
      .route("GET /api/v1/llm/accounts", [])
      .on("open_provider_page", true);
    renderApp(fake);
    await go("Providers");
    const user = userEvent.setup();
    // nothing is connected: the plans stand there, the others behind their tabs
    expect(await screen.findByRole("region", { name: "Alibaba Cloud Coding Plan" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Groq" })).toBeNull();
    await user.click(screen.getByRole("tab", { name: "API keys" }));
    const groq = await screen.findByRole("region", { name: "Groq" });
    await user.click(within(groq).getByRole("button", { name: "About Groq" }));
    expect(within(groq).getByText(/checked against the provider's docs on 2026-12-20/)).toBeInTheDocument();
    await user.click(within(groq).getByRole("button", { name: "Get a key" }));
    const gemini = screen.getByRole("region", { name: "Google Gemini" });
    await user.click(within(gemini).getByRole("button", { name: "About Google Gemini" }));
    expect(within(gemini).getByText(/Google uses your prompts/)).toBeInTheDocument();
    await user.click(within(gemini).getByRole("button", { name: "Provider's terms" }));
    await waitFor(() => expect(fake.called("open_provider_page").map((c) => c.args["url"])).toEqual(["https://console.groq.com/keys", "https://ai.google.dev/gemini-api/terms"]));
    // the search finds them in every tab
    const search = screen.getByLabelText("Search all 4 providers");
    await user.type(search, "sgl");
    expect(screen.queryByRole("region", { name: "Groq" })).toBeNull();
    expect(screen.getByRole("region", { name: "SGLang" })).toBeInTheDocument();
    await user.clear(search);
    await user.type(search, "nothing-like-this");
    expect(screen.getByText(/No provider matches “nothing-like-this”/)).toBeInTheDocument();
  });

  it("puts his plans and what is connected first, and the others behind one button", async () => {
    const plan = (id: string, name: string) => ({ ...OPENAI, id, display_name: name, group: "plans" });
    const fake = signedIn().route("GET /api/v1/llm/providers", [plan("opencode_go", "OpenCode Go"), plan("zai_coding", "GLM plan"), plan("other", "Another plan"), plan("chatgpt", "ChatGPT plan"), plan("claude_subscription", "Claude plan")])
      .route("GET /api/v1/llm/accounts", [{ ...ACCOUNT, provider: "other", label: "Mine" }]);
    renderApp(fake);
    await go("Providers");
    const names = (at: HTMLElement) => within(at).getAllByRole("heading", { level: 3 }).map((h) => h.textContent);
    const first = (await screen.findByRole("heading", { name: "Your subscriptions" })).parentElement!;
    expect(names(first)).toEqual(["Claude plan", "ChatGPT plan", "GLM plan", "Another plan"]);
    await userEvent.setup().click(screen.getByRole("button", { name: /^Show more providers.*1 more/ }));
    expect(names((await screen.findByRole("heading", { name: "More providers" })).parentElement!)).toEqual(["OpenCode Go"]);
  });

  describe("the GLM plan, which has a key and no sign-in", () => {
    const GLM = { ...OPENAI, id: "zai_coding", display_name: "GLM plan", group: "plans", subscription_note: "Z.ai may refuse it here.", key_url: "https://z.ai/manage-apikey/apikey-list", docs_url: "https://docs.z.ai/devpack/faq" };
    const start = async (answer: object) => {
      const fake = signedIn().route("GET /api/v1/llm/providers", [GLM]).route("POST /api/v1/llm/accounts", { ...ACCOUNT, id: "z1", provider: "zai_coding", provider_name: "GLM plan", label: "GLM plan" })
        .route("POST /api/v1/llm/accounts/:id/test", answer).route("DELETE /api/v1/llm/accounts/:id", null).on("open_provider_page", true);
      renderApp(fake);
      await go("Providers");
      const line = await screen.findByRole("region", { name: "GLM plan" });
      expect(within(line).getByText(/may refuse it here/)).toBeInTheDocument(); // before anything is sent
      const user = userEvent.setup();
      expect(within(line).getByRole("button", { name: "Connect" })).toBeDisabled();
      await user.type(within(line).getByLabelText("Key of the GLM plan"), "  key-from-z-ai ");
      await user.click(within(line).getByRole("button", { name: "Connect" }));
      await waitFor(() => expect(fake.apiCall("POST", "/api/v1/llm/accounts/z1/test")).toHaveLength(1));
      return { fake, line, user };
    };

    it("is connected and tried in its line, with the way to the key", async () => {
      const { fake, line, user } = await start({ status: "ready", api_access: "available", models_available: 3 });
      const sent = fake.apiCall("POST", "/api/v1/llm/accounts")[0]!;
      expect(sent.body).toEqual({ provider: "zai_coding", label: "GLM plan", scope: "personal", api_key: "key-from-z-ai" });
      expect(sent.secret).toBe(true);
      await waitFor(() => expect(within(line).getByLabelText("Key of the GLM plan")).toHaveValue(""));
      await user.click(within(line).getByRole("button", { name: "Get the key" }));
      expect(fake.called("open_provider_page")[0]!.args["url"]).toBe("https://z.ai/manage-apikey/apikey-list");
    });

    it("doesn't keep a wrong key, and says that it is one", async () => {
      const { fake, line } = await start({ status: "unauthorized", api_access: "unavailable", credential_rejected: true, detail: "refused" });
      expect(await within(line).findByRole("alert")).toHaveTextContent("doesn't take this key");
      expect(fake.apiCall("DELETE", "/api/v1/llm/accounts/z1")).toHaveLength(1);
    });

    it("keeps a right key of a plan that can't be used, and says why", async () => {
      const { fake, line } = await start({ status: "unauthorized", api_access: "unavailable", credential_rejected: false, detail: "The plan isn't active." });
      expect(await within(line).findByRole("alert")).toHaveTextContent("The plan isn't active.");
      expect(fake.apiCall("DELETE", "/api/v1/llm/accounts/z1")).toHaveLength(0);
    });
  });

  it("connects a personal plan at its regional endpoint without offering to share it", async () => {
    const PLAN = { ...OPENAI, id: "alibaba_coding_plan", display_name: "Alibaba Cloud Coding Plan", group: "plans", personal_only: true, base_url_mode: "official_choice", official_base_urls: ["https://coding-intl.dashscope.aliyuncs.com/v1", "https://coding.dashscope.aliyuncs.com/v1"], default_base_url: "https://coding-intl.dashscope.aliyuncs.com/v1", docs_url: "" };
    const fake = signedIn().route("GET /api/v1/llm/providers", [PLAN]).route("POST /api/v1/llm/accounts", { ...ACCOUNT, provider: "alibaba_coding_plan" });
    renderApp(fake);
    await go("Providers");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Connect" }));
    const dialog = screen.getByRole("dialog", { name: "Connect Alibaba Cloud Coding Plan" });
    expect(within(dialog).queryByText("Who can use it")).toBeNull();
    await user.selectOptions(within(dialog).getByRole("combobox"), "https://coding.dashscope.aliyuncs.com/v1");
    await user.type(within(dialog).getByLabelText("API key"), "sk-sp-test");
    await user.click(within(dialog).getByRole("button", { name: "Connect" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/llm/accounts")).toHaveLength(1));
    expect(fake.apiCall("POST", "/api/v1/llm/accounts")[0]!.body).toEqual({ provider: "alibaba_coding_plan", label: "Personal", scope: "personal", base_url: "https://coding.dashscope.aliyuncs.com/v1", api_key: "sk-sp-test" });
  });

  const LOCAL = session({ principal: OPERATOR, profiles: [{ id: "p0", name: "This computer", baseUrl: "http://127.0.0.1:8000", kind: "local", signedIn: true }] });
  const onThisComputer = (status: object) =>
    signedIn(OPERATOR)
      .on("session_restore", LOCAL)
      .on("session_state", LOCAL.session)
      .on("standalone_status", { ...STANDALONE_OFF, phase: "running", enabled: true, localNode: true, claudeOwner: null, ...status })
      .route("GET /api/v1/llm/providers", [CLAUDE])
      .route("GET /api/v1/llm/claude-subscription/nodes", []);

  it("turns the Claude plan on for this computer from the connect window", async () => {
    const fake = onThisComputer({});
    // the local node restarts, so it takes a moment until it offers Claude
    let asked = 0;
    fake.on("standalone_set_claude_owner", () => {
      fake.route("GET /api/v1/llm/claude-subscription/nodes", () =>
        ++asked < 2 ? [] : [{ node_id: "n1", node_name: "desk", reachable: true, installed: true, signed_in: true, owner_matches: true, plan: "pro", version: "2.1.358" }],
      );
      fake.emit("lycosa://standalone", { ...STANDALONE_OFF, phase: "running", enabled: true, localNode: true, claudeOwner: "op@lycosa.local" });
      return STANDALONE_OFF;
    });
    renderApp(fake);
    await go("Providers");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Connect" }));
    const dialog = await screen.findByRole("dialog", { name: "Connect your Claude plan" });
    await user.click(await within(dialog).findByRole("button", { name: "Use this computer" }));
    expect(fake.called("standalone_set_claude_owner")[0]!.args).toEqual({ owner: "op@lycosa.local" });
    expect(await within(dialog).findByText(/Signed in · Pro plan/, {}, { timeout: 8000 })).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Use this computer" })).toBeNull();
    expect(within(dialog).getByRole("button", { name: "Connect" })).toBeEnabled();
  }, 15_000);

  it("shows Anthropic's own page when Claude Code isn't installed on the computer", async () => {
    const fake = onThisComputer({ claudeOwner: "op@lycosa.local" })
      .route("GET /api/v1/llm/claude-subscription/nodes", [{ node_id: "n1", node_name: "desk", reachable: true, installed: false, signed_in: false, owner_matches: true }])
      .on("open_provider_page", true);
    renderApp(fake);
    await go("Providers");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Connect" }));
    const dialog = await screen.findByRole("dialog", { name: "Connect your Claude plan" });
    await user.click(await within(dialog).findByRole("button", { name: "Open the install page" }));
    expect(fake.called("open_provider_page")[0]!.args).toEqual({ url: "https://code.claude.com/docs/en/setup" });
    expect(within(dialog).getByRole("button", { name: "Connect" })).toBeDisabled();
  });

  it("offers this computer only when its own controller is the connected one", async () => {
    const fake = signedIn()
      .on("standalone_status", { ...STANDALONE_OFF, phase: "running", localNode: true, claudeOwner: null })
      .route("GET /api/v1/llm/providers", [CLAUDE])
      .route("GET /api/v1/llm/claude-subscription/nodes", []);
    renderApp(fake);
    await go("Providers");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Connect" }));
    const dialog = await screen.findByRole("dialog", { name: "Connect your Claude plan" });
    expect(await within(dialog).findByText(/LYCOSA_CLAUDE_SUBSCRIPTION=true/)).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: "Use this computer" })).toBeNull();
  });

  it("turns the Claude plan off again on This computer", async () => {
    const fake = onThisComputer({ claudeOwner: "op@lycosa.local" }).on("standalone_set_claude_owner", STANDALONE_OFF);
    renderApp(fake);
    await go("This computer");
    const toggle = await screen.findByRole("switch", { name: /Use the Claude plan of this computer/ });
    expect(toggle).toBeChecked();
    await userEvent.setup().click(toggle);
    await waitFor(() => expect(fake.called("standalone_set_claude_owner")[0]!.args).toEqual({ owner: null }));
  });

  it("connects a Claude plan only through a ready node", async () => {
    const fake = signedIn()
      .route("GET /api/v1/llm/providers", [CLAUDE])
      .route("GET /api/v1/llm/claude-subscription/nodes", [
        { node_id: "n1", node_name: "desk", reachable: true, installed: true, signed_in: false, owner_matches: true, detail: "" },
      ])
      .route("POST /api/v1/llm/accounts", { ...ACCOUNT, id: "c1" });
    renderApp(fake);
    await go("Providers");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Connect" }));
    const dialog = await screen.findByRole("dialog", { name: "Connect your Claude plan" });
    expect(await within(dialog).findByText("Sign in on desk")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Connect" })).toBeDisabled();
    fake.route("GET /api/v1/llm/claude-subscription/nodes", [
      { node_id: "n1", node_name: "desk", reachable: true, installed: true, signed_in: true, owner_matches: true, plan: "pro", plan_usage: { five_hour: { utilization: 0.25 } }, version: "2.1.300" },
    ]);
    await user.click(within(dialog).getByRole("button", { name: "Re-check" }));
    expect(await within(dialog).findByText(/Signed in · Pro plan/)).toBeInTheDocument();
    expect(within(dialog).getByText(/5-hour: 25% used/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Connect" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/llm/accounts")[0]!.body).toEqual({ provider: "claude_subscription", label: "My Claude", scope: "personal", node_id: "n1" }));
  });
});

describe("admin", () => {
  it("requires the admin role", async () => {
    renderApp(signedIn(OPERATOR));
    await go("Admin");
    expect(await screen.findByText("This section requires the admin role.")).toBeInTheDocument();
  });

  it("lists keys and audit entries, and revokes a key", async () => {
    const fake = signedIn()
      .route("GET /api/v1/admin/api-keys", [{ id: "k1", name: "ci", key_prefix: "ab12cd34", node_id: null, last_used_at: null, revoked_at: null }])
      .route("GET /api/v1/admin/audit-logs", [{ created_at: "2026-10-20T10:00:00Z", action: "auth.login", actor_email: "admin@lycosa.local", ip_address: "127.0.0.1" }])
      .route("DELETE /api/v1/admin/api-keys/:id", null);
    renderApp(fake);
    await go("Admin");
    const user = userEvent.setup();
    expect(await screen.findByText("ab12cd34… · never used")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "Audit log" }));
    expect(await screen.findByText("auth.login")).toBeInTheDocument();
    expect(screen.getAllByText("admin@lycosa.local").length).toBeGreaterThan(0);
    await user.click(screen.getByRole("tab", { name: "API keys" }));
    await user.click(screen.getByRole("button", { name: "Revoke" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Revoke" }));
    expect(await screen.findByText("Revoked ci")).toBeInTheDocument();
  });

  it("never renders a credential call's error", async () => {
    const fake = signedIn().route("PUT /api/v1/admin/providers/:p/credential", () => {
      throw apiError(500, "sk-leaked-in-error");
    });
    renderApp(fake);
    await go("Admin");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Legacy provider keys" }));
    await user.type(screen.getByLabelText("API key"), "sk-1");
    await user.click(screen.getByRole("button", { name: "Save key" }));
    expect(await screen.findByText(/Operation failed\./)).toBeInTheDocument();
    expect(screen.queryByText(/sk-leaked/)).not.toBeInTheDocument();
  });
});

describe("this computer", () => {
  it("shows services, starts the controller and reads logs", async () => {
    const fake = signedIn()
      .on("standalone_enable", { ...STANDALONE_OFF, phase: "starting" })
      .on("standalone_logs", [{ ts: "2026-10-20 14:00:00", line: "Starting PostgreSQL" }]);
    renderApp(fake);
    await go("This computer");
    await userEvent.setup().click(await screen.findByRole("tab", { name: "Services" }));
    expect(await screen.findByText("PostgreSQL", { selector: ".set-name" })).toBeInTheDocument();
    expect(await screen.findByText("2026-10-20 14:00:00 Starting PostgreSQL")).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Start" }));
    expect(fake.called("standalone_enable")).toHaveLength(1);
    act(() =>
      fake.emit("lycosa://standalone", {
        ...STANDALONE_OFF,
        phase: "error",
        message: "port 8000 is already in use on this computer",
      }),
    );
    expect(await screen.findByText("port 8000 is already in use on this computer")).toBeInTheDocument();
  });

  it("applies network-controller mode with a valid port", async () => {
    const fake = signedIn().on("standalone_set_network", { ...STANDALONE_OFF, exposeOnLan: true, lanPort: 8100 });
    renderApp(fake);
    await go("This computer");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("tab", { name: "Network" }));
    await user.click(await screen.findByLabelText(/Let other devices on my network connect/));
    const port = screen.getByLabelText("Port");
    await user.clear(port);
    await user.type(port, "80");
    await user.click(screen.getByRole("button", { name: /Apply/ }));
    expect(await screen.findByText("Choose a port from 1024 to 65535")).toBeInTheDocument();
    await user.clear(port);
    await user.type(port, "8100");
    await user.click(screen.getByRole("button", { name: /Apply/ }));
    await waitFor(() => expect(fake.called("standalone_set_network")[0]!.args).toEqual({ exposeOnLan: true, lanPort: 8100 }));
  });

  it("lets the owner switch terminal commands on, with the warning, only once a folder is allowed", async () => {
    const fake = signedIn()
      .on("standalone_status", { ...STANDALONE_OFF, localNode: true, workspaceFolders: ["/home/me/lab"], agentCommands: false })
      .on("standalone_set_agent_commands", STANDALONE_OFF);
    renderApp(fake);
    await go("This computer");
    const user = userEvent.setup();
    const toggle = await screen.findByRole("switch", { name: /Let agents run terminal commands/ });
    expect(toggle).not.toBeChecked();
    expect(screen.getByText(/not a sandbox/)).toBeInTheDocument();
    await user.click(toggle);
    await waitFor(() => expect(fake.called("standalone_set_agent_commands")[0]!.args).toEqual({ enabled: true }));
  });

  it("keeps the terminal switch disabled without a workspace folder", async () => {
    renderApp(signedIn().on("standalone_status", { ...STANDALONE_OFF, localNode: true, workspaceFolders: [], agentCommands: false }));
    await go("This computer");
    expect(await screen.findByRole("switch", { name: /Let agents run terminal commands/ })).toBeDisabled();
  });

  it("says why the local node switched itself off, next to its switch", async () => {
    const reason = "This computer was removed from Lycosa, so its node stopped. Turn the local node on again to add it back.";
    const services = [{ name: "agent", label: "Local node", state: "stopped", pid: null, port: null, restarts: 0, detail: reason }];
    renderApp(signedIn().on("standalone_status", { ...STANDALONE_OFF, phase: "running", localNode: false, services }));
    await go("This computer");
    const toggle = await screen.findByRole("switch", { name: /Run a Lycosa node/ });
    expect(toggle).not.toBeChecked();
    expect(screen.getByText(reason)).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("tab", { name: "Services" })); // and where its state is
    expect(screen.getByText(reason)).toBeInTheDocument();
  });

  it("adds and removes agent workspace folders through the OS picker", async () => {
    const fake = signedIn()
      .on("standalone_status", { ...STANDALONE_OFF, localNode: true, workspaceFolders: ["/home/me/old"] })
      .on("pick_folder", "/home/me/lab")
      .on("standalone_set_workspace_folders", STANDALONE_OFF);
    renderApp(fake);
    await go("This computer");
    const user = userEvent.setup();
    expect(await screen.findByText("/home/me/old")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add folder" }));
    await waitFor(() =>
      expect(fake.called("standalone_set_workspace_folders")[0]!.args).toEqual({ folders: ["/home/me/old", "/home/me/lab"] }),
    );
    await user.click(screen.getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(fake.called("standalone_set_workspace_folders")[1]!.args).toEqual({ folders: [] }));
  });
});
