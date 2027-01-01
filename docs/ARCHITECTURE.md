# Lycosa architecture

A short map of the moving parts. The decision log (ADRs) lives in the project
vault; ADR numbers are given where a decision is worth reading in full.

## Components

```mermaid
flowchart LR
    subgraph desktop["Desktop app (Tauri 2: React + Rust)"]
        UI["Screens: Chat, CLI sessions,\nProviders, Nodes, Knowledge, Workflows"]
        SUP["Supervisor of the built-in controller\n(PostgreSQL, Qdrant, API, local node)"]
        LINKS["Allowlisted link opener\nofficial downloads, provider pages, sign-in"]
    end

    subgraph controller["FastAPI controller (backend/)"]
        API["REST + WebSocket API"]
        ORCH["Task orchestrator, scheduler,\nworkflows, RAG"]
        RUNTIME["Agent runtime\n(app/agent_runtime)"]
        GW["LLM gateway\n(app/llm)"]
        CAT[("Provider catalog\nconfig/llm_providers.yml")]
        VAULT[("Credential vault\nkeychain or AES-GCM")]
        FIT["Hardware view + model fit\n(services/hardware, model_fit)"]
        LEASE["Lease tick + leader reaper"]
    end

    subgraph node["Each node: Local Agent (agent/)"]
        EXEC["Exec API (token auth)"]
        PROBES["Hardware probes"]
        WS["Workspace tools + confined shell"]
        OLLAMA["Ollama / local runtime"]
    end

    CLOUD["Model providers\n(cloud, plans, gateways)"]

    UI -- HTTPS/WS --> API
    SUP --> API
    API --> ORCH
    API --> RUNTIME
    ORCH --> GW
    RUNTIME --> GW
    GW --> CAT
    GW --> VAULT
    GW --> CLOUD
    GW --> OLLAMA
    RUNTIME -- "tool calls (signed when destructive)" --> EXEC
    EXEC --> WS
    EXEC --> PROBES
    PROBES -- "hardware_profile.v2" --> FIT
    LEASE -. "renew / reap" .-> ORCH
    LEASE -. "renew / reap" .-> RUNTIME
```

| Part | Where | What it does |
|---|---|---|
| Desktop app | `desktop-tauri/` | All screens; runs the controller and a local node on this computer when asked; opens external pages only through Rust allowlists (`src-tauri/src/links.rs`, `oauth.rs`) |
| Controller | `backend/app/` | Auth, tasks, workflows, RAG, the LLM layer and the agent runtime |
| LLM layer | `backend/app/llm/` | Provider catalog, adapters per wire format, gateway (routing, fallback, retries, streaming, usage), credential vault, SSRF guard |
| Agent runtime | `backend/app/agent_runtime/` | The agent loop inside CLI sessions |
| Local Agent | `agent/lycosa_agent/` | Runs on each node: exec API, hardware probes, workspace tools and shell, Ollama |

## The LLM layer

- **Usage** (ADR-079). One row in `llm_usage` for each request that reached a provider, also
  for one that failed or was stopped. `app/llm/usage_summary.py` adds them up for
  `GET /api/v1/llm/usage/summary`, in the user's time zone. A cost the provider reported, one
  at your own price and one at a public price (`config/llm_prices.yml`) stay apart.
- **Catalog as data** (ADR-051). `backend/config/llm_providers.yml` lists 48
  providers. `app/llm/provider_catalog.py` validates it when the controller
  starts; any bad entry stops startup. Each entry names one of the
  implemented adapters (`openai_compat`, `anthropic`, `gemini`, `ollama`,
  `responses`, `claude_subscription`), its endpoint rule, auth methods,
  documented capabilities, docs/key pages and where and when its endpoint
  was checked.
- **Endpoints.** Hosted providers use a fixed official URL or one of the
  regional URLs they document; only local runtimes take a user URL, and
  those must resolve to networks the administrator allowed. Every socket is
  re-checked at connect time against the account's address policy (DNS
  rebinding and cloud metadata addresses are refused). Redirects are never
  followed, and a key is only ever sent to its own provider's host.
- **Capabilities** are tri-state: `true` (documented), `false` (documented
  absence), unknown. Per-model discovery can add detail; unknown is never
  shown as supported.
- **Accounts.** Personal or shared (deployment); plans a provider limits to
  one person are personal only. Keys live in the vault (OS keychain, or
  AES-256-GCM with the key kept apart) and are never returned or logged.
- **Credential lifecycle** (ADR-053). Every provider and account says who
  bills it and how it signs in. Replacing a key rewrites it in place;
  deleting an account removes its keychain entry or stops if the keychain
  refuses; an unavailable keychain is an error, never a plaintext fallback.
  When a real call finds a key rejected, the error carries the account and
  its fix (`update_key` or `sign_in_again`), the account is marked, and the
  desktop offers **Update key** where the call failed. Canary tests check
  that a stored key appears in no response, log, audit row, usage row,
  agent event, prompt, tool call or task, and only in its own provider's
  `Authorization` header.
- **Routing.** Per-purpose chains (`default`, `coding`, `reasoning`, `vision`,
  `cheap`, `private`, `offline`) with fallbacks; `private` and `offline`
  resolve to local runtimes only.
- **Effort** (ADR-069). A model says in `effort_levels` how much it can be told
  to think; a level it lacks is refused before the call. A call with `high` or
  more has `LLM_THINKING_TIMEOUT_SECONDS` (600) instead of
  `LLM_REQUEST_TIMEOUT_SECONDS` (120), and isn't started again when it is up.

## The agent loop

```mermaid
sequenceDiagram
    participant U as User (CLI session)
    participant R as Agent runtime
    participant G as LLM gateway
    participant N as Local Agent (node)
    U->>R: prompt (mode: plan / agent / autonomous)
    R->>G: messages + permitted tools
    G-->>R: text and/or tool calls
    alt call needs approval
        R-->>U: approval card (exact arguments, cwd)
        U->>R: yes / yes and don't ask again / no + note
    end
    R->>N: run tool (HMAC-signed if destructive)
    N-->>R: bounded result + checkpoint
    R->>G: result back to the model
    G-->>R: final answer
    R-->>U: timeline events
```

- **Two explicit targets** per session (ADR-047): the inference target
  (account + model) and the execution target (node + allowed folder). A cloud
  model's host never executes anything.
- **Modes** decide which tool risks are exposed and which need approval.
  Terminal commands follow Claude Code's model (ADR-049): a read-only set runs
  without asking, compound commands are split on shell operators, saved allow
  and deny rules apply per folder.
- **Native tool calls** where the provider supports them; a strict
  **prompt-JSON** protocol otherwise (ADR-048), with the same policy. Where the
  provider can bind answers to a JSON schema, the protocol uses it.
- **MCP servers** (ADR-059). The owner of a computer lists them in a file on it; the
  Local Agent is the client. Their tools join the same list as `mcp__server__tool`
  with the risk `external`: they ask in Agent and Autonomous mode and don't exist in
  Plan mode, whatever a server says about them.
- **Budgets and Stop** (ADR-060). 24 steps per prompt (12 on the Claude plan) and
  1,000,000 reported tokens; a cost limit can be added. Calls that only read run side
  by side, up to 4. Stop cancels the model call and any command or MCP call that is
  running on the node.
- **Nothing is locked while an agent waits** (ADR-072). A turn saves before it asks its
  model or runs a tool. An approval, a Stop and each action lock the session's row for a
  moment and look at it again, so one approval is one action and nothing starts after a
  Stop. A plain answer (a task) can be stopped too.
- **Leases** (ADR-052). A turn runs as a background task in one controller
  worker. That worker renews `agent_sessions.heartbeat_at` every 15 s; the
  leader fails `running` sessions whose lease lapsed (default 120 s), the
  same lease tasks (ADR-035) and workflow runs (ADR-034) use. Waiting for an
  approval holds no lease; approving resumes the turn on any worker.

## The voice assistant

- **The line is in the desktop app's Rust side** (ADR-095, `desktop-tauri/src-tauri/src/voice/`):
  microphone, loudspeaker and the connection to a live model. The page gets no network and no new
  rights. The account's key stays on the controller, which makes a token for one line.
- **The controller decides and runs** (`app/agent_runtime/voice.py`). Each call of the model goes
  through the same approvals, undo and audit log as an agent's. Whether the user said yes is read
  from the words that were heard after the question (`spoken.py`), never from the model.
- **Without a live model** (ADR-099) the app finds out when the user speaks and asks the controller
  for each part: the words, the answer of any model with tools, the sound (`parts.py`). It gives the
  talk the same messages as a live line, so all that follows is one and the same.
- **This computer** (ADR-096, ADR-098): the Local Agent checks the controller's signature, and
  starts Lycosa's own program with `--pc` for one action in programs, sound or on the screen. A
  click means something that the last picture showed; the controller turns it into a place.
- **"Hey Prince"** (ADR-100) is the speech recognition of Windows with a list of a few words.

## Hardware and models

The Local Agent's probes (`agent/lycosa_agent/probes/`) enumerate devices
vendor-neutrally and report each with a confidence. The controller keeps the
raw `hardware_profile.v2`, applies the owner's overrides, and
`services/model_fit.py` estimates memory per model and quantization from the
catalog (`config/llm_catalog.yml`). Lycosa never downloads models: it links
to the official page and rescans after the user installs (ADR-044, ADR-050).

## Security boundaries

| Boundary | Enforcement |
|---|---|
| Desktop ↔ outside world | External URLs open only through Rust allowlists (official downloads, provider pages, documented sign-in pages) |
| Controller ↔ providers | Fixed or documented endpoints, connect-time address checks, no redirects, keys never logged or returned |
| Controller ↔ node | Agent token; destructive tool calls carry a short-lived HMAC approval bound to the exact call |
| Tools on the node | Allowed folders only, relative paths, no links, atomic writes with checkpoints, git hooks and filters disabled |
| MCP servers | Only the ones the computer's owner lists; no Lycosa keys in their environment; every call signed for exactly that call. **Not a sandbox** |
| Terminal commands | Off by default per computer; working directory confined to the folder; environment without Lycosa secrets; approvals bound to the command text and cwd. **Not a sandbox**: an approved command runs with the user's rights |
| The voice assistant | Its tools for programs, screen, mouse and keyboard exist only for it and only after the computer's owner turns them on; Lycosa's own window and password fields are left out; a yes counts for one call |
| Cloud consent | A session on a cloud model needs the user's explicit yes, checked on every turn |

## Further reading

- [Prince, the voice assistant](VOICE.md)
- [What a Lycosa agent may do](AGENT_PERMISSIONS.md)
- [Which models work with Lycosa](SUPPORTED_MODELS.md)
- [Back up, update, go back](OPERATIONS.md), with the known limits
- [Provider Adapters](PROVIDER_ADAPTERS.md) (the older LiteLLM-based route)
- [Phantom Agents](PHANTOM_AGENTS.md)
- [Agent capabilities and MCP](../agent/CAPABILITIES.md)
- [Security policy](../SECURITY.md)
