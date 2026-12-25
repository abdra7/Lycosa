<div align="center">

<img src="docs/assets/lycosa-logo.png" alt="Lycosa spider logo" width="200" height="200" />

# Lycosa — Local, Cloud & Ephemeral AI Orchestration

Created and maintained by [abdra7](https://github.com/abdra7).

**Local Agents · Provider Adapters · Phantom Agents**

Coordinate your own devices, approved cloud models, and isolated local inference
from one desktop app — which can also run the whole controller on your own
computer, no Docker or terminal needed.

[![License: MIT](https://img.shields.io/badge/License-MIT-A8C7FA.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/abdra7/Lycosa?color=A8C7FA)](https://github.com/abdra7/Lycosa/releases/latest)
[![CI](https://github.com/abdra7/Lycosa/actions/workflows/ci.yml/badge.svg)](https://github.com/abdra7/Lycosa/actions/workflows/ci.yml)

<img src="docs/assets/lycosa-tour.gif" width="960" alt="Lycosa in 40 seconds: three computers connect, the app shows which models each one can run, four agents work together on a board, and an agent asks before it writes a file." />

<sub>The real app, with example data.</sub>

</div>

---

**Lycosa** is a LAN-first AI orchestration platform with three execution paths:
**Local Agents** on your devices, **Provider Adapters** for approved cloud models,
and **Phantom Agents** for ephemeral inference in an isolated local container.
A FastAPI controller manages routing, knowledge retrieval (RAG), workflow
approvals and Usage telemetry. The Lycosa desktop app (Tauri) brings those
controls together on Windows, macOS and Linux, and can run the controller itself:
PostgreSQL, Qdrant and the API ship inside it.

Normal tasks retain their results and operational history. Phantom tasks use a
separate API and dialog, return an answer once, and bypass persistent task
history. Both cloud adapters and Phantom execution require explicit setup.

## Features

- **Universal LLM layer** — one provider-independent interface for **48
  providers**: OpenAI, Anthropic (Claude), Google Gemini, DeepSeek, Qwen,
  xAI (Grok), Mistral, OpenRouter, Groq, Cerebras, Together, Fireworks,
  DeepInfra, NVIDIA Build, Hugging Face, Kimi, Z.ai, MiniMax, StepFun and every
  other OpenAI-compatible provider Hermes Agent supports, plus local Ollama,
  LM Studio, vLLM, llama.cpp, SGLang, LocalAI, Jan and LiteLLM. The list is
  data (`backend/config/llm_providers.yml`): every endpoint was checked
  against the provider's own docs. Users connect their own accounts (several
  per provider), keys are encrypted on the controller, models are discovered
  with their documented capabilities, and per-purpose routes give a default
  model with automatic fallback, retries, streaming and usage/cost tracking.
- **An agent inside your CLI sessions** — pick Plan, Agent or Autonomous in a
  session and the model reads, writes and edits files and runs terminal
  commands in a folder you allow, with Claude Code-style permissions,
  approvals, Stop and Undo. Works with any connected account, including your
  ChatGPT or Claude plan.
- **Bots** — assistants you make once, from nothing or from a template, and talk to
  in many chats. Each has its own instructions, model and permissions, and starts
  without any tool. See [Bots](docs/BOTS.md).
- **Web search, off by default** — bots and agents can search the web and read public
  pages, and ask you before each one. No key needed.
- **Best models for this computer** — vendor-neutral hardware detection
  (NVIDIA, AMD, Intel, Apple, APUs, containers/WSL) and a memory-fit estimate
  pick the models that fit each machine, each with its official download
  link. Lycosa never downloads or hosts models itself.
- **Phantom Agents** — opt-in local CPU inference in a fresh, network-disabled
  Docker container for each request. Output is returned after container removal
  is confirmed and cleared from the desktop dialog after 60 seconds.
- **Provider Adapters** — opt-in controller-side text inference through LiteLLM,
  with 21 built-in provider identifiers and administrator-defined aliases.
  Exact model allowlists and explicit credentials control execution; tasks marked
  `requires_privacy` reject external providers.
- **Local Agents** — registered devices provide Ollama inference, model inventory,
  hardware profiles and live Usage telemetry. An optional MCP stdio companion
  exposes bounded capability, model-listing and evidence-answering tools.
- **Device roles, automatically recommended** — every node is profiled at
  registration and recommended one of **AI Compute · Hybrid · Knowledge ·
  Tool · Vision · Storage**, with a human-readable rationale and per-role
  confidence scores. Accept the recommendation or override it.
- **CLI workspaces and sessions** — saved conversations with per-session
  provider, model and node settings. One session fills the workspace;
  additional sessions share it and can run concurrently.
- **Task scheduling** — the scheduler places work by role and
  capacity and retries on the next best candidate when a node drops.
- **Knowledge routing (RAG)** — upload documents into collections (PDF, Word,
  Excel, PowerPoint, OpenDocument, EPUB, HTML, RTF, CSV, JSON, Markdown and
  more), index them locally, search them in any language, and use them in CLI
  sessions and tasks; a built-in playground shows what a question retrieves.
- **Agent workflows on a board** — put agents on the Workflows page, connect
  them, pick a color for each card and run them with one button. Every agent
  gets the answers of the agents before it, and keeps its own chat, model,
  computer and approvals. In a Git project, each one can work in its own copy
  (a worktree), and you merge what you like. Blocks between the agents choose a way
  (If), call a web address, or start the workflow by a schedule or a webhook.
- **Workflows with approval gates** — multi-step runs that pause for a
  human decision before continuing.
- **LAN discovery** — running agents announce themselves over mDNS; the
  dashboard finds every machine running `lycosa-agent` on your network.
- **Live operations view** — REST + WebSocket streaming into a native
  desktop app (macOS / Windows / Linux), with Prometheus and Grafana
  for metrics, including CPU/RAM and GPU/VRAM Usage where available.
- **Standalone desktop controller** — install the app and choose *Run Lycosa
  on this computer*: it starts its bundled PostgreSQL, Qdrant and Lycosa API,
  signs you in, watches and restarts them, and stops them cleanly when it
  closes. Opt into network-controller mode to let other devices join.

### Choose an execution path

| Path | Where inference runs | Task content | Setup |
|---|---|---|---|
| **Universal LLM layer** (`llm_account_id` or `route`) | The controller calls the provider account or local runtime you connected | Normal task history is retained; provider retention also applies to cloud accounts | Connect an account under **Providers** in the desktop app, then pick a default model |
| **Local Agents** (`ollama`) | Registered LAN device | Normal task history is retained | Install an agent and a local model |
| **Provider Adapters** (for example `openai`, `gemini`, `azure`) | Cloud provider, called by the controller | Normal task history is retained; provider retention also applies | Install the optional adapter extra, allowlist models and configure credentials |
| **Native cloud routes** (`anthropic`, `openrouter`) | Trusted HTTPS agent for Anthropic; controller for OpenRouter (any model) | Normal task history is retained | Configure the native route's credentials and policy |
| **Phantom Agents** (`phantom_local`) | Fresh local CPU container | No application task-content persistence; one-time result | Linux host controller, local Docker socket and a preinstalled GGUF model |

### Universal LLM layer

Open **Providers** in the desktop app and connect an account: an API key for a
cloud provider, an official sign-in (OpenRouter, ChatGPT plan), a plan's own
key (OpenCode Go, MiniMax M Plan, Z.ai GLM Coding Plan, Alibaba Cloud Coding
and Token Plans, Command Code), or the address of a local runtime (Ollama,
LM Studio, vLLM, llama.cpp, SGLang, LocalAI, Jan, LiteLLM, ClawRouter; no key
needed). The screen groups providers into **Cloud**, **On your network** and
**Subscription plans**, has a search box, and links each provider's own
**Get a key** and **Docs** pages. Each user can connect
several accounts per provider; administrators can add shared deployment
accounts. **Test** makes a real call and shows whether the account has API
access, **Models** lists what the provider reports, and **Routing & fallback**
sets the default model and the fallbacks used when it fails. Tasks and
workflow steps opt in with `route` (`auto`, `default`, `coding`, `reasoning`,
`vision`, `cheap`, `private`, `offline`) or `llm_account_id` + `model`; the
REST API is under `/api/v1/llm`.

- **Subscriptions: only where the provider officially allows third-party
  apps** (ADR-045). Lycosa never scrapes cookies or reuses another product's
  sign-in.

  | Plan | How it connects |
  |---|---|
  | **ChatGPT Plus/Pro** | **Continue with ChatGPT**: OpenAI's official Sign in with ChatGPT for open-source apps. The controller keeps the tokens, refreshes them, and revokes them when you remove the account. Usage counts against your plan |
  | **Claude Pro/Max** | Through your own Claude Code on a node (see *Claude subscription* below). Anthropic does not allow its subscription sign-in in third-party apps |
  | **OpenCode Go, MiniMax M Plan, Z.ai GLM Coding Plan, Command Code** | With the plan's own key |
  | **Alibaba Cloud Coding Plan, Token Plan** | With the plan's own key. Alibaba allows them only for interactive use in coding tools, so the account is personal |
  | **Google AI Pro/Ultra, GitHub Copilot** | Not supported: their terms do not allow third-party apps to use these sign-ins. Use a Gemini API key instead |

  OpenRouter's PKCE sign-in yields an ordinary, revocable API key.
- **Credentials** are AES-256-GCM encrypted in PostgreSQL with a key held in
  `CREDENTIAL_ENCRYPTION_KEY` or generated once in the controller's data volume
  (back it up with the database), or stored in the OS keyring with
  `LLM_CREDENTIAL_STORE=keyring`. Keys are never returned, logged or shown.
- **Endpoints** of cloud providers are fixed to their official URLs, or one of
  the regional URLs the provider documents (e.g. global or China); a
  look-alike host is refused. Each provider's capabilities stay *unknown*
  until verified, and free tiers that may train on your prompts say so
  (Gemini's free quota, some OpenRouter providers, OpenCode Zen's free
  models). Local and
  custom endpoints must resolve to networks allowed by `LLM_LOCAL_NETWORKS`
  (administrators) or `LLM_USER_ENDPOINT_NETWORKS` (other users, empty by
  default). Every connection is checked again at connect time; cloud metadata
  addresses are always refused.
- **Privacy:** `requires_privacy` and the `private`/`offline` routes only ever
  use local runtimes. Lycosa returns tool calls to the caller and never runs
  tools itself. Cost is shown only when the provider reports it or you add
  prices to `backend/config/llm_pricing.yml`; Lycosa ships no prices.

`python backend/scripts/smoke_llm.py --execute --email <admin>` checks a running
controller's accounts with real calls.

### Agent in CLI sessions

The agent lives in your **CLI** sessions; there is no separate screen.

1. Allow a folder on the computer that runs Lycosa. Agents use files and commands
   only there; on other computers they use the models, until the connection between
   two computers is encrypted (ADR-067):
   - in the desktop app: **This computer → Local node → Agent workspace
     folders → Add folder**, and tick **Let the agent run terminal commands
     in these folders** if you want commands too;
   - for a controller without the desktop app: on an agent of the same computer,
     `lycosa-agent run --workspace /path/to/folder` and, for commands,
     `LYCOSA_AGENT_COMMANDS=true`. A controller in Docker needs one more setting; see
     [What a Lycosa agent may do](docs/AGENT_PERMISSIONS.md).
2. In a CLI session's settings, pick the model (any connected account or a
   route), the computer, the folder and a mode:
   - **Chat:** no tools;
   - **Plan:** read-only (files, search, git status/diff and read-only
     commands);
   - **Agent:** every change and every command that isn't read-only asks you;
   - **Autonomous:** changes run, but deletes, overwrites and commands still
     follow your rules.
3. Type the task. Each tool call, command output and approval request appears
   inline in the session.

**Tools** (Local Agent, ADR-046): read, list, search, create, edit, move,
copy and delete files; git status and diff. They run only on the chosen
computer, only inside the allowed folders; links are never followed, and a
repository's git hooks and filters never run. Every write is checkpointed,
and **Undo** restores it without overwriting later changes.

**Terminal commands work like Claude Code's Bash tool** (ADR-049): a real
shell (Git Bash or PowerShell on Windows, bash elsewhere) with a working
directory that stays inside the folder. Read-only commands run without
asking; others ask **Yes**, **Yes, and don't ask again** (saves a rule for
that folder) or **No** with a note to the model. Commands can run in the
background and be stopped. The environment carries no Lycosa tokens or API
keys. Not a sandbox: an approved command runs with your account's rights.

**Tools of your own MCP servers** (ADR-059): list them in
`~/.lycosa-agent/mcp.json` on the computer where the agent works. Each call asks
first, like a command.

More: [what an agent may do](docs/AGENT_PERMISSIONS.md),
[bots and web search](docs/BOTS.md),
[which models work](docs/SUPPORTED_MODELS.md),
[back up, update, go back](docs/OPERATIONS.md).

**Models without native tool calling** (the Claude plan, some local models)
use a strict prompt-JSON protocol with the same approvals (ADR-048). **Stop**
ends a turn mid-step; a controller restart never leaves a session stuck in
"running": turns hold a lease and an orphaned one is failed within about two
minutes (ADR-052). Cloud models need your explicit consent before workspace
content is sent to the provider.

### Hardware and best models

Each computer's **Hardware** card (in its node page) lists every CPU, GPU and
NPU with its memory, the backend Ollama would use (CUDA, ROCm, Metal or
Vulkan) and how sure Lycosa is (**Detected / Estimated / Unknown / Set by
you**). **Edit** corrects a value Lycosa got wrong. **Best models for this
computer** estimates memory for ~30 current models (weights + KV cache +
overhead, never summed across GPU vendors) and shows whether each fits on the
GPU, partly, on the CPU only, or not at all, with a speed class (no
tokens-per-second promises). **Get it** opens the model's official page
(ollama.com or the publisher's pinned Hugging Face file); after installing,
**Rescan** picks it up (ADR-044, ADR-050).

### Claude subscription

Use your own Claude Pro/Max plan inside Lycosa through a node that runs
Claude Code:

1. On that machine, install Claude Code and sign in with `claude auth login`
   (Anthropic's own sign-in; Lycosa is not involved).
2. In the desktop app, open **Providers → Claude subscription → Connect**.
   On the computer that runs Lycosa, press **Use this computer**. It is off
   until you do, and **This computer → Local node** turns it off again.
   On another computer, start its agent with
   `LYCOSA_CLAUDE_SUBSCRIPTION=true` and
   `LYCOSA_CLAUDE_SUBSCRIPTION_OWNER=<your Lycosa email>` instead.
3. Pick the computer and connect. Then use it from CLI sessions, workflows
   or a personal route.
4. In a session's settings, choose the **Model** and the **Effort**: how much
   it thinks, from *Low* to *Max*. The list is what your own Claude Code
   offers, then the earlier versions. More effort uses more of your plan, and
   a Fable model can need usage credits (ADR-069).

Lycosa never sees your Claude credentials; the node runs the unmodified
Claude Code and serves only the user named on it. The connection is personal
and is never used for shared routes or private/offline work, because the
model runs at Anthropic. Calls count toward your plan's usage limits.
See ADR-032.

### Phantom Agents

Use **CLI → Phantom task (no history)** to run a configured local model through
`POST /api/v1/phantom/tasks`. Each container has no network, read-only model
weights, bounded resources and temporary scratch space. The response is returned
only after Docker confirms removal; it cannot be retrieved from Recent Tasks.
Phantom requests bypass RAG, workflows and task/audit writes.

This reduces retained content at the application level. Container cleanup and
clearing the dialog do not guarantee physical RAM erasure. The controller must
run on a Linux host with access to its local Docker engine; the standard Compose
deployment does not enable this access automatically.
See [Phantom setup and privacy boundaries](docs/PHANTOM_AGENTS.md).

### Provider Adapters

Install `pip install -e ".[providers]"` from `backend/`, define exact model
allowlists in `PROVIDER_PROFILES`, then configure API keys in **Admin → Providers**
or supported Bedrock/Vertex AI workload identity. Docker builds can opt in with
`LYCOSA_EXTRAS=providers`. The authenticated provider catalogue supplies the
desktop's available aliases; a displayed name does not establish live access.

Adapters support non-streaming text requests, including ordinary workflow task
steps. They do not add tool calls, autonomous loops or automatic provider
fallbacks. Native Ollama, trusted-node Anthropic and OpenRouter keep
their existing execution policies. See [provider setup](docs/PROVIDER_ADAPTERS.md)
and the [Agent capability/MCP guide](agent/CAPABILITIES.md).

## Architecture

```mermaid
flowchart LR
    subgraph operator["Operator's machine"]
        DASH["Desktop app\n(Tauri: macOS / Windows / Linux)\noptional built-in controller"]
    end

    subgraph controller["FastAPI controller"]
        API["Authenticated API"]
        TASK["Persistent task orchestrator\nRouting, RAG and workflows"]
        AGENT["Agent runtime\nCLI-session agent loop, modes,\napprovals, leases"]
        GATEWAY["Universal LLM gateway\n48-provider catalog, routing,\nfallback, encrypted keys"]
        FIT["Hardware view + model fit\nBest models, official links"]
        PROVIDERS["Controller cloud routes\nLiteLLM adapters / native OpenRouter"]
        PHANTOM["Separate Phantom API\nNo task or audit writes"]
    end

    subgraph data["Persistent platform services"]
        PG[("PostgreSQL\nIdentity, tasks and workflows")]
        QD[("Qdrant\nKnowledge vectors")]
        REDIS[("Redis\nOptional shared state and events")]
    end

    subgraph fabric["Registered LAN devices"]
        LOCAL["Local Agents\nOllama, hardware probes, Usage"]
        TOOLS["Workspace tools + terminal\nallowed folders only"]
        TRUSTED["Trusted HTTPS agent\nNative Anthropic route"]
    end

    subgraph isolated["Opt-in Linux host deployment"]
        WORKER["Fresh Phantom CPU container\nNo network; removed after execution"]
        MODEL[("Preinstalled GGUF\nRead-only weights")]
    end

    CLOUD["External model providers"]
    OBS["Prometheus / Grafana\nOperational metrics"]

    DASH -- "HTTPS / WebSocket" --> API
    API --> TASK
    API --> PHANTOM
    TASK <--> PG
    TASK <--> QD
    API <--> REDIS
    TASK --> LOCAL
    TASK --> GATEWAY
    API --> AGENT
    AGENT --> GATEWAY
    AGENT -- "signed tool calls" --> TOOLS
    GATEWAY --> CLOUD
    GATEWAY --> LOCAL
    API --> FIT
    LOCAL -- "hardware_profile.v2" --> FIT
    TASK --> TRUSTED
    TASK --> PROVIDERS
    PROVIDERS --> CLOUD
    TRUSTED --> CLOUD
    LOCAL -- "Register and report Usage" --> API
    PHANTOM -. "Read-only session validation" .-> PG
    PHANTOM --> WORKER
    MODEL --> WORKER
    OBS -. "Scrape controller metrics" .-> API
```

Normal tasks pass through the persistent orchestrator and may retrieve knowledge
before inference. Controller-side cloud adapters do not require a local inference
node. Phantom requests use their own authenticated execution path and never call
the persistent orchestrator or cloud adapters. Session validation reads existing
identity data; it does not create a Phantom task record.

The controller and datastores run either with Docker Compose (server
deployments, multi-worker with Redis, Prometheus/Grafana) or inside the desktop
app's standalone mode (one worker, bundled PostgreSQL and Qdrant, loopback-only
unless network mode is on).
Phantom additionally requires the explicit Linux host setup above. Multi-worker
controllers require Redis for shared throttling, events and coordination;
Phantom capacity limits apply separately to each controller worker.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the components, the agent
loop, the provider catalog and the security boundaries, and
[CONTRIBUTING.md](CONTRIBUTING.md) for development conventions; the detailed
architecture decision log is maintained in the project vault.

## Installation

### Quick start: everything on one computer

Download the desktop app for your OS from the
[latest release](https://github.com/abdra7/Lycosa/releases/latest):

| OS | Artifact |
|---|---|
| Windows 10/11 (x64) | `Lycosa-windows-x64-setup-<version>.exe` (per-user install) |
| macOS 11+ (Apple silicon) | `Lycosa-macos-arm64-<version>.dmg` |
| macOS 11+ (Intel) | `Lycosa-macos-x64-<version>.dmg` |
| Linux (x86_64, glibc 2.35+) | `Lycosa-linux-amd64-<version>.deb` or `Lycosa-linux-x86_64-<version>.AppImage` |

**Updating an existing installation:** download the latest installer from
the release's **Assets**, close Lycosa, and install it over the previous
version. Your workspaces and app data are retained. Installations do not
update automatically when new source code is pushed to GitHub. For a remote
controller, update its backend too; CLI sessions require backend 0.5.1 or newer.

Open it and choose **Run Lycosa on this computer**. The first start takes
about half a minute (it creates the database), then you are signed in as the
generated local admin. Nothing else to install: the app carries its own
PostgreSQL 16, Qdrant and Python runtime. Your data lives in the app data
folder (`%LOCALAPPDATA%\com.lycosa.desktop`,
`~/Library/Application Support/com.lycosa.desktop` or
`~/.local/share/com.lycosa.desktop`) and survives updates and uninstalls;
**This computer** in the app shows the services, logs, backups and the
network-controller switch. See [desktop-tauri/README.md](desktop-tauri/README.md).

The installers are not code-signed: on Windows choose *More info → Run anyway*;
on macOS right-click the app and choose *Open* (or run
`xattr -dr com.apple.quarantine /Applications/Lycosa.app`).

### Server install: Docker controller + desktop app

For an always-on controller on a server (multi-worker with Redis,
Prometheus/Grafana), Lycosa has **two parts installed separately**:

1. the **controller** — a headless Docker Compose stack (API, PostgreSQL,
   Qdrant, Prometheus, Grafana) on your server or main machine;
2. the **desktop app** — on each operator's machine, from GitHub Releases
   (not a container), choosing *Connect to a controller*.

### 1. Controller (server / main machine)

Prerequisites: [Docker](https://docs.docker.com/get-docker/) with Compose v2,
and `git`.

```bash
curl -fsSL https://raw.githubusercontent.com/abdra7/Lycosa/main/scripts/install.sh | bash
```

or from a clone:

```bash
git clone https://github.com/abdra7/Lycosa.git
cd Lycosa
./scripts/install.sh
```

On Windows hosts, use PowerShell: `.\scripts\install.ps1`

The installer checks Docker, generates secrets into `.env`, asks for your
admin email/password, starts the stack, and prints the **controller URL**
(e.g. `http://192.168.9.80:8000`) to enter in the desktop app. Every setting
lives in the root `.env`, except Grafana's own login, which goes in
`.env.grafana` so the Grafana container never sees the controller's secrets;
committed defaults are in `infra/compose-defaults.env`.

Prefer plain compose? A fresh clone runs with **zero configuration** — no
`.env` needed:

```bash
docker compose -f infra/docker-compose.yml up --build -d
```

Safe defaults come from `infra/compose-defaults.env`; the API generates
`JWT_SECRET` and an admin password on first run (the password is printed once
in the `api` container logs — `docker compose -f infra/docker-compose.yml
logs api`). The installer-generated root `.env` overrides these defaults.

Local endpoints once up: API docs at `http://localhost:8000/docs`, Prometheus
at `:9090` (localhost only), Grafana at `:3001`. Postgres and Qdrant are
bound to `127.0.0.1` — only the API (`:8000`) and Grafana are reachable from
the LAN. Grafana runs on its own `monitoring` network with Prometheus and has
no route to Postgres, Qdrant or the API. Without `.env.grafana` it starts
with `admin`/`admin` and forces a new password on first sign-in, so sign in
once right after the first start.

### 2. Desktop app (operator's machine)

Install the app for your OS (table above), choose **Connect to a
controller**, enter the controller URL printed by the installer, and sign in
with the admin credentials you chose. Session tokens are kept in the OS
keychain; multiple controller profiles are supported, and the app never
starts local services for a remote controller.

### 3. Add nodes (each participating device)

1. In the desktop app, open **Nodes → Add node**. If other computers can't reach
   this one yet, it offers to turn **Network** on (and, on Windows, to allow the
   port in the firewall). Then it makes a key and shows the two lines to run.
2. On the new computer (Python 3.11+), install the agent:

   ```bash
   # macOS / Linux
   curl -fsSL https://raw.githubusercontent.com/abdra7/Lycosa/main/scripts/install-agent.sh | bash
   ```
   ```powershell
   # Windows
   irm https://raw.githubusercontent.com/abdra7/Lycosa/main/scripts/install-agent.ps1 | iex
   ```
3. Open a new terminal there and connect it. It remembers this, so the next time
   `lycosa-agent run` is enough:

   ```
   lycosa-agent run --controller-url http://<controller-host>:8000 --api-key lyc_...
   ```
4. Choose a model: open the computer under **Nodes**. It lists the models of every
   program there (Ollama, LM Studio, llama.cpp and others), which ones fit its
   memory, and the best ones to add. `lycosa-agent models` shows the same on the
   computer itself, and its owner can limit what Lycosa may use.

The installer sets up the agent of its own version, so it fits the controller; the
Windows one also opens the firewall ports of the agent. For a computer without
internet, take `lycosa_agent-<version>-py3-none-any.whl` from the
[release](https://github.com/abdra7/Lycosa/releases/latest) and set
`LYCOSA_AGENT_FILE` to it before you run the installer.

The node registers itself, gets a recommended role, and starts heartbeating.
See [agent/README.md](agent/README.md) for configuration and running the
agent as a systemd service.

### Finding devices on the LAN

Running agents announce themselves over mDNS (`_lycosa-agent._tcp`). In the
dashboard, **Nodes → Discovered on LAN → Scan** lists every machine running
`lycosa-agent` on your network and flags the ones not yet registered with
the controller. Discovery is advisory — joining the fabric still uses the
minted-key flow above. Set `LYCOSA_DISCOVERY_ENABLED=false` on an agent to
opt out.

The Windows installers (`install.ps1`, `install-agent.ps1`) open the ports
below automatically, and the desktop app opens its own with one button under
**This computer → Network**. If you installed another way, or devices still don't
appear, check firewalls on both ends:

| Port | Protocol | Machine | Used for |
|---|---|---|---|
| 8000 | TCP | controller host | REST API + dashboard traffic |
| 8010 | TCP | each agent | task dispatch (agent exec API) |
| 5353 | UDP (multicast) | agents + dashboard machine | mDNS discovery |

The agent binds `0.0.0.0` by default and advertises its detected LAN IP; on
multi-homed machines set `LYCOSA_ADVERTISE_URL` to the address the
controller can actually reach.

## Screenshots

<img width="959" height="599" alt="image" src="https://github.com/user-attachments/assets/3c45f389-fcae-4341-b9a1-27b2df2666ee" />
<img width="1600" height="1000" alt="image" src="https://github.com/user-attachments/assets/42e7d8e2-e2e0-4703-b145-c19323846244" />



*Screenshots of the Tauri desktop app are coming with a later release.*

## Deploy modes

- **Single machine** — the desktop app's standalone controller (optionally
  with its local node): a personal AI workstation with RAG, workflows and
  cloud or local models, no Docker needed.
- **Multi-machine LAN** (the sweet spot) — controller on an always-on box,
  agents on every device worth using; the scheduler places work by role and
  capacity, with automatic failover between candidates.
- **Compose-only / headless** — run just the controller stack and drive it
  entirely over the REST API (`/docs`) without the desktop app.
- **Controller-side cloud inference** — configure Provider Adapters for approved
  models without installing an inference agent on each operator device.
- **Ephemeral local inference** — enable Phantom on a Linux host controller with
  a local Docker engine and preinstalled model, following its deployment guide.

## Roadmap

**Sprint 18 — other computers and their local models** (v0.8.0):

- ✅ `lycosa-agent` connects, or says exactly why not; the controller tests the way
  back and shows a computer that can't receive tasks.
- ✅ Every local model program, the best models for each computer, an owner's limit,
  and workflow agents on the model of any computer.
- ✅ Token counts for every local model, estimated and marked where a program gives none.
- ✅ A board of agents with blocks, and each agent's own copy of a Git project.
- ✅ Files and commands only on the computer that runs Lycosa, until the connection
  between two computers is encrypted.

**Sprint 17 — universal agent runtime** (v0.6.0 and v0.7.0):

- ✅ Agent inside CLI sessions with workspace tools, approvals, checkpoints and
  Undo; prompt-JSON tool calls for models without native tools.
- ✅ Terminal commands like Claude Code (permissions, rules, background
  commands, Stop).
- ✅ Smart hardware detection and best models for each computer, with official
  download links (v0.6.0).
- ✅ Every OpenAI-compatible provider Hermes Agent supports, as data, plus a
  lease and reaper for agent turns (v0.7.0).
- ✅ Credentials: billing and sign-in labels on every account, key
  replacement and removal from the keychain, an **Update key** flow for
  invalid or expired keys, and leak tests (v0.7.0).
- ✅ Knowledge: every common document type, keyword search in any language
  and by file name, and knowledge in every CLI mode (v0.7.0).
- Next: Bedrock, Vertex AI and Azure adapters; more official subscription
  sign-ins where providers allow them; a controller-side tool registry and MCP
  client; an enforceable OS sandbox for commands; diffs and a file explorer in
  the desktop; live updates instead of polling.

Longer term:

- Async task queue behind `POST /tasks` (202 + polling)
- Re-embed job when a knowledge collection switches embedding backend
- mTLS / enrollment handshake for agent exec API hardening
- Distributed load testing
- Kubernetes deployment manifests

The detailed backlog is maintained in the project vault.

## Repository layout

| Directory | Contents |
|---|---|
| `backend/` | FastAPI controller: task/workflow orchestration, RAG, Phantom API |
| `backend/app/llm/` | Universal LLM layer: provider catalog loader, adapters, gateway, routing, credential vault |
| `backend/app/agent_runtime/` | Agent loop for CLI sessions: modes, approvals, prompt-JSON tools, terminal-command permissions, leases |
| `backend/config/` | Data validated at startup: `llm_providers.yml` (providers), `llm_catalog.yml` (models), pricing, role rules |
| `agent/` | Local Agent runtime, Usage telemetry and optional MCP companion |
| `agent/lycosa_agent/probes/` | Vendor-neutral hardware probes (CPU, memory, GPU, NPU, disk, runtime) |
| `agent/lycosa_agent/workspace/` | Workspace tools and the confined terminal the agent uses |
| `desktop-tauri/` | The desktop app: React + TypeScript UI, Rust shell and the supervisor of the standalone controller (Tauri 2) |
| `infra/` | Docker Compose, Prometheus/Grafana configuration and isolated Phantom worker image |
| `docs/` | Public feature guides, validation notes and brand assets; internal context lives in the project Vault |
| `scripts/` | Install and release tooling |

## Development

Backend (Python 3.11+):

```bash
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev,providers]"
pytest                        # run tests
ruff check . && ruff format --check .               # lint
uvicorn app.main:app --reload # run the API locally
```

The `providers` extra enables SDK transport tests; provider requests in those tests
use intercepted HTTP and synthetic credentials. Agent: install `.[dev]` and run
the same test/lint commands from `agent/`. Desktop app: see
[desktop-tauri/README.md](desktop-tauri/README.md) (`npm ci`, `npm test`,
`npx tauri dev`; `python scripts/stage_runtime.py` stages the standalone
runtime).

Releases are cut by tagging `v*` — CI builds the backend image (GHCR) and,
on native Windows, Linux and macOS runners, the desktop installers with their
bundled runtime; every package is installed and smoke-tested before it is
attached to the GitHub Release. See [CHANGELOG.md](CHANGELOG.md) for release
history.

## Contributing

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) for
branching, commit, and code conventions, and
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) for community guidelines.

## Security

LAN-first means the controller expects to live on a trusted network; see
[SECURITY.md](SECURITY.md) for the threat model, hardening notes, and how to
report vulnerabilities.

## License

Lycosa is released under the [MIT License](LICENSE). The desktop app's icons
are by others: see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
