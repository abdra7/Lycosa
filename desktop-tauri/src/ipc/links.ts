import { transport } from "./transport";

/** Official runtime download pages (mirrors backend RUNTIME_DOWNLOADS). */
export const RUNTIME_DOWNLOADS = {
  ollama: "https://ollama.com/download",
  lmstudio: "https://lmstudio.ai/download",
  llamacpp: "https://github.com/ggml-org/llama.cpp/releases",
} as const;

/** Open an official model/runtime download page in the user's browser. The
 * Rust side refuses anything outside its allowlist of official hosts
 * (ADR-044); Lycosa itself never downloads or installs models. */
export async function openOfficialLink(url: string): Promise<boolean> {
  return transport().invoke<boolean>("open_official_link", { url });
}

/** Open a provider's own docs, "get a key" or data-policy page. The Rust side
 * refuses any host outside its provider-page allowlist (Sprint 17 Phase D). */
export async function openProviderPage(url: string): Promise<boolean> {
  return transport().invoke<boolean>("open_provider_page", { url });
}

/** Lycosa's own pages, for Settings → About. */
export const LYCOSA_PAGES = {
  home: "https://github.com/abdra7/Lycosa/",
  guide: "https://github.com/abdra7/Lycosa/blob/main/docs/GUIDE.md",
  releases: "https://github.com/abdra7/Lycosa/releases/latest",
  changes: "https://github.com/abdra7/Lycosa/blob/main/CHANGELOG.md",
  license: "https://github.com/abdra7/Lycosa/blob/main/LICENSE",
  notices: "https://github.com/abdra7/Lycosa/blob/main/THIRD_PARTY_NOTICES.md",
} as const;

/** Open one of them in the user's browser. The Rust side refuses all others. */
export async function openLycosaPage(url: string): Promise<boolean> {
  return transport().invoke<boolean>("open_lycosa_page", { url });
}
