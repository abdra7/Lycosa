// Controller responses for the Hardware and Best models cards (Sprint 17 B + C),
// shaped like backend/app/schemas/hardware.py and RecommendationsV2.

export const HARDWARE = {
  node_id: "n1",
  schema_version: "v2",
  collected_at: "2026-12-16T00:00:00+00:00",
  host: { os: "Windows", os_version: "11", arch: "x86_64", virtualization: "none" },
  cpu: { model: "Ryzen 9", arch: "x86_64", logical_cores: 32, physical_cores: 16, sockets: 1, numa_nodes: 1, flags: ["avx2"], simd: "avx512" },
  ram_gb: 64,
  ram_state: "detected",
  detected_ram_gb: 64,
  available_ram_gb: 40,
  memory: { swap_gb: 8, pressure: false, limit_gb: null, zram: false },
  devices: [
    {
      key: "win:10de:2684:0001", vendor: "nvidia", name: "NVIDIA GeForce RTX 4090", backend: "cuda", memory_gb: 24, memory_state: "detected",
      detected_memory_gb: 24, memory_kind: "dedicated", unified: false, integrated: false, virtual: false, usable_by_ollama: true,
      reason: null, compute: "8.9", confidence: "high", source: "registry + nvidia-smi", added_by_you: false, note: null,
    },
    {
      key: "win:8086:a780:0000", vendor: "intel", name: "Intel(R) UHD Graphics 770", backend: "vulkan", memory_gb: 32, memory_state: "estimated",
      detected_memory_gb: 32, memory_kind: "shared", unified: true, integrated: true, virtual: false, usable_by_ollama: true,
      reason: "shared with system RAM (up to half, estimated)", compute: null, confidence: "low", source: "registry", added_by_you: false, note: null,
    },
    {
      key: "win:0000:0000:0002", vendor: "virtual", name: "Microsoft Basic Display Adapter", backend: "none", memory_gb: null, memory_state: "unknown",
      detected_memory_gb: null, memory_kind: "dedicated", unified: false, integrated: false, virtual: true, usable_by_ollama: false,
      reason: "virtual display adapter", compute: null, confidence: "low", source: "registry", added_by_you: false, note: null,
    },
  ],
  npus: [{ key: "winnpu:0000", vendor: "intel", name: "Intel(R) AI Boost", used_by_runtimes: false, note: "not used by current runtimes (Ollama/llama.cpp use the CPU and GPU)" }],
  disk: { path: "C:\\Users\\u\\.ollama\\models", free_gb: 300, total_gb: 1000, exists: true },
  runtime: { ollama: { installed: true, running: true, version: "0.13.0", models: ["llama3.2:1b"] } },
  probes: {},
  notes: [],
  overrides: [],
};

const rec = (over: Record<string, unknown>) => ({
  family: "x", params_b: 8, active_params_b: null, use_cases: ["chat"], tools: true, vision: false, thinking: false, license: "Apache-2.0",
  quality: 5, note: "", quant: "q4_K_M", size_gb: 5, speed: "fast", memory_low_gb: 5.1, memory_high_gb: 6.2, weights_gb: 4.7, kv_cache_gb: 0.5,
  context: 4096, gpu_layers: 32, total_layers: 32, disk_ok: true, why: "Fits in NVIDIA GeForce RTX 4090.", warnings: [],
  links: { ollama: "https://ollama.com/library/x", huggingface: null, huggingface_download: null }, installed: false, top_pick_for: [],
  alternatives: [], confidence: "high", uses_your_settings: false, checked: "2026-12-16", verdict: "gpu",
  ...over,
});

export function recommendations(over: Record<string, unknown> = {}) {
  return {
    node_id: "n1",
    context: 4096,
    use_case: null,
    machine: {
      gpu_backend: "cuda", gpu_devices: ["NVIDIA GeForce RTX 4090"], gpu_usable_gb: 22.5, gpu_unified: false, ram_gb: 64, ram_usable_gb: 54.4,
      available_ram_gb: 40, disk_free_gb: 300, confidence: "high", uses_your_settings: false,
    },
    top_picks: { chat: "qwen3.6-27b", coding: "qwen3.6-27b", reasoning: "qwen3.5-35b" },
    models: [
      rec({
        id: "qwen3.6-27b", name: "Qwen3.6 27B", tag: "qwen3.6:27b-q4_K_M", use_cases: ["coding", "chat", "vision"], top_pick_for: ["chat", "coding"],
        links: { ollama: "https://ollama.com/library/qwen3.6:27b-q4_K_M", huggingface: null, huggingface_download: null }, quality: 9,
      }),
      rec({
        id: "qwen3.5-35b", name: "Qwen3.5 35B A3B (MoE)", tag: "qwen3.5:35b-a3b-q4_K_M", use_cases: ["chat", "reasoning"], top_pick_for: ["reasoning"],
        links: { ollama: "https://ollama.com/library/qwen3.5:35b-a3b-q4_K_M", huggingface: null, huggingface_download: null },
      }),
      rec({
        id: "gemma4-12b", name: "Gemma 4 12B", tag: "gemma4:12b-it-q4_K_M", installed: false, use_cases: ["chat", "vision"],
        links: {
          ollama: "https://ollama.com/library/gemma4:12b-it-q4_K_M",
          huggingface: "https://huggingface.co/google/gemma-4-12B-it-qat-q4_0-gguf/blob/29d097773436b69ff9feafd636ab4cf873786537/gemma-4-12b-it-qat-q4_0.gguf",
          huggingface_download: null,
        },
      }),
      rec({ id: "llama3.2-1b", name: "Llama 3.2 1B", tag: "llama3.2:1b-instruct-q4_K_M", installed: true }),
      rec({
        id: "llama3.3-70b", name: "Llama 3.3 70B", tag: "llama3.3:70b-instruct-q4_K_M", verdict: "no", speed: null,
        why: "Needs about 45.1 GB; this computer has about 54.4 GB to spare.", warnings: ["only 40 GB of RAM is free right now; close other apps first"],
      }),
    ],
    ollama_installed: true,
    runtime_downloads: {},
    notes: [],
    catalog_checked: "2026-12-16",
    ...over,
  };
}
