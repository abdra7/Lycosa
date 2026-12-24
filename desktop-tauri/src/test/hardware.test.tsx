// Hardware card and "Best models for this computer" (Sprint 17 Phases B + C).

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { signedIn } from "./fakeTransport";
import { HARDWARE, recommendations } from "./hwFixtures";
import { renderApp } from "./render";

const NODE = {
  id: "n1",
  name: "gpu-box",
  status: "online",
  role: null,
  recommended_role: "ai_compute",
  recommendation_confidence: 0.8,
  recommendation_rationale: [],
  cpu_cores: 32,
  ram_gb: 64,
  storage_gb: 1000,
  os_name: "Windows",
  hardware_profile: {},
  last_heartbeat_at: new Date().toISOString(),
  metrics: { cpu_percent: 5, ram_percent: 30, disk_percent: 50, running_tasks: 0, gpus: [] },
  agent_url: "http://10.0.0.7:8010",
};

function machine(extra: (f: ReturnType<typeof signedIn>) => void = () => {}) {
  const fake = signedIn()
    .route("GET /api/v1/nodes", [NODE])
    .route("GET /api/v1/nodes/:id", NODE)
    .route("GET /api/v1/nodes/:id/hardware", HARDWARE)
    .route("GET /api/v1/nodes/:id/recommendations", recommendations())
    .on("open_official_link", true);
  extra(fake);
  renderApp(fake);
  return fake;
}

const openNode = async () => {
  await userEvent.setup().click(await screen.findByText("gpu-box"));
};

describe("hardware card", () => {
  it("lists every device with memory, backend and confidence", async () => {
    machine();
    await openNode();
    const nvidia = await screen.findByTestId("device-win:10de:2684:0001");
    expect(within(nvidia).getByText(/24 GB dedicated · CUDA · 8.9/)).toBeInTheDocument();
    expect(within(nvidia).getByText("Detected")).toBeInTheDocument();
    const intel = screen.getByTestId("device-win:8086:a780:0000");
    expect(within(intel).getByText("Estimated")).toBeInTheDocument();
    expect(within(intel).getByText(/shared with system RAM · Vulkan/)).toBeInTheDocument();
    // virtual adapters are hidden; NPUs are listed as not used
    expect(screen.queryByText("Microsoft Basic Display Adapter")).toBeNull();
    expect(screen.getByText("Intel(R) AI Boost")).toBeInTheDocument();
    expect(screen.getByText(/NPU · not used by current runtimes/)).toBeInTheDocument();
    expect(screen.getByText(/300 GB free/)).toBeInTheDocument();
    expect(screen.getByText(/running · 0.13.0 · 1 model/)).toBeInTheDocument();
  });

  it("refreshes through the agent", async () => {
    const fake = machine((f) =>
      f.route("POST /api/v1/nodes/:id/hardware/refresh", { ...HARDWARE, ram_gb: 128, detected_ram_gb: 128 }),
    );
    await openNode();
    await userEvent.setup().click(await screen.findByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("Hardware refreshed")).toBeInTheDocument();
    expect(fake.apiCall("POST", "/api/v1/nodes/n1/hardware/refresh")).toHaveLength(1);
    expect(await screen.findByText("128 GB")).toBeInTheDocument();
  });

  it("edits a device's memory, adds a missed GPU and corrects RAM", async () => {
    const saved = {
      ...HARDWARE,
      ram_gb: 96,
      ram_state: "set_by_you",
      devices: [
        { ...HARDWARE.devices[0]!, memory_gb: 20, memory_state: "set_by_you" },
        HARDWARE.devices[1]!,
        {
          ...HARDWARE.devices[0]!,
          key: "user:gpu1",
          name: "RTX 3090 eGPU",
          memory_gb: 24,
          memory_state: "set_by_you",
          added_by_you: true,
        },
      ],
    };
    const fake = machine((f) => f.route("PUT /api/v1/nodes/:id/hardware/overrides", saved));
    await openNode();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    const dialog = screen.getByRole("dialog", { name: "Edit hardware" });
    await user.type(within(dialog).getByLabelText(/System RAM/), "96");
    await user.type(within(dialog).getByLabelText(/NVIDIA GeForce RTX 4090 memory/), "20");
    await user.click(within(dialog).getByRole("button", { name: "Add a GPU Lycosa missed" }));
    await user.type(within(dialog).getByLabelText("Added GPU 1 name"), "RTX 3090 eGPU");
    await user.type(within(dialog).getByLabelText("Memory (GB)"), "24");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(fake.apiCall("PUT", "/api/v1/nodes/n1/hardware/overrides")).toHaveLength(1));
    expect(fake.apiCall("PUT", "/api/v1/nodes/n1/hardware/overrides")[0]!.body).toEqual({
      overrides: [
        { device_key: "win:10de:2684:0001", memory_gb: 20 },
        { device_key: "user:gpu1", added: true, memory_gb: 24, name: "RTX 3090 eGPU", backend: "cuda", vendor: "nvidia" },
      ],
      ram_gb: 96,
    });
    expect(await screen.findByText("Hardware updated")).toBeInTheDocument();
    expect(await screen.findByText("RTX 3090 eGPU (added by you)")).toBeInTheDocument();
    expect(screen.getAllByText("Set by you").length).toBeGreaterThanOrEqual(3);
  });

  it("refuses a bad memory value without calling the controller", async () => {
    const fake = machine();
    await openNode();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit" }));
    const dialog = screen.getByRole("dialog", { name: "Edit hardware" });
    await user.type(within(dialog).getByLabelText(/System RAM/), "lots");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findByText("RAM: enter a size in GB")).toBeInTheDocument();
    expect(fake.apiCall("PUT", "/api/v1/nodes/n1/hardware/overrides")).toHaveLength(0);
  });
});

describe("best models for this computer", () => {
  it("shows the top picks with fit, speed and memory, and hides the rest until Show all", async () => {
    machine();
    await openNode();
    const pick = await screen.findByTestId("model-qwen3.6-27b");
    expect(within(pick).getByText(/best for chat, coding/)).toBeInTheDocument();
    expect(within(pick).getByText("Fits on the GPU")).toBeInTheDocument();
    expect(within(pick).getByText("fast")).toBeInTheDocument();
    expect(within(pick).getByText("5.1–6.2 GB")).toBeInTheDocument();
    expect(screen.getByText(/Estimating for NVIDIA GeForce RTX 4090 \(22.5 GB usable\)/)).toBeInTheDocument();
    expect(screen.queryByTestId("model-llama3.3-70b")).toBeNull();
    await userEvent.setup().click(screen.getByRole("button", { name: "Show all (3 more)" }));
    const big = await screen.findByTestId("model-llama3.3-70b");
    expect(within(big).getByText("Doesn't fit")).toBeInTheDocument();
    expect(within(big).queryByRole("button", { name: /Get/ })).toBeNull();
    expect(within(big).getByText(/close other apps first/)).toBeInTheDocument();
    expect(within(screen.getByTestId("model-llama3.2-1b")).getByText("Installed")).toBeInTheDocument();
  });

  it("Get it and Hugging Face open only the official pages", async () => {
    const fake = machine();
    await openNode();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Get Qwen3.6 27B" }));
    await user.click(screen.getByRole("button", { name: /Show all/ }));
    await user.click(await screen.findByRole("button", { name: "Gemma 4 12B on Hugging Face" }));
    await waitFor(() => expect(fake.called("open_official_link")).toHaveLength(2));
    expect(fake.called("open_official_link").map((c) => c.args["url"])).toEqual([
      "https://ollama.com/library/qwen3.6:27b-q4_K_M",
      "https://huggingface.co/google/gemma-4-12B-it-qat-q4_0-gguf/blob/29d097773436b69ff9feafd636ab4cf873786537/gemma-4-12b-it-qat-q4_0.gguf",
    ]);
  });

  it("filters by use case and context through query parameters", async () => {
    const fake = machine();
    await openNode();
    const user = userEvent.setup();
    await screen.findByTestId("model-qwen3.6-27b");
    await user.click(screen.getByRole("button", { name: "Reasoning" }));
    await user.selectOptions(screen.getByLabelText("Context"), "32768");
    await waitFor(() => {
      const calls = fake.apiCalls.filter((c) => c.path === "/api/v1/nodes/n1/recommendations");
      expect(calls.at(-1)!.query).toEqual([
        ["use_case", "reasoning"],
        ["context", "32768"],
      ]);
    });
  });

  it("offers the official programs when the computer has none", async () => {
    const fake = machine((f) =>
      f.route(
        "GET /api/v1/nodes/:id/recommendations",
        recommendations({ ollama_installed: false, runtime_downloads: { ollama: "https://ollama.com/download", lmstudio: "https://lmstudio.ai/download" } }),
      ),
    );
    await openNode();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Get Ollama" }));
    await waitFor(() => expect(fake.called("open_official_link")[0]!.args).toEqual({ url: "https://ollama.com/download" }));
    expect(screen.getByText(/This computer has no program that runs models/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Get llama.cpp" }));
    await waitFor(() => expect(fake.called("open_official_link")[1]!.args).toEqual({ url: "https://github.com/ggml-org/llama.cpp/releases" }));
  });
});
