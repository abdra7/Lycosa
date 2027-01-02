// Controller API shapes, exactly as the JSON arrives (snake_case), plus the
// derived helpers the screens share.

export interface Principal {
  type: "user" | "api_key";
  id: string;
  role: string;
  email?: string | null;
  name?: string | null;
}

export const principalName = (p: Principal) => p.email ?? p.name ?? p.id;

export interface NodeInfo {
  id: string;
  name: string;
  status: string; // registered | online | offline
  role?: string | null;
  recommended_role?: string | null;
  recommendation_confidence?: number | null;
  recommendation_rationale?: string[] | null;
  cpu_cores?: number | null;
  ram_gb?: number | null;
  gpu_count?: number | null;
  gpu_vram_gb?: number | null;
  storage_gb?: number | null;
  os_name?: string | null;
  hardware_profile?: Record<string, unknown> | null;
  last_heartbeat_at?: string | null;
  metrics?: Record<string, unknown> | null;
  agent_url?: string | null;
  /** Why this online computer can't receive tasks; null or missing: it can, or
   * it isn't known. */
  unreachable?: string | null;
  /** Why agents can't use files and commands there; its models they can. */
  tools_refused?: string | null;
  agent_version?: string | null;
  /** The controller is newer than the lycosa-agent there. */
  agent_outdated?: boolean;
  /** Whether a local model can answer there now; null or missing: not known. */
  has_model?: boolean | null;
}

/** Two programs can hold a model of the same name, so both identify it. */
export interface ModelChoice {
  runtime: string;
  name: string;
}

/** An installed model, as the program that runs it describes it; null = unknown. */
export interface NodeModel {
  name: string;
  can_chat: boolean | null;
  tools: boolean | null;
  vision: boolean | null;
  thinking: boolean | null;
  /** Answers on its maker's servers, not on this computer. */
  remote: boolean;
  size_gb: number | null;
  context_length: number | null;
  parameters: string | null;
  quantization: string | null;
  /** Its program doesn't say what it can do; the user did. */
  set_by_you?: boolean;
  /** Whether it fits that computer's memory; null or missing: not known. */
  fit?: FitVerdict | null;
}

export type ModelAbility = "completion" | "tools" | "vision" | "thinking";

export interface NodeModels {
  default_model: ModelChoice | null;
  default_installed: boolean;
  /** What runs when a task names no model. */
  used_when_blank: ModelChoice | null;
  runtimes: NodeProgram[];
  /** Its owner lets Lycosa use only some of its models. */
  limited?: boolean;
}

/** A program that runs models on a computer: Ollama, LM Studio, llama.cpp, …
 * An older controller sends only its name, version and models. */
export interface NodeProgram {
  name: string;
  version: string | null;
  models: NodeModel[];
  /** Its name for people; `name` tells two of a kind apart. */
  label?: string;
  answering?: boolean | null;
  /** Why its models can't be used now, and what to do. */
  message?: string | null;
}

export const NODE_ROLES = ["ai_compute", "hybrid", "knowledge", "tool", "vision", "storage"] as const;

function runtimes(node: NodeInfo): Record<string, unknown>[] {
  const list = node.hardware_profile?.["runtimes"];
  return Array.isArray(list) ? list.filter((r): r is Record<string, unknown> => !!r && typeof r === "object") : [];
}

/** The names alone, as every agent reports them. */
export const nodeModelNames = (node: NodeInfo): string[] =>
  runtimes(node).flatMap((r) => (Array.isArray(r["models"]) ? r["models"].filter((m): m is string => typeof m === "string") : []));

/** A local model runtime (Ollama) answered when the agent registered. */
export const nodeHasOllama = (node: NodeInfo) => runtimes(node).some((r) => r["name"] === "ollama");

/** The agent runs its owner's Claude Code (ADR-032). */
export function nodeOffersClaude(node: NodeInfo): boolean {
  const extra = node.hardware_profile?.["extra"];
  const caps = extra && typeof extra === "object" ? (extra as Record<string, unknown>)["agent_capabilities"] : undefined;
  return !!caps && typeof caps === "object" && (caps as Record<string, unknown>)["claude_subscription"] === true;
}

export function nodeRuntimesLabel(node: NodeInfo): string {
  const parts = runtimes(node).map((r) => {
    const models = Array.isArray(r["models"]) ? (r["models"] as unknown[]).length : 0;
    return `${String(r["label"] ?? r["name"])}${models > 0 ? ` (${models} models)` : ""}`;
  });
  if (nodeOffersClaude(node)) parts.push("Claude Code (owner's plan)");
  return parts.length ? parts.join(", ") : "none detected";
}

export interface LlmRecommendation {
  model: string;
  params_b: number;
  use_case: string;
  runnable: boolean;
  runs_on?: string | null;
  recommended: boolean;
  installed: boolean;
  reason: string;
  /** The model's official download page; Lycosa opens it, never installs. */
  download_url?: string | null;
}

export interface MintedApiKey {
  id: string;
  name: string;
  api_key: string;
}

export interface TaskExecution {
  node_id: string;
  attempt: number;
  status: string;
  output?: string | null;
  error?: string | null;
}

export interface TaskInfo {
  id: string;
  type: string;
  status: string;
  payload?: Record<string, unknown> | null;
  result?: Record<string, unknown> | null;
  error?: string | null;
  node_id?: string | null;
  queued_at: string;
  finished_at?: string | null;
  executions?: TaskExecution[] | null;
}

export const taskPrompt = (t: TaskInfo) => (typeof t.payload?.["prompt"] === "string" ? (t.payload["prompt"] as string) : "");
export const taskOutput = (t: TaskInfo) =>
  typeof t.result?.["output"] === "string" ? (t.result["output"] as string) : null;
/** Its user stopped it before the answer was there: no failure, though it is saved as one. */
export const taskStopped = (t: TaskInfo) => t.result?.["stopped"] === true;

export interface WorkflowInfo {
  id: string;
  name: string;
  description?: string | null;
  definition: Record<string, unknown>;
}

export function workflowSteps(w: WorkflowInfo): Record<string, unknown>[] {
  const steps = w.definition?.["steps"];
  return Array.isArray(steps) ? steps.filter((s): s is Record<string, unknown> => !!s && typeof s === "object") : [];
}

export interface StepRun {
  step_id: string;
  kind: string;
  status: string;
  attempt: number;
  output?: string | null;
  error?: string | null;
}

export interface WorkflowRun {
  id: string;
  workflow_id: string;
  status: string; // running | paused | succeeded | failed
  input: string;
  current_step?: string | null;
  error?: string | null;
  step_runs?: StepRun[] | null;
}

export const runFinished = (r: WorkflowRun) => r.status === "succeeded" || r.status === "failed";

export interface CollectionInfo {
  id: string;
  name: string;
  description?: string | null;
  embedding_backend: string;
  /** an older controller doesn't count them */
  document_count?: number;
}

/** One picked file's upload: the stored document, or why it failed. */
export interface UploadOutcome {
  filename: string;
  document?: DocumentInfo;
  error?: string;
}

export interface DocumentInfo {
  id: string;
  filename: string;
  status: string; // uploaded | embedded | failed
  chunk_count: number;
  size_bytes: number;
  error?: string | null;
}

export interface RetrievedChunk {
  text: string;
  source: string;
  collection: string;
  score: number;
}

export interface AuditLogEntry {
  created_at: string;
  action: string;
  resource_type?: string | null;
  resource_id?: string | null;
  actor_user_id?: string | null;
  actor_api_key_id?: string | null;
  actor_email?: string | null;
  actor_api_key_name?: string | null;
  ip_address?: string | null;
}

/** ADR-033; older controllers send ids only. */
export function auditActor(e: AuditLogEntry): string {
  if (e.actor_email) return e.actor_email;
  if (e.actor_api_key_name) return `${e.actor_api_key_name} (API key)`;
  if (e.actor_user_id) return "user";
  if (e.actor_api_key_id) return "api key";
  return "—";
}

export interface ApiKeyInfo {
  id: string;
  name: string;
  key_prefix: string;
  node_id?: string | null;
  last_used_at?: string | null;
  revoked_at?: string | null;
}

// ---- Universal LLM layer (ADR-031) -----------------------------------------

export type Capabilities = Record<string, boolean | null>;

export const CAPABILITY_LABELS: Record<string, string> = {
  streaming: "Streaming",
  tool_calling: "Tools",
  parallel_tools: "Parallel tools",
  structured_output: "JSON schema",
  json_mode: "JSON mode",
  vision: "Vision",
  reasoning: "Reasoning",
};

export interface LlmProvider {
  id: string;
  display_name: string;
  kind: string; // cloud | aggregator | local | compatible | node
  auth_methods: string[];
  credential_required: boolean;
  base_url_mode: string; // fixed | official_choice | user
  default_base_url: string;
  official_base_urls?: string[] | null;
  capabilities?: Capabilities | null;
  docs_url: string;
  subscription_note?: string | null;
  notes?: string[] | null;
  // catalog metadata (Sprint 17 Phase D); absent from older controllers
  group?: string | null; // cloud | network | plans
  key_url?: string | null;
  data_notice?: string | null;
  data_source?: string | null;
  personal_only?: boolean | null;
  verified_sources?: string[] | null;
  verified_date?: string | null;
  // billing and sign-in label (Sprint 17 Phase E)
  billing?: string | null; // api_key | plan_key | plan_sign_in | local | own_endpoint
  billing_label?: string | null;
  free_may_train?: boolean | null;
  free_may_train_label?: string | null;
}

export type ProviderGroup = "cloud" | "network" | "plans";
/** Where the Providers screen lists a provider (older controllers send no
 * group: local runtimes go under "network", node-run plans under "plans"). */
export const providerGroup = (p: LlmProvider): ProviderGroup =>
  p.group === "network" || p.group === "plans" || p.group === "cloud"
    ? p.group
    : p.kind === "local" || p.kind === "compatible"
      ? "network"
      : p.kind === "node" || providerUsesSubscriptionSignIn(p)
        ? "plans"
        : "cloud";

export const providerIsNodeRun = (p: LlmProvider) => p.kind === "node";
export const providerIsLocal = (p: LlmProvider) => p.kind === "local";
export const providerSupportsOAuth = (p: LlmProvider) => p.auth_methods.includes("oauth_pkce");
/** A plan connected only through the provider's official sign-in (e.g. Sign
 * in with ChatGPT, ADR-045): no API key, personal, tokens stay on the controller. */
export const providerUsesSubscriptionSignIn = (p: LlmProvider) => p.auth_methods.includes("oauth_subscription");

/** Query parameters the Rust loopback listener received from the provider. */
export interface SignInCallback {
  code?: string | null;
  state?: string | null;
  clientId?: string | null;
  error?: string | null;
}
export const providerTakesBaseUrl = (p: LlmProvider) => p.base_url_mode !== "fixed" && !providerIsNodeRun(p);

export interface LlmAccount {
  id: string;
  provider: string;
  provider_name: string;
  label: string;
  scope: string; // personal | deployment
  mine: boolean;
  usable: boolean;
  manageable: boolean;
  auth_method: string;
  base_url: string;
  is_local: boolean;
  status: string; // active | disabled
  api_access: string; // available | unavailable | unknown
  credential_configured: boolean;
  last_test_status?: string | null;
  last_test_detail?: string | null;
  last_tested_at?: string | null;
  node_id?: string | null;
  node_name?: string | null;
  // Sprint 17 Phase E; absent from older controllers
  billing?: string | null;
  billing_label?: string | null;
  credential_status?: CredentialStatus | null;
  credential_fix?: CredentialFix | null;
}

/** Something that waits for the user's yes or answer, wherever it works (ADR-093). */
export interface Ask {
  /** Of the agent, for the answer. */
  session_id: string;
  kind: "session" | "bot" | "agent" | "group" | "voice";
  place_id: string;
  chat_id: string | null;
  who: string;
  /** Its workflow, group or workspace; empty for a bot's own chat. */
  place: string;
  folder: string;
  computer: string | null;
  event: AgentEvent;
  /** After it a yes counts as no. A question has no end. */
  expires_at: string | null;
}

export type CredentialStatus = "ok" | "invalid" | "missing" | "untested" | "not_needed";
export type CredentialFix = "update_key" | "sign_in_again";

export const accountIsNodeRun = (a: LlmAccount) => a.auth_method === "node_sign_in";
export const accountIsActive = (a: LlmAccount) => a.status === "active";
export const accountIsShared = (a: LlmAccount) => a.scope === "deployment";

export interface ClaudeNode {
  node_id: string;
  node_name: string;
  node_status?: string;
  reachable?: boolean;
  installed?: boolean;
  signed_in?: boolean;
  auth_method?: string;
  owner_matches?: boolean;
  detail?: string;
  version?: string | null;
  plan?: string | null;
  plan_usage?: Record<string, { utilization?: number | null; resets_at?: number | null }> | null;
}

export const claudeNodeReady = (n: ClaudeNode) => !!(n.reachable && n.installed && n.signed_in && n.owner_matches);

export function planWindowLabel(name: string): string {
  if (name === "five_hour") return "5-hour";
  if (name === "seven_day") return "7-day";
  return name.replaceAll("_", " ");
}

export interface LlmProbeResult {
  status: string; // ready | offline | unauthorized | error | unknown
  /** False: "unauthorized" is about the plan, the balance or a permission,
   * not the key or sign-in itself. Missing from an older controller. */
  credential_rejected?: boolean;
  detail?: string;
  api_access: string;
  latency_ms?: number | null;
  models_available?: number | null;
  subscription_note?: string | null;
}

export interface LlmModel {
  ref: string;
  id: string;
  provider: string;
  account_id: string;
  account_label: string;
  capabilities?: Capabilities | null;
  display_name?: string | null;
  context_window?: number | null;
  max_output_tokens?: number | null;
  /** How much it can be told to think; empty when the provider doesn't say. */
  effort_levels?: Effort[];
}

/** Those that can answer in a chat (F-66): an account lists the ones that only hear, speak or
 * measure texts too. One whose provider doesn't say stays. */
export const chatModels = (models: readonly LlmModel[]) => models.filter((m) => m.capabilities?.["chat"] !== false);

/** The model that is used when nobody chose one. An account's first model can be
 * a paid one, so a free one comes first: a message must not cost money by
 * accident. */
export const startModel = (models: LlmModel[]) =>
  (models.find((m) => m.id === "openrouter/free") ?? models.find((m) => m.id.endsWith(":free")) ?? models[0])!.id;

export type Effort = "low" | "medium" | "high" | "xhigh" | "max";

export interface RouteEntry {
  account_id: string;
  model: string;
}

export interface LlmRoute {
  purpose: string;
  scope: string;
  chain: RouteEntry[];
}

export interface LlmRouting {
  purposes: string[];
  personal: LlmRoute[];
  deployment: LlmRoute[];
}

export function routeFor(routing: LlmRouting | null | undefined, purpose: string, scope: string): LlmRoute | undefined {
  if (!routing) return undefined;
  return (scope === "deployment" ? routing.deployment : routing.personal).find((r) => r.purpose === purpose);
}

export interface LlmAnswer {
  content: string;
  provider: string;
  model: string;
  finish_reason: string;
  latency_ms: number;
  fallback_index: number;
  usage?: { total_tokens?: number | null; estimated?: boolean } | null;
  estimated_cost?: number | null;
}

export interface OpenRouterSignIn {
  authorization_url: string;
  flow: string;
}

export interface LycosaEvent {
  type: string;
  ts: string;
  data: Record<string, unknown>;
}

export function eventSummary(e: LycosaEvent): string {
  const d = e.data ?? {};
  const s = (k: string) => String(d[k] ?? "");
  switch (e.type) {
    case "node.connected":
      return `Node ${s("name")} connected`;
    case "node.registered":
      return `Node ${s("name")} sent its hardware and models`;
    case "node.disconnected":
      return `Node ${s("name")} disconnected`;
    case "node.metrics.updated":
      return `Metrics from ${s("name")}`;
    case "task.started":
      return `Task started (${s("type")})`;
    case "task.finished":
      return `Task ${s("status")}`;
    case "workflow.started":
      return `Workflow ${s("name")} started`;
    case "workflow.step.completed":
      return `Step ${s("step")} completed`;
    case "workflow.paused":
      return `Workflow paused at ${s("step")}`;
    case "workflow.finished":
      return `Workflow ${s("status")}`;
    case "alert.created":
      return typeof d["message"] === "string" ? (d["message"] as string) : "Alert";
    default:
      return e.type;
  }
}

/** Agent sessions (ADR-047): a model that works in an allowed workspace folder
 * on one node, with approvals for changes. */
export type AgentMode = "chat" | "plan" | "agent" | "autonomous";

/** A command the agent started with run_in_background (ADR-049). */
export interface AgentBackgroundCommand {
  task_id: string;
  command: string;
  status: "running" | "exited" | "killed" | "timed_out" | "gone";
  exit_code?: number | null;
}

export interface AgentRule { id: string; kind: "allow" | "deny"; pattern: string; created_at: string }

export interface AgentSession {
  id: string;
  cli_session_id: string | null;
  title: string;
  mode: AgentMode;
  account_id: string | null;
  model: string;
  node_id: string | null;
  workspace: string;
  status: "idle" | "running" | "awaiting_approval" | "stopped" | "failed";
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface AgentEvent {
  seq: number;
  kind: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface AgentNodeWorkspaces {
  workspaces: string[];
  tools: { id: string; risk: string }[];
  commands: { available?: boolean; reason?: string; shell?: string };
  /** Null or missing: an agent from before the browser (ADR-075). */
  browser?: { available: boolean; reason?: string; browser?: string; browsers?: { id: string; name: string }[]; visible?: boolean; sites?: string[] } | null;
}

// --- Smart hardware detection and best-fit models (Sprint 17 Phases B + C) ---

/** How sure Lycosa is about a value: the desktop shows it next to the value. */
export type ValueState = "detected" | "estimated" | "unknown" | "set_by_you";

export interface HardwareDevice {
  key: string;
  vendor: string;
  name: string;
  backend: "cuda" | "rocm" | "metal" | "vulkan" | "none";
  memory_gb: number | null;
  memory_state: ValueState;
  detected_memory_gb: number | null;
  memory_kind: "dedicated" | "unified" | "shared";
  unified: boolean;
  integrated: boolean;
  virtual: boolean;
  usable_by_ollama: boolean | null;
  reason: string | null;
  compute: string | null;
  confidence: "high" | "medium" | "low";
  source: string;
  added_by_you: boolean;
  note: string | null;
}

export interface HardwareOverride {
  device_key: string;
  memory_gb?: number | null;
  added?: boolean;
  name?: string | null;
  vendor?: string | null;
  backend?: HardwareDevice["backend"] | null;
  memory_kind?: HardwareDevice["memory_kind"] | null;
  note?: string | null;
}

export interface NodeHardware {
  node_id: string;
  schema_version: "v1" | "v2";
  collected_at: string | null;
  host: { os: string | null; os_version: string | null; arch: string | null; virtualization: string };
  cpu: {
    model: string | null;
    arch: string | null;
    logical_cores: number | null;
    physical_cores: number | null;
    sockets: number;
    numa_nodes: number;
    flags: string[];
    simd: string;
  };
  ram_gb: number | null;
  ram_state: ValueState;
  detected_ram_gb: number | null;
  available_ram_gb: number | null;
  memory: { swap_gb: number; pressure: boolean; limit_gb: number | null; zram: boolean };
  devices: HardwareDevice[];
  npus: { key: string; vendor: string; name: string; used_by_runtimes: boolean; note: string | null }[];
  disk: { path: string | null; free_gb: number | null; total_gb: number | null; exists: boolean };
  runtime: { ollama: { installed: boolean; running: boolean; version: string | null; models: string[] } };
  probes: Record<string, { confidence: string; source: string; error: string | null }>;
  notes: string[];
  overrides: HardwareOverride[];
}

export type FitVerdict = "gpu" | "partial" | "cpu" | "no";
export type UseCase = "chat" | "coding" | "vision" | "reasoning";

export interface ModelRecommendationV2 {
  id: string;
  name: string;
  family: string;
  params_b: number;
  active_params_b: number | null;
  use_cases: UseCase[];
  tools: boolean;
  vision: boolean;
  thinking: boolean;
  license: string;
  quality: number;
  note: string;
  quant: string;
  tag: string;
  size_gb: number;
  verdict: FitVerdict;
  speed: "fast" | "usable" | "slow" | null;
  memory_low_gb: number;
  memory_high_gb: number;
  weights_gb: number;
  kv_cache_gb: number;
  context: number;
  gpu_layers: number;
  total_layers: number;
  disk_ok: boolean | null;
  why: string;
  warnings: string[];
  links: { ollama: string; huggingface: string | null; huggingface_download: string | null };
  installed: boolean;
  top_pick_for: UseCase[];
  alternatives: { quant: string; tag: string; size_gb: number; verdict: FitVerdict; memory_high_gb: number }[];
  confidence: string;
  uses_your_settings: boolean;
  checked: string;
}

/** A program a computer has, and where its models come from: Ollama's
 * library, a GGUF file, or nothing in Lycosa's list. */
export interface ProgramAdvice {
  id: string;
  label: string;
  takes: "ollama" | "gguf" | "none";
}

export interface RecommendationsV2 {
  node_id: string;
  context: number;
  use_case: UseCase | null;
  machine: {
    gpu_backend: string | null;
    gpu_devices: string[];
    gpu_usable_gb: number | null;
    gpu_unified: boolean;
    ram_gb: number;
    ram_usable_gb: number;
    available_ram_gb: number | null;
    disk_free_gb: number | null;
    confidence: string;
    uses_your_settings: boolean;
  };
  top_picks: Partial<Record<UseCase, string>>;
  models: ModelRecommendationV2[];
  ollama_installed: boolean;
  /** Missing with an older controller. */
  programs?: ProgramAdvice[];
  runtime_downloads: Record<string, string>;
  notes: string[];
  catalog_checked: string;
}

// --- the Usage page (ADR-079) ---

export type UsageDays = 7 | 30 | 90;

/** Where a cost comes from: the provider's bill, the user's own price, the public
 * price (also inside a plan), the user's own computer, or nowhere. */
export type CostKind = "reported" | "own" | "list" | "plan" | "local" | "unknown";

export interface UsageSums {
  requests: number;
  tokens: number;
  /** Of them, counted by Lycosa from the text (ADR-066). */
  estimated_tokens: number;
  /** Of them, the ones that `cost` is for. */
  priced_tokens: number;
  /** US dollars; null is unknown, never nothing. */
  cost: number | null;
  /** Where most of its cost comes from. */
  kind: CostKind;
}

export interface UsageDay extends UsageSums {
  day: string;
  providers: { provider: string; tokens: number; cost: number | null }[];
}

export interface UsageSummary {
  days: number;
  /** "UTC" when the controller doesn't know the user's time zone. */
  time_zone: string;
  first_day: string;
  last_day: string;
  totals: UsageSums & {
    failed: number;
    stopped: number;
    uncounted: number;
    input: number;
    output: number;
    /** The input since `details_since`; `cached` is a part of it. */
    input_since: number;
    cached: number;
    reasoning: number;
    /** What the providers themselves reported. */
    billed: number | null;
    billed_by: string[];
  };
  providers: (UsageSums & { provider: string; name: string })[];
  models: (UsageSums & { provider: string; name: string; model: string })[];
  by_day: UsageDay[];
  /** Tokens. */
  sources: Partial<Record<CostKind, number>>;
  other_currencies: Record<string, number>;
  details_since: string | null;
  prices_checked: string | null;
}
