// The providers' logos. The owner of Lycosa chose the files; the logos belong to
// their companies and only show whose number stands beside them
// (THIRD_PARTY_NOTICES.md). They are only made smaller, never redrawn or recolored.

const LOGOS: Record<string, string> = {
  alibaba_coding_plan: "qwen",
  alibaba_token_plan: "qwen",
  anthropic: "claude",
  arcee: "arcee",
  cerebras: "cerebras",
  chatgpt: "chatgpt",
  claude_subscription: "claude",
  clawrouter: "clawrouter",
  commandcode: "command-code",
  deepinfra: "deepinfra",
  deepseek: "deepseek",
  fireworks: "fireworks",
  gemini: "gemini",
  gmi_cloud: "gmi-cloud",
  groq: "groq",
  huggingface: "huggingface",
  jan: "jan",
  kilo_code: "kilo-code",
  litellm: "litellm",
  llamacpp: "llama-cpp",
  lmstudio: "lm-studio",
  localai: "localai",
  meta: "meta",
  minimax: "minimax",
  minimax_cn: "minimax",
  mistral: "mistral",
  moonshot: "kimi",
  nebius: "nebius",
  novita: "novita",
  nvidia: "nvidia",
  ollama: "ollama",
  ollama_cloud: "ollama",
  openai: "chatgpt",
  opencode_go: "opencode",
  opencode_zen: "opencode",
  openrouter: "openrouter",
  qwen: "qwen",
  sglang: "sglang",
  stepfun: "stepfun",
  tencent_tokenhub: "tencent",
  together: "together",
  vercel_ai_gateway: "vercel",
  vllm: "vllm",
  xai: "xai",
  xiaomi_mimo: "xiaomi-mimo",
  zai: "zai",
  zai_coding: "zai",
};

/** Stands beside the provider's name, so it says nothing by itself. A provider
 * without a logo, such as the user's own address, shows its first letter. */
export function ProviderIcon({ provider, name, size = 20 }: { provider: string; name: string; size?: number }) {
  const logo = Object.hasOwn(LOGOS, provider) ? LOGOS[provider] : undefined;
  return (
    <span className="provider-icon" style={{ width: size, height: size, fontSize: size * 0.6 }} aria-hidden="true">
      {logo ? <img src={`/provider-logos/${logo}.png`} alt="" /> : name.slice(0, 1).toUpperCase()}
    </span>
  );
}
