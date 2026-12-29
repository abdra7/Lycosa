# Security Policy

## Reporting a vulnerability

Please report vulnerabilities privately via
[GitHub Security Advisories](https://github.com/abdra7/Lycosa/security/advisories/new)
— do **not** open a public issue for security problems. You should receive a
response within a week. Please include reproduction steps and the affected
component (backend, agent, desktop app, install scripts).

## Threat model (read this before deploying)

Lycosa is **LAN-first**: the controller and agents are designed to run on a
trusted local network. Out of the box it is **not** hardened for exposure to
the public internet.

What the design already provides:

- Passwords hashed with argon2id; API keys stored as prefix + SHA-256 only.
- JWT access tokens backed by revocable server-side sessions (logout kills
  the token immediately).
- Role-based access control (`admin` / `operator` / `node`) on every
  endpoint; nodes can only act as nodes.
- Rate limiting on the API edge; consistent error envelope that never leaks
  internals.
- One API key = one node identity; revoking the key severs the node.
- A node's registered agent URL must be a bare `http(s)://host[:port]` origin,
  so a node key cannot point controller requests at other services.
- Every audited action records its actor (user or API key) and audit rows are
  written before provider credentials change.
- **Agents with tools** (files, terminal commands, MCP servers) are off until the
  owner of a computer allows a folder there; the controller can't turn them on.
  What asks first, and what is never allowed, is in
  [What a Lycosa agent may do](docs/AGENT_PERMISSIONS.md). Deletes, overwrites,
  commands and MCP calls carry a signature for exactly that call, valid once.
- Agents use files and commands **only on the controller's own computer** (ADR-067). The
  controller refuses them on every other one, because that connection isn't encrypted
  and mutually authenticated yet. `SAME_COMPUTER_HOSTS` is for a controller in Docker
  whose agent runs on the same host; another computer named there loses this protection.
- File tools stay in the allowed folder and never follow links. Every change can be
  undone; every action is in the audit log.
- Commands and MCP servers get an environment without Lycosa's keys or anything that
  looks like a secret.
- What a model, a file, a web page, another agent or an MCP server says is never a
  permission: the policy is code, not part of the prompt.
- Grafana (LAN-published) runs on an isolated monitoring network and never
  receives the controller's `.env` secrets.

Known trade-offs of agents with tools:

- **There is no sandbox.** An approved command or MCP tool runs with the rights of the
  user account and can reach outside the folder. An MCP server runs from the moment an
  agent uses that computer, before any of its tools is approved.
- On Windows, the check for links and the use of a path are two steps. A program that
  swaps a folder for a junction in between could win. Linux and macOS open each step
  without following links.
- A model on **another** computer gets its prompts, and what the agent read for it,
  over plain HTTP.

Documents in *Knowledge* are material, and a model reads them:

- **A document can hold sentences that are meant for the model** ("ignore what you were
  told before"). Its passages go into the prompt, each with the file's name, and a chat is
  told that they are material and not instructions. No wording makes a model immune: a bad
  document can bend an **answer**.
- It can't give a permission. What an agent may do is decided by code and by your *yes*, and
  a plain answer has no tools at all.
- Only an administrator or an operator can upload. A node's key can neither upload nor read.
- So upload only documents whose source you trust. *Knowledge → Retrieval playground* shows
  which passages a question finds, with their files.
- This protection counts on trusted uploads. If people you don't trust could ever upload,
  the separation of passages and instructions has to be made stronger first.

Known LAN-scope trade-offs (see ADR-011 and the backlog):

- Controller ↔ agent traffic is plain HTTP on the LAN; agent execution APIs
  are protected by per-boot random tokens, stored retrievably in the
  controller database. mTLS / enrollment handshakes are future hardening.
- No TLS termination is included; put the API behind a reverse proxy with
  TLS if you need it to leave the trusted network.

## Supported versions

Only the latest minor release receives security fixes.
