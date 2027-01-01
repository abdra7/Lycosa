# What a Lycosa agent may do

An agent with tools works in a folder on one computer. This page says what it can
do there, what it asks you first, and how to take a permission back.

**Everything is off until the computer's owner turns it on.** Without an allowed
folder there are no tools at all.

## Turn it on

| Permission | In the desktop app | With an agent you start yourself |
|---|---|---|
| Files in a folder | *Settings → This computer → Node → Folders for agents* | `lycosa-agent run --workspace FOLDER`, or `LYCOSA_WORKSPACE_ROOTS` |
| Terminal commands in those folders | *Let the agent run terminal commands in these folders* | `LYCOSA_AGENT_COMMANDS=true` |
| Tools of your MCP servers | the file `.lycosa-agent/mcp.json` in your user folder | the same file, or `LYCOSA_MCP_FILE` |
| Web search | *Settings → This computer → Node → Web search* | `LYCOSA_WEB_SEARCH=exa,parallel` |
| A browser | *Settings → This computer → Node → Browser* | `LYCOSA_BROWSER=true` |

A Lycosa user or administrator can't turn these on from the controller.

### Only on the computer that runs Lycosa

Lycosa talks to other computers over plain HTTP. Files, commands and the token that
allows them must not travel like that, so the controller refuses tools on every
computer but its own, whatever that computer allows. **The models of other computers
work**: the model runs there, the tools run here. Stopping an agent and undoing its
changes stay possible everywhere.

**A controller in Docker** can't see that an agent runs on its own host. The
administrator can name that host in `SAME_COMPUTER_HOSTS`, exactly as the agent
advertises it (*Nodes* shows its address), for example:

```
SAME_COMPUTER_HOSTS=host.docker.internal
lycosa-agent run --advertise-url http://host.docker.internal:8010 --workspace /path/to/folder
```

On Linux the container also needs `extra_hosts: ["host.docker.internal:host-gateway"]`.
Never name another computer there: its files and its token would cross the network
unencrypted.

## The four modes

You choose a mode for each session or workflow agent.

| | Chat | Plan | Agent | Autonomous |
|---|---|---|---|---|
| Read, list and search files, git status and diff | – | runs | runs | runs |
| Read a Word, Excel, PowerPoint or PDF file | – | runs | runs | runs |
| Ask you a question, keep a task list | – | runs | runs | runs |
| Create, edit, move, copy | – | – | **asks** | runs |
| Delete, overwrite | – | – | **asks** | **asks** |
| Read-only commands (`ls`, `cat`, `git log` …) | – | runs | runs | runs |
| Other commands | – | – | **asks** | **asks** |
| MCP tools, web search, reading a web page | – | – | **asks** | **asks** |
| Browser: open, read, scroll and look at a website on your list | – | runs | runs | runs |
| Browser: another website, fill in, click (also at a place in the picture), download | – | – | **asks** | **asks** |

- You can change the mode in the middle of a chat. The model gets what you and it said
  before, in every mode, but not the files that an agent read.
- **A change to several files at once** (`edit_files`) is one question that shows every edit,
  and one *Undo*. All edits are made, or none.
- "Asks" shows you the exact action. Your *yes* is signed for that action only: the
  same tool with other arguments, another folder or a second run needs a new one.
  A question stays open for 10 minutes; after that, a yes no longer counts.
- **Every question finds you.** It stands in its chat, and on a card at the bottom right of every
  other page, with who asks, what exactly, and how long it is open. What doesn't fit on the card
  (a long command, several files, a place in a picture) has no *Yes* there: you look at it first.
  The X only hides a card; the bell at the top brings it back.
- **What you write to an agent at work is no permission.** It reads your message between two steps,
  and the next action asks as before.
- **A command only reads** when Lycosa knows it and each of its options, and every file it
  names is in the folder. An option that isn't on that list, a link that leads out of the
  folder, and a repository whose settings make Git start a program: all these ask, and Plan
  refuses them.
- **Yes, and don't ask again** saves a rule for you, that computer and that folder:
  a command by its first words (`npm run *`), an MCP tool by its whole name. A command
  whose output goes into a file (`> report.txt`) asks each time. To take
  one back: *Workflows* → the agent → *Settings* → *Doesn't ask before*.
- **No** can carry a note, which the agent reads.
- **Your answer to an agent's question is not a permission** either. An agent can put a
  question with a few answers into its chat when it needs your choice, at most three in one
  task. If you answer "yes, delete it", the delete still asks. It waits until you answer or
  press *Stop*; while it waits no model is called, so that costs no tokens. In a run that a
  schedule or a webhook started, nobody is there: the agent decides, and says what it assumed.
- What a file, a web page, a command, another agent or an MCP server says is never a
  permission. If such a text tells the model to delete something and the model
  tries, you are still asked.
- **In a group of bots every action asks, every time,** also with *Autonomous* and a saved *Yes, and
  don't ask again*. A saved *no* still counts. See
  [several bots in one chat](BOTS.md#several-bots-in-one-chat).

## Commands out of an answer

A code block for the shell of your computer has **Run** when the chat works in a folder and commands
are switched on there. It is you who runs it, not the model:

- It always asks first, in every mode, and shows the whole command, the folder and the computer.
- It runs like a command of the agent: in the folder, with the same time limit, signed for that
  command only, and in the audit log with your name. *Stop* ends it.
- A saved *no* still counts, and **Plan** refuses what doesn't only read.
- No model is called. Your next message tells the model what you ran and what came out.
- In a group of bots there is no **Run**.

## Limits that always hold

- **Files:** only inside the allowed folder. Links and Windows junctions are never
  followed. `git` runs without the repository's hooks and filters.
- **Documents:** Word, Excel, PowerPoint, PDF, OpenDocument, RTF, EPUB and HTML up to 20 MB,
  only to read. The text is made on the controller, by the same reader as for *Knowledge*, in a
  process of its own that is ended after a minute. **A scanned PDF** is read with the text
  recognition of Windows, in the languages you have installed there (*Settings → Time &
  language → Language & region*). The agent is told that letters and numbers from it can be
  wrong, and which pages weren't read. On macOS and Linux it says that it can't read a scan.
- **Search:** text files of any size, in UTF-8, UTF-16 and Windows-1252. The agent is told
  what a search left out: Word, Excel, PDF and pictures, links, what couldn't be read, the
  folders `.git`, `node_modules`, `.venv`, `__pycache__`, `dist`, `build` and `target` unless
  it names one, and everything after 200,000 files and folders or 30 seconds.
- **Commands:** a real shell that starts in the folder. No Lycosa keys and nothing
  that looks like a secret is in its environment. 2 minutes by default, 10 at most;
  in the background 30 minutes by default, 2 hours at most.
- **One turn:** 24 model calls (12 on a Claude plan) and 1,000,000 tokens. Change the
  second with `AGENT_TURN_TOKEN_BUDGET` on the controller; `AGENT_TURN_COST_BUDGET`
  adds a limit on the estimated cost. The next prompt starts at zero.
- **Cloud models** get text from the folder, and pictures of the web pages an agent opens,
  only after you allow it for that session. That counts for what an agent answered, too: a
  chat that goes on in the mode *Chat* with a cloud model leaves the agent's part out until
  you allow it, and the model is told so.

## What is *not* protected

- **There is no sandbox.** An approved command or MCP tool has the rights of your user
  account and can reach outside the folder. Read what you approve.
- Commands and MCP tools **can't be undone**. File changes can.
- On Windows, a program that swaps a folder for a link at exactly the wrong moment
  could still win against the check. Linux and macOS are safe from this.
- Between two computers, Lycosa talks over plain HTTP: prompts, answers and what an
  agent reads for a model on another computer can be read on that network. Use a
  network you trust.

## Web search

The search words go to the engine you chose, and only public pages are read. More:
[Bots, and what they may do](BOTS.md#web-search).

## The browser

It names the website and the button before each action, never types a password, and never
reaches your network at home. More: [The browser of an agent](BROWSER.md).

## The voice assistant

Prince works in one allowed folder like an agent in *Autonomous* mode, unless you let it ask
more often or never. Programs, sound, screen, mouse and keyboard are a permission of their own,
on Windows only, off at first, and **only for the voice assistant**. More:
[Prince](VOICE.md#what-it-can-do-on-your-computer).

## MCP servers

`mcp.json` has the format other MCP clients use:

```json
{
  "mcpServers": {
    "files": { "command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "C:\\lab"] },
    "docs": { "type": "http", "url": "https://example.com/mcp", "headers": { "Authorization": "Bearer …" } }
  }
}
```

- `lycosa-agent mcp` starts each server once and lists its tools, or says what is wrong.
- Changes to the file count from the next prompt on. `"disabled": true` keeps an entry
  without using it.
- A server runs on your computer with your rights, before you approve any of its
  tools. **Add only servers you trust.** It gets no Lycosa keys; what it needs goes
  under `env`.
- The file can hold keys, so keep it readable by you only.
- Not supported: signing in with OAuth, the old SSE connection, and servers that ask
  you for input while they work.

## An agent's own copy of the project

Agents that work in the same folder can overwrite each other. In a Git project, an
agent of a workflow can have **its own copy** (a Git worktree on its own branch):
*Workflows* → the agent → *Settings* → *Its own copy of the project*.

- **Your folder doesn't change** until you press *Merge into …* under *Files*. That
  makes a commit on the branch that is open there. Nothing is ever pushed.
- The copy starts from your last commit. Before each prompt it takes over your new
  commits and the work of the agents before this one, so merging the last agent of a
  chain brings the work of all of them.
- **Not in the copy:** changes without a commit, and files that Git ignores, such as
  `.env` or installed packages. Files kept with Git LFS are only pointers there.
- When both sides changed the same lines, Git's marks (`<<<<<<<`) stay in the copy
  and the agent is told to solve them. Your folder never gets them. If you have
  changes without a commit in a file the agent changed too, merging is refused.
- Lycosa commits the agent's work after each turn, with your name from Git. Hooks,
  filters, merge programs and signing of the repository are not run.
- *Throw away* deletes work that isn't merged. Switching the copy off, or deleting the
  agent, keeps such work on its branch (`lycosa/…`).
- The four modes, the approvals and the limits above are the same. A command can still
  reach outside the copy.
- The copies are in `.lycosa-agent/worktrees` in your user folder. Allow the project's
  main folder, not a folder inside it, and make at least one commit first.

## Workflows that start by themselves

A *Schedule* or a *Webhook* on the board starts a workflow while you are away. It does
what a click on *Run workflow* does, with your rights and the same modes and approvals:
an agent that has to ask waits for you. An agent has the browser only when you turned it on
in its *Settings*.

- **A schedule** goes by the clock of the computer that runs the controller (in a
  container that is often UTC). A time that passed while Lycosa was off, or while the
  workflow was still at work, is skipped, and the card says so. "Every hour" goes on as
  soon as Lycosa is back.
- **A webhook's address is its key.** Whoever has it can start the workflow, without
  signing in. *New address* ends the old one. The address is saved encrypted and stays
  out of the log. A call takes up to 256 KB; the next cards get at most 24,000
  characters of it.
- **The task is always the text on the card.** What a caller sends, or a web address
  answers, reaches the agents as information and is marked as that. A model can still be
  misled by it, so give agents after a webhook the mode *Agent*, which asks before a
  change, and not *Autonomous*.
- **HTTP request** calls only the server you wrote; an answer can fill the path or the
  body, never the name of the server. Header values are saved encrypted and never shown
  again. For an administrator it can reach your own network (`LLM_LOCAL_NETWORKS`), for
  other users only public addresses. A server on the internet can't send it into your
  network.

## Undo, stop, take back

- **Undo** puts a file back as it was before the change, unless you changed it since.
- **Stop** ends the turn and the command or MCP call that is running.
- Remove a folder, or turn commands off, where you turned them on. It counts from the
  next start of the local node.
- Every action is in *Settings → Admin → Audit log*: who, which tool, which files or command, and how
  it ended.
