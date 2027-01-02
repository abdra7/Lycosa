# Lycosa user guide

The long version of the [README](../README.md): how each part is set up, what it does and
where its limits are.

- [All features](#features)
- [Install and connect](#install-and-connect): the desktop app, a server with Docker, more
  computers, ports
- [Choose an execution path](#choose-an-execution-path)
- [Universal LLM layer](#universal-llm-layer): providers, plans, keys, routing
- [Usage and costs](#usage-and-costs)
- [Agent in CLI sessions](#agent-in-cli-sessions)
- [Hardware and best models](#hardware-and-best-models)
- [Claude subscription](#claude-subscription)
- [Phantom Agents](#phantom-agents)
- [Provider Adapters](#provider-adapters)
- [Deploy modes](#deploy-modes)
- [Roadmap](#roadmap)
- [Development](#development)

More guides: [Prince, the voice assistant](VOICE.md), [bots and web search](BOTS.md), [what an agent may do](AGENT_PERMISSIONS.md),
[which models work](SUPPORTED_MODELS.md), [back up, update, go back](OPERATIONS.md),
[architecture](ARCHITECTURE.md).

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
- **Prince, the voice assistant** — talk to Lycosa. It opens pages, prepares bots and
  workflows, and, when you allow it, uses your Windows computer. It asks aloud before it
  deletes, overwrites or runs a command. See [Prince](VOICE.md).
- **An agent inside your CLI sessions** — pick Plan, Agent or Autonomous in a
  session and the model reads, writes and edits files and runs terminal
  commands in a folder you allow, with Claude Code-style permissions,
  approvals, Stop and Undo. Works with any connected account, including your
  ChatGPT or Claude plan.
- **Bots** — assistants you make once, from nothing or from a template, and talk to
  in many chats. Each has its own instructions, model and permissions, and starts
  without any tool. See [Bots](BOTS.md).
- **Group chats** — several of your bots in one chat, one after the other, with `@` for one of
  them. Every action asks you, and a bot can plan a workflow that starts only after your yes.
  See [several bots in one chat](BOTS.md#several-bots-in-one-chat).
- **Web search, off by default** — bots and agents can search the web and read public
  pages, and ask you before each one. No key needed.
- **A browser, off by default** — agents read the websites on your list in your own Edge
  or Chrome, fill in forms and click, and ask you before each of these actions. See
  [the browser of an agent](BROWSER.md).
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
  provider, model and node settings. One is open at a time; the others can go
  on working meanwhile.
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
  signs you in and keeps you signed in until you sign out, watches and
  restarts them, and stops them cleanly when it closes. Opt into network-controller mode to let other devices join.

## Install and connect

### Quick start: everything on one computer

Download the desktop app for your OS from the
[latest release](https://github.com/abdra7/Lycosa/releases/latest):

| OS | Artifact |
|---|---|
| Windows 10/11 (x64) | `Lycosa-windows-x64-setup-<version>.exe` (per-user install) |
| macOS 11+ (Apple silicon) | `Lycosa-macos-arm64-<version>.dmg` |
| macOS 11+ (Intel) | `Lycosa-macos-x64-<version>.dmg` |
| Linux (x86_64, glibc 2.35+) | `Lycosa-linux-amd64-<version>.deb` or `Lycosa-linux-x86_64-<version>.AppImage` |

Later versions come [from inside the app](#updates).

Open it and choose **Run Lycosa on this computer**. The first start takes
about half a minute (it creates the database), then you are signed in as the
generated local admin. Nothing else to install: the app carries its own
PostgreSQL 16, Qdrant and Python runtime. Your data lives in the app data
folder (`%LOCALAPPDATA%\com.lycosa.desktop`,
`~/Library/Application Support/com.lycosa.desktop` or
`~/.local/share/com.lycosa.desktop`) and survives updates and uninstalls;
**Settings → This computer** in the app shows the services, logs, backups and the
network-controller switch. See [desktop-tauri/README.md](../desktop-tauri/README.md).

The installers are not code-signed: on Windows choose *More info → Run anyway*;
on macOS right-click the app and choose *Open* (or run
`xattr -dr com.apple.quarantine /Applications/Lycosa.app`).

### Updates

From 0.11.0 on, Lycosa looks at its [releases on GitHub](https://github.com/abdra7/Lycosa/releases)
when it starts and every six hours. A new version shows a card at the bottom right with what is new.

- **Update now** gets it, checks its signature, closes Lycosa, installs the new version and starts
  it. A file without the signature of Lycosa's releases is thrown away.
- **Nothing that works is stopped.** While agents, workflows, groups, documents or model downloads
  are at work, the card says so and offers *When they are done*.
- **Later** hides the card until the next start.
- **You can't go back to an older version afterwards,** because it can't open the newer data.
  Lycosa backs its database up before a new version changes it; see
  [back up, update, go back](OPERATIONS.md).
- ***Settings → About*** has *Check for updates*, and two switches: look by itself (on), and get the
  new version by itself (off). Installing always asks.

Without internet nothing is said. What leaves your computer is the question for the newest version,
which shows GitHub your internet address and nothing about you or your work.

**By hand**, once from a version before 0.11.0, and always with the `.deb`: close Lycosa and install
the new version over the old one. Your data stays. On macOS the update from inside the app is built
but nobody has tried it yet. A controller on a server and `lycosa-agent` on other computers are
updated there.

### Server install: Docker controller + desktop app

For an always-on controller on a server (multi-worker with Redis,
Prometheus/Grafana), Lycosa has **two parts installed separately**:

1. the **controller** — a headless Docker Compose stack (API, PostgreSQL,
   Qdrant, Prometheus, Grafana) on your server or main machine;
2. the **desktop app** — on each operator's machine, from GitHub Releases
   (not a container), choosing *Connect to a controller*.

#### 1. Controller (server / main machine)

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

#### 2. Desktop app (operator's machine)

Install the app for your OS (table above), choose **Connect to a
controller**, enter the controller URL printed by the installer, and sign in
with the admin credentials you chose. Session tokens are kept in the OS
keychain; multiple controller profiles are supported, and the app never
starts local services for a remote controller.

#### 3. Add nodes (each participating device)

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
See [agent/README.md](../agent/README.md) for configuration and running the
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
**Settings → This computer → Network**. If you installed another way, or devices still don't
appear, check firewalls on both ends:

| Port | Protocol | Machine | Used for |
|---|---|---|---|
| 8000 | TCP | controller host | REST API + dashboard traffic |
| 8010 | TCP | each agent | task dispatch (agent exec API) |
| 5353 | UDP (multicast) | agents + dashboard machine | mDNS discovery |

The agent binds `0.0.0.0` by default and advertises its detected LAN IP; on
multi-homed machines set `LYCOSA_ADVERTISE_URL` to the address the
controller can actually reach.

## Choose an execution path

| Path | Where inference runs | Task content | Setup |
|---|---|---|---|
| **Universal LLM layer** (`llm_account_id` or `route`) | The controller calls the provider account or local runtime you connected | Normal task history is retained; provider retention also applies to cloud accounts | Connect an account under **Providers** in the desktop app, then pick a default model |
| **Local Agents** (`ollama`) | Registered LAN device | Normal task history is retained | Install an agent and a local model |
| **Provider Adapters** (for example `openai`, `gemini`, `azure`) | Cloud provider, called by the controller | Normal task history is retained; provider retention also applies | Install the optional adapter extra, allowlist models and configure credentials |
| **Native cloud routes** (`anthropic`, `openrouter`) | Trusted HTTPS agent for Anthropic; controller for OpenRouter (any model) | Normal task history is retained | Configure the native route's credentials and policy |
| **Phantom Agents** (`phantom_local`) | Fresh local CPU container | No application task-content persistence; one-time result | Linux host controller, local Docker socket and a preinstalled GGUF model |

## Universal LLM layer

Open **Settings → Providers** in the desktop app and connect an account: an API key for a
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
  tools itself. See [Usage and costs](#usage-and-costs) for what is counted.

`python backend/scripts/smoke_llm.py --execute --email <admin>` checks a running
controller's accounts with real calls.

## Usage and costs

**Settings → Usage** shows what your models used in the last 7, 30 or 90 days: the tokens
first, then what they cost. Each day is a day in your own time zone. The controller adds the
numbers up; the page only shows them.

**What is counted:** every request of agents, bots, workflows and plain answers, with your
plans, your API keys and the models on your computers. That includes a request that failed or
that you stopped. Private (Phantom) agents are not counted, because Lycosa keeps nothing about
them.

**Tokens** are what the model's program reported. A program that reports none (some local
ones) gets Lycosa's own count of the text, and the page says *estimated* next to it. Cached
input and reasoning are shown apart, since the update to 0.10.1: they were not kept before.

**Costs** come from different places, and the page says which:

| On the page | Where the number is from |
|---|---|
| **billed** | The provider reported it with the answer (OpenRouter) |
| **your price** | Your own price for the model in `backend/config/llm_pricing.yml` |
| **public price** | The tokens at the provider's public API price. A free key or a discount costs you less |
| **in your plan** | The same for a plan (Claude, ChatGPT, Z.ai Coding Plan): what the tokens would cost with a normal API key. You pay the plan, not this |
| **no bill** | A model on your own computer |
| **unknown** | Lycosa knows no price for it. It is never shown as $0.00, and never guessed |

The public prices are in `backend/config/llm_prices.yml`, each with the page it is from and
the day it was looked up. They are US dollars without tax, for normal requests. Prices change:
the bill of your provider is always the right one. Requests from before 0.10.1 have no public
price, because what was read from a cache wasn't kept. The big number says how much of your
tokens it stands for.

These prices are only for this page. They never stop an agent and never choose a model.

## Agent in CLI sessions

The agent lives in your **CLI** sessions; there is no separate screen.

1. Allow a folder on the computer that runs Lycosa. Agents use files and commands
   only there; on other computers they use the models, until the connection between
   two computers is encrypted (ADR-067):
   - in the desktop app: **Settings → This computer → Node → Folders for
     agents → Add folder**, and turn on **Let agents run terminal commands
     in these folders** if you want commands too;
   - for a controller without the desktop app: on an agent of the same computer,
     `lycosa-agent run --workspace /path/to/folder` and, for commands,
     `LYCOSA_AGENT_COMMANDS=true`. A controller in Docker needs one more setting; see
     [What a Lycosa agent may do](AGENT_PERMISSIONS.md).
2. In a CLI session's settings, pick the model (any connected account, a
   route, or a model of your own computer), the computer, the folder and a mode:
   - **Chat:** no tools;
   - **Plan:** read-only (files, search, git status/diff and read-only
     commands);
   - **Agent:** every change and every command that isn't read-only asks you;
   - **Autonomous:** changes run, but deletes, overwrites and commands still
     follow your rules.
3. Type the task. Each tool call, command output and approval request appears
   inline in the session.

**With a model on your own computer** (Ollama, LM Studio and others): choose *Route:
Selected provider / node* and *Provider: Ollama (local)*, then the computer that runs the
model and the model. No account is needed. Take one that says *tools* in the list; small
models often miss steps.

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

More: [what an agent may do](AGENT_PERMISSIONS.md),
[bots and web search](BOTS.md),
[which models work](SUPPORTED_MODELS.md),
[back up, update, go back](OPERATIONS.md).

**Models without native tool calling** (the Claude plan, some local models)
use a strict prompt-JSON protocol with the same approvals (ADR-048). **Stop**
ends a turn mid-step, and a plain answer while it is being written; a controller restart never leaves a session stuck in
"running": turns hold a lease and an orphaned one is failed within about two
minutes (ADR-052). Cloud models need your explicit consent before workspace
content is sent to the provider.

## Messages and answers

The same in every chat: *CLI* sessions, bots, groups of bots, and the agents of a workflow.

- **Enter** sends, **Shift + Enter** makes a new line.
- **While an answer is being written** you can go on. *Enter* puts your message into the queue: it is
  sent when the answer is done. *Ctrl + Enter* tells an agent at work now: it reads your message
  between two of its steps. What waits stands below the chat and can be changed or taken out. After
  *Stop* it waits until you press *Send now*.
- **Ctrl + S puts your draft aside** and empties the box. *Stash* at the top of the box holds up to 20
  drafts with their pasted texts and pictures, for all chats. *Ctrl + S* in an empty box brings the
  last one back. They stay on this computer.
- **Pictures** (PNG, JPEG, WebP, GIF): paste them, drop them on the box, or take the clip. Click one
  to draw on it, with an arrow, a circle or a box. One message can have 8 pictures, 4 MB each
  and 20 MB together; a larger one is made smaller. They go to the model's provider, like your text.
  A model that is known not to see pictures gets no message with one: choose another model, or take
  the picture out.
- **Commands:** type `/` in the box. `/model` changes the model, `/new` starts a chat, `/clear` lets
  the model forget this one, `/search` looks for words in all your chats, `/routine` starts one of
  your workflows, `/attach` adds a picture. Below them stands what the provider has: `/effort` for how
  much the model thinks, and `/usage` of a Claude plan. `/` and a word is never sent
  to a model; with a space before it, it is text.
- **A long pasted text becomes a small file** in the line where you paste it, from about 4,000
  characters on. Put the mouse on it for its size, click it to read or copy it, and write your
  question around it. The model gets the whole text and knows where it belongs. One message can have
  200,000 characters, its pasted texts included, and 20 pasted texts. What is longer isn't cut: the
  box says so, and nothing is sent. Whether a model can read that much is up to the model.
- **Your own messages** show bold text, lists, quotes and code, and keep your line breaks. The copy
  button gives the text as you wrote it, with the pasted texts in their places.
- **Code** shows its language and its colors, with buttons to wrap long lines and to copy. A block
  for the shell of your computer also has **Run**: see
  [commands out of an answer](AGENT_PERMISSIONS.md#commands-out-of-an-answer).
- **Diagrams** that a model writes as Mermaid are drawn. Open one large to zoom and move it, copy its
  text, or save it as PNG or SVG. With a mistake in it you see its text. Nothing in a diagram can
  open a website or load a picture.
- **Thinking:** when the provider sends what its model thought before the answer, it stands above
  the answer, closed. Some providers send a summary, some nothing. It isn't sent back to the model.
- **Below an answer** stand the model, its tokens and what it cost: in your plan, billed by the
  provider, at your own price, at the public price, or no bill because it ran on your own computer.
  When Lycosa doesn't know the cost, it says so. See [usage and costs](#usage-and-costs).

### What a model remembers

A model gets the chat so far with every message, which costs tokens and fills its memory.

- **Clear** (`/clear`) lets it start new. Nothing is deleted: you still see all of the chat, with a
  line where the model began again, and the model, mode, folder and files stay.
- **For a workflow:** *Clear memories…* on the *Workflows* page clears its agents, all or the ones
  you choose. An agent at work is left out.
- **A limit** clears it by itself: 100k, 250k, 500k, 1M or your own number of tokens, in and out
  since the last clear. It happens only between two turns, never in the middle of one. An agent can
  have another limit than its workflow. Where a program doesn't count its tokens, Lycosa estimates
  them and shows `≈`.
- **One model for all agents:** the menu of an agent copies its model and mode to the others of its
  workflow. Each keeps its own computer and folder. One at work changes with its next turn.

## Hardware and best models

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

## Claude subscription

Use your own Claude Pro/Max plan inside Lycosa through a node that runs
Claude Code:

1. On that machine, install Claude Code and sign in with `claude auth login`
   (Anthropic's own sign-in; Lycosa is not involved).
2. In the desktop app, open **Settings → Providers → Claude subscription → Connect**.
   On the computer that runs Lycosa, press **Use this computer**. It is off
   until you do, and **Settings → This computer → Node** turns it off again.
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

## Phantom Agents

Use **CLI → Phantom task (no history)** to run a configured local model through
`POST /api/v1/phantom/tasks`. Each container has no network, read-only model
weights, bounded resources and temporary scratch space. The response is returned
only after Docker confirms removal; it cannot be retrieved from Recent Tasks.
Phantom requests bypass RAG, workflows and task/audit writes.

This reduces retained content at the application level. Container cleanup and
clearing the dialog do not guarantee physical RAM erasure. The controller must
run on a Linux host with access to its local Docker engine; the standard Compose
deployment does not enable this access automatically.
See [Phantom setup and privacy boundaries](PHANTOM_AGENTS.md).

## Provider Adapters

Install `pip install -e ".[providers]"` from `backend/`, define exact model
allowlists in `PROVIDER_PROFILES`, then configure API keys in **Settings → Admin → Legacy provider keys**
or supported Bedrock/Vertex AI workload identity. Docker builds can opt in with
`LYCOSA_EXTRAS=providers`. The authenticated provider catalogue supplies the
desktop's available aliases; a displayed name does not establish live access.

Adapters support non-streaming text requests, including ordinary workflow task
steps. They do not add tool calls, autonomous loops or automatic provider
fallbacks. Native Ollama, trusted-node Anthropic and OpenRouter keep
their existing execution policies. See [provider setup](PROVIDER_ADAPTERS.md)
and the [Agent capability/MCP guide](../agent/CAPABILITIES.md).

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

**Sprint 26 — a voice assistant and a new design** (v0.12.0):

- ✅ Prince hears you, answers aloud and uses Lycosa. On Windows it can use the computer too, off
  until you turn it on. Lycosa itself checks your spoken yes. See [Prince](VOICE.md).
- ✅ With one model that hears and speaks, or three parts of your choice, also with the free voices
  of Windows.
- ✅ A new design for every page, a search for everything, and the steps of an agent in one line.
- ✅ A ring in the chats for the memory of the model and the limits of a Claude plan.

**Sprint 25 — chat, workflow control, approvals everywhere, updates** (v0.11.0):

- ✅ Write while it works: a queue, a word in between, and a stash for drafts. Pictures, diagrams,
  long pasted texts and commands after `/`. See [Messages and answers](#messages-and-answers).
- ✅ Clear what a model remembers, with a limit, for a chat or a whole workflow.
- ✅ Every question of an agent on a card, on every page.
- ✅ New versions from inside the app, signed. See [Updates](#updates).

**Sprint 24 — several bots in one chat** (v0.10.5):

- ✅ A group chat of your bots: name one with `@`, or let the ones that fit answer. Every action asks.
- ✅ A bot plans a workflow with a schedule, and it is created only after your yes.
- ✅ Bots that ask each other, off until you turn it on. See
  [Bots](BOTS.md#several-bots-in-one-chat).

**Settings menu and Usage page** (v0.10.1):

- ✅ *Settings* at the bottom of the left menu, with Usage, Appearance, About, Providers,
  Admin and This computer.
- ✅ A new Knowledge page: a card for each collection, with its documents and state.
- ✅ A page with the tokens and costs of all your models. See
  [Usage and costs](#usage-and-costs).

**Sprint 22 — better tools for agents** (v0.10.0):

- ✅ A search that finds large files and other encodings, and says what it left out; several
  edits as one change.
- ✅ A browser for agents and bots, off until you turn it on. See [Browser](BROWSER.md).
- ✅ Agents read Word, Excel, PowerPoint and PDF files, on Windows scanned PDFs too.
- ✅ An agent asks you a question with answers to choose from, and shows its task list.
- ✅ Far fewer tokens in long chats.

**Sprint 21 — repairs from a test of the whole app** (v0.9.1):

- ✅ Commands that ran without a question, Undo that took your own work with it, and an
  approval that counted twice are repaired.

**Sprint 20 — bots and web search** (v0.9.0):

- ✅ Bots: assistants with their own instructions, model and permissions, from nothing or
  from five templates, with as many chats as you like. See [Bots](BOTS.md).
- ✅ Web search for bots and agents from your own computer, without a key. It is off until
  you turn it on, and asks before each search and each page.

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
[desktop-tauri/README.md](../desktop-tauri/README.md) (`npm ci`, `npm test`,
`npx tauri dev`; `python scripts/stage_runtime.py` stages the standalone
runtime).

Releases are cut by tagging `v*` — CI builds the backend image (GHCR) and,
on native Windows, Linux and macOS runners, the desktop installers with their
bundled runtime; every package is installed and smoke-tested before it is
attached to the GitHub Release. See [CHANGELOG.md](../CHANGELOG.md) for release
history.
