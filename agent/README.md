# Lycosa Local Agent

The installable runtime that turns a device into a Lycosa node: it collects
the machine's hardware profile, registers with the controller, sends
heartbeats with live health metrics, and exposes a token-protected local
execution API that the controller dispatches tasks to.

## Install

Requires Python 3.11+ and internet access to GitHub and PyPI. The installers
select a compatible Python, reuse pipx if available or bootstrap it in an
isolated venv, and verify that the installed agent starts. Git is not required.

Windows (PowerShell):

```powershell
irm https://raw.githubusercontent.com/abdra7/Lycosa/main/scripts/install-agent.ps1 | iex
```

macOS / Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/abdra7/Lycosa/main/scripts/install-agent.sh | bash
```

Open a new terminal after the Bash installer, or use the full executable path
it prints. A child shell cannot update the current terminal's PATH. Windows
updates the current PowerShell PATH as well as asking pipx to persist it.

The installer sets up the agent of its own Lycosa version. **Nodes > Add node** in
the app shows the installer that fits your controller. To choose something else, set
one of these before you run it:

| Variable | Installs |
|---|---|
| `LYCOSA_AGENT_VERSION=0.11.0` | That release (`main` for the newest code) |
| `LYCOSA_AGENT_FILE=<path>.whl` | A file you copied here. Each release has `lycosa_agent-<version>-py3-none-any.whl`, with its checksum in `SHA256SUMS.txt`. Its Python packages still come from PyPI |

With an existing [pipx](https://pipx.pypa.io) installation, you can also install
directly (replace `python3.11` with your Python 3.11+ executable):

```bash
pipx install --python python3.11 "https://github.com/abdra7/Lycosa/archive/refs/tags/v0.11.0.zip#subdirectory=agent"
```

For local models, install and start a program that runs them (see *Local models*).
The agent installer does not install one; without it this computer can join but
can't answer. The agent never downloads models on its own: the desktop app
recommends models that fit this machine and opens each one's official download
page. A new model, or a program you start later, shows up by itself within a
minute; **Rescan models** on the node does it at once. (`LYCOSA_AUTO_PULL_MODEL=true` restores the old opt-in behavior of pulling
a hardware-fit model into an empty Ollama on first start.)

### Local models

Any program on this computer that runs models works, and several at once.
`lycosa-agent models` lists what the agent finds.

| Program | Found by itself at | Notes |
|---|---|---|
| Ollama | `localhost:11434`, or `OLLAMA_HOST` | |
| LM Studio | `localhost:1234` | Start its server under *Developer* |
| llama.cpp | `localhost:8080` | `llama-server -m model.gguf` |
| vLLM | `localhost:8000` | |
| SGLang | `localhost:30000` | |
| LocalAI | `localhost:8080` | |
| Jan | `localhost:1337` | *Settings > Local API Server*. It asks for a key |
| LiteLLM, ClawRouter | `localhost:4000`, `localhost:8402` | They can send prompts to other companies, so the agent uses them only after you add their address |

A program is recognised by its reply, not by its port, and only this computer's
own addresses are tried. For another port, a key, or any other program that
speaks the OpenAI API, give its address, and its key after a space:

```bash
lycosa-agent run --local-server http://localhost:9000/v1 --local-server http://localhost:1337 MY-KEY
```

- The key stays on this computer: it is saved in the settings file, which only you
  can read, and is never sent to the controller or written to a log.
- Models on another computer's address, and those of LiteLLM and ClawRouter, count as
  *leaves this computer*: they are never picked by themselves, nor for a private task.
- With LM Link, LM Studio can answer from another device of yours and doesn't say so.
- A model file (`.gguf`) can't answer by itself; a program must run it.
  `lycosa-agent models` shows how, for the programs you have.
- Limit what Lycosa may use here: `--only-program` and `--only-model`, repeated for
  several. The agent refuses everything else, whatever the controller asks.
  `--only-model all` lifts the limit.
- Tokens are the program's own count. Where it gives none, the controller estimates
  them from the text and marks them with ≈.

### Workspace tools (file agent)

Lycosa agents can read and change files only inside folders that **this
computer's owner** allows. Tools are off by default:

```bash
lycosa-agent run --workspace /home/me/lycosa-lab
```

The controller uses them **only when it runs on this same computer**. On another
computer they would cross the network over plain HTTP, so it refuses them there until
that connection is encrypted; the models of this computer work either way.

**Tools:**
- read and list: `read_file` (a part of it by lines or bytes, in files of any size),
  `list_directory`;
- documents: `read_document` gives a Word, Excel, PowerPoint, PDF, OpenDocument, RTF, EPUB
  or HTML file of up to 20 MB to the controller, which makes the text;
- search: `search_files`, `search_content`. An answer names in `left_out` what wasn't
  looked at;
- git (read-only): `git_status`, `git_diff`;
- `get_system_info`;
- write: `create_file`, `edit_file`, `edit_files` (several edits, all or none),
  `create_directory`, `move_file`, `copy_file`;
- destructive: `delete_file`, `delete_directory`.

**Safety:**
- **Confinement:** paths must stay inside the allowed folder. Symlinks, `..`,
  absolute paths and device names are refused. On Linux and macOS each step is
  opened without following links.
- **Approvals:** deletes and overwrites run only with an approval the
  controller signed for that exact action, and each approval works once.
- **Undo:** every change takes a checkpoint first (kept in
  `~/.lycosa-agent/checkpoints`), so it can be rolled back without clobbering
  later edits.
- **Git:** read-only git disables repository-supplied programs (fsmonitor,
  external diff, filters, pager).
- **Commands:** off unless you set `LYCOSA_AGENT_COMMANDS=true`. They are not
  sandboxed: an approved command runs with your account's rights.

What asks first in which mode, and how to take a permission back:
[What a Lycosa agent may do](../docs/AGENT_PERMISSIONS.md).

### Your MCP servers

Agents that work on this computer can use the tools of your own
[MCP](https://modelcontextprotocol.io) servers. List them in
`~/.lycosa-agent/mcp.json`, in the format other MCP clients use:

```json
{"mcpServers": {"files": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/home/me/lab"]}}}
```

```bash
lycosa-agent mcp      # starts each server once and lists its tools
```

Every call asks the user first. A server runs with your account's rights, so add only
servers you trust. Supported: programs (stdio) and addresses (Streamable HTTP), with
the 2026-07-28 protocol and the older ones; not OAuth or the old SSE connection.

### Installation troubleshooting

- **Python not found / too old:** install Python 3.11+ and reopen the terminal.
  The Windows installer also checks the `py` launcher; the Bash installer checks
  versioned executables when `python3` is older.
- **venv / ensurepip missing (Debian/Ubuntu):** install the venv package for the
  selected Python (for example `python3-venv`), or install pipx with the OS package
  manager, then rerun. The installer does not modify OS-managed Python packages.
- **Download/build fails:** the installer stops and retains the underlying
  pip/pipx error. Check access to GitHub and PyPI, proxy/certificate settings and
  the Python version reported by the installer.
- **Command not found:** use the full path printed at the end, or open a new
  terminal after successful `ensurepath`. Custom `PIPX_BIN_DIR` is respected.
- **Windows firewall warning:** package installation succeeded but network
  access may still be blocked. Rerun and accept UAC or configure inbound TCP
  8010 and UDP 5353 manually. Managed deployments can explicitly set
  `LYCOSA_SKIP_FIREWALL=1`; this does not open ports.
- **Registers but tasks cannot reach it:** allow TCP 8010 on the agent and
  verify its advertised address is reachable from the controller. With VPNs or
  multiple adapters, set `LYCOSA_ADVERTISE_URL` explicitly. Port 5353 is for
  discovery only; the controller URL must be reachable independently.

## Run

1. In the Lycosa app, open **Nodes > Add node**: it creates this computer's key
   and shows the controller's address. Turn **Network** on there first, or other
   computers can't reach it.
2. Test the connection. This changes nothing:

   ```
   lycosa-agent check --controller-url http://192.168.1.10:8000 --api-key lyc_...
   ```
3. Start the agent with the same values:

   ```
   lycosa-agent run --controller-url http://192.168.1.10:8000 --api-key lyc_...
   ```

The agent opens its port, registers, and sends a heartbeat every 15 s. When the
controller accepts it, the flags are saved in `~/.lycosa-agent/settings.json`,
readable only by your user, so the next start is just `lycosa-agent run`. Add
`--no-save` to skip that, and use `lycosa-agent settings` to see what is saved
(the key is never shown). Values from environment variables are not saved.

If the controller is off or restarts, the agent keeps trying. It stops by itself
when the computer is removed in Lycosa or its key is revoked. Routers can give a
computer a new address: if a working address stops answering, compare it with the
one under **Nodes > Add node**.

| Flag | Meaning |
|---|---|
| `--controller-url` | Address of the Lycosa app |
| `--api-key` | This computer's node key |
| `--name` | This computer's name in Lycosa |
| `--host`, `--port` | Where the agent listens (`0.0.0.0`, `8010`) |
| `--advertise-url` | Address the controller uses, when the one found is wrong |
| `--local-server URL [KEY]` | A program that runs models, when it isn't found by itself; repeatable |
| `--only-program NAME`, `--only-model NAME` | Lycosa may use only these; repeatable, `all` lifts the limit |
| `--workspace FOLDER` | Folder Lycosa agents may read and change, when the controller runs on this computer too; repeatable |

### Ports and firewalls

| Port | On | Who connects |
|---|---|---|
| TCP 8000 | The computer with the Lycosa app (**Network** on) | This agent |
| TCP 8010 | This computer | The controller, with every task |
| UDP 5353 | Both | mDNS, only to find each other under **Scan** |

- **Windows:** the installer opens 8010 and 5353 here after the administrator prompt.
  On the app's computer, **Settings > This computer > Network > Allow in Windows Firewall** opens
  its port.
- **macOS:** the firewall is off by default. When it is on, allow incoming connections
  for Python when macOS asks.
- **Linux:** for example `sudo ufw allow from 192.168.1.0/24 to any port 8010 proto tcp`,
  or `sudo firewall-cmd --permanent --add-port=8010/tcp && sudo firewall-cmd --reload`.

The connection is plain HTTP, so prompts, answers and tokens can be read on the
network. Use a network you trust.

If this computer is **online** in the app but shows *no tasks*, the controller can't
reach port 8010 here; the app says why.

### When it doesn't connect

Every failure is one message with a code, a reason and the next step. The exit
code tells them apart in scripts:

| Exit code | Code | Meaning |
|---|---|---|
| 10 | `bad_address` | The controller's address isn't valid |
| 11 | `unknown_name` | No computer has that name |
| 12 | `refused` | Nothing listens there: Lycosa is closed, or the port is wrong |
| 13 | `no_answer` | Timeout: firewall, **Network** off, or a changed address |
| 14 | `no_route` | This computer isn't on that network |
| 15 | `tls` | The certificate isn't trusted, or the server isn't https |
| 16 | `not_lycosa` | Another program answers at that address |
| 17 | `proxy` | The proxy refused the connection |
| 18 | `dropped` | The connection was cut |
| 20 | `bad_key` | The key is wrong or revoked |
| 21 | `damaged_key` | The key lost characters while being copied |
| 22 | `wrong_key_type` | The key isn't a node key |
| 23 | `missing_key` | No key was given |
| 30 | `controller_error` | The controller answered with an error |
| 31 | `rejected` | The controller refused this computer's details |
| 40 | `removed` | The computer was removed in Lycosa |
| 50 | `port_taken` | Another program uses the agent's port |
| 51 | `bad_settings` | A setting or the saved file isn't valid |

`lycosa-agent run` ends only for reasons that trying again can't fix; for the
others it keeps trying.

## Configuration (env vars, `LYCOSA_` prefix)

Flags win over environment variables, which win over the saved settings.

| Variable | Default | Meaning |
|---|---|---|
| `LYCOSA_CONTROLLER_URL` | `http://localhost:8000` | Controller base URL |
| `LYCOSA_API_KEY` | — (required) | Node-role API key |
| `LYCOSA_NODE_NAME` | hostname | Display name for this node |
| `LYCOSA_HEARTBEAT_INTERVAL_SECONDS` | `15` | Initial heartbeat interval |
| `LYCOSA_EXEC_HOST` / `LYCOSA_EXEC_PORT` | `0.0.0.0` / `8010` | Execution API bind |
| `LYCOSA_ADVERTISE_URL` | the address that routes to the controller | URL the controller uses to reach this agent; also announced over mDNS |
| `LYCOSA_SETTINGS_FILE` | `~/.lycosa-agent/settings.json` | Where flags are saved; `none` turns saving off |
| `LYCOSA_DISCOVERY_ENABLED` | `true` | Announce this agent over mDNS for the dashboard LAN scan |
| `LYCOSA_OLLAMA_URL` | `OLLAMA_HOST`, else `http://localhost:11434` | Local Ollama instance |
| `LYCOSA_LOCAL_SERVERS` | `[]` | Other model programs: `[{"url": "http://localhost:9000/v1", "key": ""}]` |
| `LYCOSA_FIND_LOCAL_SERVERS` | `true` | Look for the model programs Lycosa knows |
| `LYCOSA_WORKSPACE_ROOTS` | `[]` | Folders Lycosa agents may read and change (JSON list) |
| `LYCOSA_AGENT_COMMANDS` | `false` | Let agents run terminal commands in those folders |
| `LYCOSA_MCP_FILE` | `~/.lycosa-agent/mcp.json` | Your MCP servers |
| `LYCOSA_CLAUDE_SUBSCRIPTION` | `false` | Run this machine's own Claude Code for its owner (see below) |
| `LYCOSA_CLAUDE_SUBSCRIPTION_OWNER` | — | The Lycosa user email this machine's Claude plan serves (required when enabled) |
| `LYCOSA_CLAUDE_BINARY` | `claude` | Claude Code executable. Without a path, the official installers' folders are searched too |
| `LYCOSA_CLAUDE_TIMEOUT_SECONDS` | `300` | Per-call limit; keep the controller's `LLM_REQUEST_TIMEOUT_SECONDS` at least this high |
| `LYCOSA_CLAUDE_MAX_CONCURRENCY` | `1` | Calls run at once (plans assume individual use) |

### Claude subscription runtime

With `LYCOSA_CLAUDE_SUBSCRIPTION=true` the agent runs the machine's own,
unmodified Claude Code for one Lycosa user, so they can use their Claude plan
in Lycosa. Sign in first with `claude auth login` on this machine; the agent
only reads `claude auth status` and never handles a Claude credential. Each
call runs `claude -p` in safe mode with no tools, no MCP servers and no
saved session, in an empty temporary directory, with `ANTHROPIC_API_KEY`
removed so the plan is used. A call that asks for an effort of `high` or more
has up to 580 seconds. The model list comes from Claude Code itself, without
sending it a prompt. The agent refuses requests for any other
Lycosa user. For the node that the desktop app runs itself, use the app's
switch instead: **Settings → This computer → Local node → Claude plan**.

## Run as a service (systemd)

Find the installed executable with `command -v lycosa-agent` (or use the full
path printed by the installer). In `packaging/lycosa-agent.service`, replace
`ExecStart=/usr/local/bin/lycosa-agent run` with that absolute path and set
`User=` to the account that installed the agent. If the path contains spaces,
quote the executable path. The pipx default is usually under that user's
`~/.local/bin`, not `/usr/local/bin`.

Copy the edited service to `/etc/systemd/system/`, put the env vars in
`/etc/lycosa/agent.env`, then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now lycosa-agent
```

## Development

```bash
cd agent
pip install -e ".[dev]"
pytest
ruff check . && ruff format --check .
```
# Capability and MCP follow-up

See [CAPABILITIES.md](CAPABILITIES.md) for the optional local MCP companion, authenticated grounded-answer endpoint, limits and tests. Existing running agents must restart to load this increment.
