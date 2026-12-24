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
- Tools on **another** computer than the controller's own travel over plain HTTP. Don't
  allow folders or commands there until that connection is encrypted.

Known LAN-scope trade-offs (see ADR-011 and the backlog):

- Controller ↔ agent traffic is plain HTTP on the LAN; agent execution APIs
  are protected by per-boot random tokens, stored retrievably in the
  controller database. mTLS / enrollment handshakes are future hardening.
- No TLS termination is included; put the API behind a reverse proxy with
  TLS if you need it to leave the trusted network.

## Supported versions

Only the latest minor release receives security fixes.
