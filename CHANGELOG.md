# Changelog

All notable changes to Lycosa are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project
adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.12.0] - 2027-01-02

**Talk to Lycosa, and a new look.** Prince, the spider in the left bar, hears you, answers aloud,
uses Lycosa for you and, when you allow it, your computer. Every page has a new design. No change of
the tables: your data stays as it is. (Sprint 26)

### Added

- **Prince, the voice assistant.** It opens pages, prepares bots and workflows, makes sessions,
  groups and collections, adds files to the knowledge base and writes to your bots. It asks aloud
  before it deletes, overwrites or runs a command, and Lycosa itself checks your *yes*, never the
  model. See [Prince](docs/VOICE.md).
- **It can use your computer,** on Windows and only after you turn it on: programs, websites, sound,
  music, the screen, mouse and keyboard. No other agent gets this.
- **Two ways to talk:** one model that hears and speaks itself (Google Gemini, also with a free key),
  or three parts of your choice: one that writes down what you say (Groq, OpenAI, Gemini), any model
  that can use tools, and a voice. The voices of Windows are free and work without the internet.
- ***Ctrl + Shift + Space*** starts and ends a talk in every program. ***"Hey Prince"*** starts one
  too; it is off at first, and Windows itself listens for it on your computer.
- **The GLM Coding Plan** of Z.ai as a plan under Providers, with its own key and a clear word about
  what Z.ai allows it for.
- **Ctrl + N** makes a new session of the CLI from every page.
- **One way to choose a model** in every chat: a list with a search, and how much the model thinks.
- **Run a workflow from the search** (*Ctrl + K*).
- **Prince presses the buttons of Lycosa** by their names, writes into boxes, opens the agents of a
  workflow, adds one and writes to it. What may change something waits for your yes.
- **Answer an agent by voice:** say *yes*, *no* or *always* to the card of an agent that waits. Only
  your own words count, never the model's.
- **A ring in the chats** shows how full the memory of the model is, and with a Claude plan how much
  of its limits is used.
- **An orange dot and a notice** when an agent waits for you on another page.

### Changed

- **A new design for the whole app,** dark and light: a narrow left bar, a search for everything at
  the top, lists beside the page, and Windows' own buttons for the window.
- **The CLI shows one session at a time.** Others go on working, and the list says which.
- **The steps of an agent are one line** in every chat, which opens with a click.
- **Workflows:** the board takes the whole window, cards fold to circles, and a bar below it shows
  the run on a line of time. A list shows all agents as a page.
- **Nodes:** the computers stand on an open canvas, which you can move and zoom.
- **Settings have their own pages:** Providers with plans first, Usage as bars, This computer with
  tabs, Appearance, Admin and About.

### Fixed

- What you typed and didn't send stays in every chat, also after Lycosa was closed (F-67).
- Lists of models no longer offer those that can't chat (F-66).
- A long command stays inside the card that asks for your yes (F-73).

## [0.11.0] - 2027-01-01

**Write while an agent works, send pictures, use commands, and update Lycosa from inside.** The
update adds tables for pasted texts, pictures, waiting messages and what a model remembers; all your
data stays. An older Lycosa can't open the data after it. (Sprint 25)

### Added

- **Updates in the app.** Lycosa says when a new version is there, gets it after your click, checks
  its signature and installs it. When agents work it waits for them. Versions before 0.11.0 don't
  have this, so install 0.11.0 once by hand. See [updates](docs/GUIDE.md#updates).
- **Write while it works,** in every chat: *Enter* sends your message when the answer is done,
  *Ctrl + Enter* tells an agent at work now. What waits can be changed or taken out.
- **Stash:** *Ctrl + S* puts a draft aside, for every chat.
- **Pictures in a message:** paste, drop or choose them, and draw on them before you send. With a
  model that can't see pictures Lycosa says so first.
- **Commands after `/`:** `/model`, `/new`, `/clear`, `/search`, `/routine`, `/attach`, and what the
  provider has (`/effort`, `/usage`).
- **Search in all your chats** with `/search`.
- **Clear what a model remembers,** in a chat, for one agent or for a whole workflow. You still see
  all of it. A limit in tokens can do it by itself.
- **The mode of a new agent** is chosen when you make it, and **one agent's model and mode can be
  copied to all others** of its workflow.
- **Every question finds you:** what waits for your yes stands on a card at the bottom right, on
  every page, with *Yes* and *No*. The bell at the top says how many wait.
- **Long pasted texts** become a small file at the place where you paste them, in every chat. A
  message can have 200,000 characters with them, before 10,000. Too long is said, and never cut.
- **Diagrams** in an answer are drawn (Mermaid), with a large view and saving as PNG or SVG.
- **Run** on a code block for your computer's shell, always with a question first.
- **Thinking and cost at the answer:** what the model thought, when its provider sends it, and its
  tokens and cost.
- **Code in colors,** with its language and a button that wraps long lines.

### Changed

- **Your own messages are formatted** like answers, and can be copied as you wrote them.
- **The box of the *CLI* page has more than one line.**
- A chat stays at its end when a diagram or code makes it longer, and no longer jumps there while you
  read further up.

### Removed

- The old *Chat* page, which no button opened any more. The controller's `/llm/chat` stays.

### Fixed

- **A page with a fault no longer leaves the whole window white.** It says so, and the other pages
  still work.
- **A list of addresses without a proxy (`NO_PROXY`) with `[::1]` in it stopped Lycosa** from
  reaching a computer, a model program or *Knowledge*. It is read now with and without the brackets.
- **Behind a proxy of Windows or macOS, *Knowledge* on this computer was looked for at the proxy.**
  Lycosa's own parts are always asked directly.
- When the proxy's address can't be read, `lycosa-agent` says so instead of ending with a long
  error text.

## [0.10.5] - 2026-12-31

**Several bots in one chat.** Your bots read the same messages and answer one after the other, and
nothing happens on your computer without your yes. The update adds four tables; all your data
stays. An older Lycosa can't open the data after it.

### Added

- **Group chats** on the *Bot* page. `@` asks one bot; without it the bots that fit answer, then the
  one that sums up, at most 3 answers to one message. In a group every action asks, every time,
  also of a bot in *Autonomous*. Answers about your folder don't go to the providers of the other
  bots unless you allow it in the group. See
  [several bots in one chat](docs/BOTS.md#several-bots-in-one-chat).
- **A bot in a group can plan a workflow,** with a schedule. You see all of it on a card, change the
  times, and nothing is created before your yes.
- **Bots that ask each other:** a switch in each group, off at first.

### Changed

- **The bot templates are a tab** on the *Bot* page, no longer a window.

### Security

- **A bot's or session's answer could pose as you.** An answer with lines such as `User: …`, for
  example out of a document, stood in the next prompt like your own message. It is quoted now.
- **In Workflows, an agent's answer could give orders to the next agent.** With `</answers>` in it, the
  rest was no longer marked as material. A question before a change was still asked; an agent in
  *Autonomous* changes files without one. Now no text can leave its place.

## [0.10.2] - 2026-12-31

**Agents that see.** An agent looks at a web page, clicks a place in it, and you see the same
pictures and its mouse. Windows users without Git for Windows should update: see *Security*.

### Added

- **An agent on the CLI page can use a model of your own computer,** such as one in Ollama,
  without an account or a route. *Settings* of the session → *Mode: Agent* → *Provider: Ollama
  (local)*, then the computer that runs the model. Workflows and bots could do this already.
- **An agent can look at a page in its browser,** not only read its text: at a map, a chart, or
  a button without a name. The model gets a picture of what the page's window shows, and
  you see it in the chat: big with a click, to copy or to save. It stays with its chat, on your
  computer, until you delete the chat. With a model in the cloud it goes to the provider, under
  the permission you give for files. The session's settings say under *Model* whether the chosen
  model can see pictures. See
  [the browser of an agent](docs/BROWSER.md#what-the-model-sees).
- **It can click a place in that picture, and scroll the page.** You are asked about the button
  that lies there, by its name, with the same rules as for every click. When it moved or
  something lies over it, nothing is clicked. For a place without a name, such as a point on a
  map, you see that part of the page with a ring on it, and are asked every time. Your own mouse
  never moves. For Claude, GPT-5.4 and later, and Gemini 3 and later. See
  [the browser of an agent](docs/BROWSER.md#clicking-a-place-in-the-picture).
- **Choose the browser that agents use:** Microsoft Edge, Google Chrome or Brave, of those that
  are installed. *Settings → This computer → Local node → Browser*.
- **You see the agent's mouse, with its name,** in the window of its browser and on the picture
  after a click.
- **Six pages that attack an agent,** to see how a model behaves on a page that tries to steer it.
  They are made on your computer, and nothing goes out. The audit log says how it went. See
  [pages that attack the agent](docs/BROWSER.md#pages-that-attack-the-agent).

### Fixed

- **Edge's own *Visual search* button** could lie on a picture that the agent had clicked. The
  agent's mouse now leaves the picture.
- **A page could wait many seconds in the agent's browser** for an address of the website that
  doesn't answer, and up to 3 more after each step.
- **A picture that a tool brought back reached only models in Ollama.** For all others, the
  Claude plan too, it was dropped without a word.

### Security

- **On Windows without Git Bash, an agent's PowerShell commands were judged by the rules of
  bash.** So `cat a.txt\;Remove-Item b.txt` counted as a command that only reads, and ran without
  a question, also in the mode *Plan*. It asks now, and *Plan* refuses it. Computers with Git
  for Windows were not affected.

## [0.10.1] - 2026-12-29

**A Settings menu, a Usage page and a new Knowledge page.** See what each of your models used
and what it cost, with the source of every number. The update adds four columns to the table
of your usage; all your data stays.

### Added

- **Usage page**, under *Settings → Usage*: the tokens of all your models for 7, 30 or 90 days,
  by provider, model and day, with a chart. Then the cost, and where it comes from: billed by
  the provider, your own price, the public price, in your plan, or no bill for a model on your
  own computer. **A cost that Lycosa doesn't know says "unknown"**, never $0.00.
- **Public prices of nine providers**, each from the provider's own page and with the day it
  was looked up. They show what your tokens would cost with a normal API key. They are never a
  bill, and never stop an agent. See [Usage and costs](docs/GUIDE.md#usage-and-costs).
- **A new Knowledge page.** Each collection is a card with its number of documents, and you can
  search your collections and change a description. The page says at once whether a collection
  is ready, empty or has documents that couldn't be read, and a question can show up to 20
  passages instead of 5.
- **Appearance** and **About** pages: dark or light, the version, the license and the links.

### Changed

- **Settings at the bottom of the left menu** opens a panel with *Usage*, *Appearance*, *About*,
  *Providers*, *Admin* and *This computer*. The last three were in the left menu before. The
  pages themselves are the same. Esc or a click beside the panel closes it, and the keyboard
  works in it.
- Input from a provider's cache and reasoning are kept with your usage from now on.

### Fixed

- **Your usage missed some requests**: a plain answer of a model on your own computer, a
  request that you stopped, and one of an agent that failed at the provider. Each request is
  counted once now.
- When PostgreSQL or Qdrant is off, Lycosa says which of the two can't be reached (status 503)
  instead of "Internal server error" (#9).

### Security

- Updated parts with known weaknesses. In the app: `tokio` and `cookie`. In the tools that
  build it: `vite`, `cross-spawn` and `minimatch`, with `eslint`. In the optional provider
  adapters: `litellm`.
- [SECURITY.md](SECURITY.md) says what a document in *Knowledge* can do to a model and what it
  can't (#8).

## [0.10.0] - 2026-12-29

**Better tools for agents.** An agent can use websites in a browser of its own, read Word,
Excel, PowerPoint and PDF files, ask you a question and show its task list. Its search finds
what it missed before, and long chats need far fewer tokens. No change of the database.

### Added

- **An agent can change several files as one change** (`edit_files`): one question that shows
  every edit, one *Undo*, and all edits or none. `edit_file` can change every place at once.
- An agent reads a part of a file by its lines, also of a file larger than 1 MB, and gets the
  lines around what it searched for. When a text to change isn't found, it is shown the most
  similar place instead of guessing.
- **A browser for agents and bots**, in the Edge or Chrome of your computer. Off until you turn
  it on under *This computer → Local node → Browser*; an agent of a workflow has it only when
  you turn it on for that agent. Websites on your list are read without a question. Every other
  website, every click, text and download asks, with the website and the button in words. It
  never types a password and never reaches your network at home. See
  [docs/BROWSER.md](docs/BROWSER.md). The installer is larger because of it.
- **An agent reads Word, Excel, PowerPoint and PDF files** in its folder, also OpenDocument, RTF,
  EPUB and HTML, and names the file its answer is from. It only reads them. On Windows it reads
  **scanned PDFs** too, with the text recognition that Windows brings; *Knowledge* does the same
  now. Pages that couldn't be read are named.
- **An agent can ask you a question** in its chat, with a few answers to choose from and a field
  for your own words. It waits until you answer or press *Stop*, and uses no tokens meanwhile.
  Your answer is never a permission: what asks before, still asks.
- **An agent shows its task list** above its chat during longer work, with what is done and what
  it works on. You can fold it to one line.

### Fixed

- **An agent said "it isn't there" of a text that was.** Its search left out files over 1 MB,
  files that aren't UTF-8 (Notepad and Excel write such files) and everything behind the first
  5,000 files, and didn't say so. It searches them now, and names what it left out.
- An agent asked for a yes to a change that then couldn't run, because the model had written it
  wrongly. The model corrects it first now, and small mistakes are put right.
- A Python program that an agent started in the background showed nothing until its end.
- With quick answers to an agent's questions, a *Yes* could be refused with "Rate limit
  exceeded", because the page itself had asked too often. What you do is sent again now, and
  the page asks less often while an agent waits for you.
- **An agent used far too many tokens in a long chat.** Every step sent every page and file of
  the whole chat again. Long results of earlier work go short now; the model can ask for one of
  them again, and the timeline keeps everything. With a Claude plan or an Anthropic key, what a
  step repeats is read from Anthropic's cache, for a small part of the price.
- Gemini 3 refused to go on with an agent's chat that another model had begun.
- An agent of a workflow with tools but without a job didn't know its own name.
- After *Stop*, an agent could do the stopped task again when it was asked for something else.
- After *Stop*, an agent sometimes didn't do the same task when you sent it again: it only said
  that it waits.
- An agent couldn't list a folder with a file named `nul`, which a command can leave there. One
  such name hid the whole folder.
- "Create a folder" for a folder that was there already copied everything in it first, and so
  failed after 90 seconds in a large one. It says at once now that the folder is there.
- **A very long chat of an agent stopped showing anything new** after 500 entries, also its
  questions, so it could wait for a *yes* that nobody was asked for.
- In a Word file, all tables came after all of the text, so a table was read under the wrong
  heading. This counts for *Knowledge* too, for files you add from now on.
- An agent couldn't read or change a text file in UTF-16 or Windows-1252. The file keeps its
  encoding.

## [0.9.1] - 2026-12-27

**Repairs from a test of the whole app.** Among them three critical ones: commands that ran
without a question, *Undo* that took your own work with it, and an approval that counted twice.
No change of the database.

### Added

- **Stop for a plain answer**, on the CLI page, in a bot's chat and beside an agent of a
  workflow. The model stops too, also on another computer of yours once its agent is up to
  date. *Stop* for a whole workflow or bot still lets a plain answer come to its end.

### Changed

- This computer's own Lycosa keeps you signed in until you sign out, after a sign-in with one
  click. Before, the sign-in page came after an hour, in the middle of your work. Accounts
  whose password you type, and controllers elsewhere, stay as they were.
- The timeline of an agent says "web search", what was searched and which engine answered,
  instead of the tool's internal name and JSON.
- A session's settings start with a free model when the account has one, as Chat does.
- An agent asks before some commands that ran by themselves until now: one with an option
  that Lycosa doesn't know, and one whose output goes into a file, also when you had said
  "don't ask again" for the command.
- **A chat that changes between Chat and Plan, Agent or Autonomous is one conversation.** The
  model gets what was said in the other mode, but not the files that an agent read. A cloud
  model gets an agent's part only when you allowed it to have content of the folder.
- When no model is chosen, Lycosa leaves out one that doesn't fit the computer's memory, if
  another one fits.

### Fixed

- **An agent could run some commands without asking, even in Plan**, that read outside its
  folder (`cd && cat .ssh/id_rsa`), wrote over a file (`uniq a.txt b.txt`), started a program
  or threw away Git's history of a branch. Links that lead out of the folder and repositories
  that make Git start a program are found too, and ask. In PowerShell more was open, because
  its commands were read as if they were for Bash.
- **Undo took your own work with it**: when you had gone on writing in a file that an agent
  changed, Undo put the old text back over both. It now keeps the file and says so.
- A long chat with an agent stopped working after some 50 messages: "The provider rejected
  the request parameters". It goes on now, also in a chat where that had happened.
- With 8 plain answers or 15 agents on their way at the same time, nothing in Lycosa answered
  any more, and other work failed with "Internal server error".
- An agent could not change two lines at once in a file with Windows line ends (Notepad,
  Excel, Git): "old_text was not found".
- "The agent stopped unexpectedly" after a command that printed a Word, Excel, picture or
  UTF-16 file.
- An approval could look as if it had failed ("the request timed out") and still count, so the
  action ran twice after a second click. The cause: an agent that waited for its model held up
  the approvals and turns of all other agents, for up to minutes.
- An action that you had approved could still run after *Stop*.
- *Stop* for a workflow left an agent working that was just being started.
- With two or more agents at work, the CLI page asked so often that Lycosa's own limit of
  requests stopped it for a while. The agents now share one request a second.
- Choosing a color of your own for a bot or a card saved it at every movement of the hand, up
  to 30 times in 3 seconds. It is saved once, when the hand rests.
- After a *Stop* during an approval, some providers refused the next message of that chat.
- The controller's check for addresses at home took a few rare IPv6 addresses for public.
- A long command, path or address stuck out of the frame of an agent's question, on the CLI
  page and in the chat of a bot. It wraps now, also on the button *Yes, and don't ask again*.
- The checks for addresses at home no longer depend on the version of Python: older ones took
  a few special addresses for public.
- The README promised more than one user. There is one, the administrator.

## [0.9.0] - 2026-12-26

**Bots, and a web search that needs no key.** Make an assistant once, with its own
instructions, model and permissions, and talk to it in as many chats as you like. Bots and
agents can search the web from your own computer, and ask you before each search.

### Added

- **Bots** (ADR-070): a new page, *Bot*, for assistants that you make once and talk to in
  many chats. A bot has a name, instructions, a model, an icon and a color, and starts
  without any tool. Make one from nothing or from five templates; start, stop, copy and
  delete it. With a folder it works like an agent: the same modes, questions and Undo.
  Bots are personal. [What a bot may do](docs/BOTS.md).
- **Web search for bots and agents** (ADR-071), off until you turn it on under *This
  computer → Local node → Web search*. Every search and every page asks first. Exa and
  Parallel need no key; your own SearXNG is a choice.
  Pages on this computer and in your network are never read.

### Changed

- The database gets one new table, `bots` (migration 0024). Nothing that was there changes.
- *This computer*: Data stands under Network, so the left side of the page isn't empty beside
  the long *Local node* card.
- A new README with pictures of each part and a 52-second film. The detailed text moved to
  the new [user guide](docs/GUIDE.md).

### Fixed

- The list of an agent's changed files could miss a file, when the agent changed it in the
  same second as its copy was made and the text kept its length. Saving and merging had it.
- The first start of the desktop app could end with "PostgreSQL did not start: … Permission
  denied", when the port that Lycosa had chosen was taken or refused meanwhile. It now
  tries other ports, and says what to do when all are refused.

## [0.8.0] - 2026-12-25

**Your other computers, with the models they already have.** Install the agent on any
computer, connect it in two lines, and use its local models, whatever program runs
them, also for the agents of a workflow. It says exactly why something doesn't connect.

### Added

- **Tools of your own MCP servers** for agents (ADR-059): list the servers in
  `~/.lycosa-agent/mcp.json`; every call asks first and is signed for exactly that
  call. `lycosa-agent mcp` checks them. Both the 2026-07-28 protocol and the older
  ones, as a program or at an address.
- **A limit for each agent turn** (ADR-060): 1,000,000 tokens by default
  (`AGENT_TURN_TOKEN_BUDGET`), and an estimated cost if you want one
  (`AGENT_TURN_COST_BUDGET`).
- **Local models without tool calls work better as agents:** where the provider can
  hold an answer to a form (Ollama, vLLM), the model can't miss it any more.
- Agents read several files side by side.
- **Workflows:** a run waits when a model has too many requests, says until when, and
  offers *Run again from here*. Give the waiting agent another model and it goes on at
  once. The side panel shows what changed in each file and takes back a "don't ask
  again" answer.
- **An agent's own copy of a Git project** (ADR-061): agents of a workflow no longer
  overwrite each other. Each one can work in a Git worktree on its own branch, gets
  the work of the agents before it, and changes your folder only when you press
  *Merge*. Conflicts stay in the copy, for the agent to solve.
- **Four blocks for workflows** (ADR-062), next to the agents on the board. *If* looks at
  an answer and goes one of two ways. *HTTP request* calls a web address and gives its
  answer to the next card. *Schedule* starts the workflow at the times you choose.
  *Webhook* starts it when another app calls its address. One button, *Add block*,
  adds agents and blocks.
- **Every local model program, not only Ollama** (ADR-063): LM Studio, llama.cpp, vLLM,
  SGLang, LocalAI and Jan are found by themselves on each computer, and any other
  program that speaks the OpenAI API by its address (`--local-server`, with its key if
  it asks for one). Several run side by side; one that is closed doesn't hide the
  models of another. LiteLLM and ClawRouter can send prompts to other companies, so
  they wait for your yes and never count as local.
- A new model, or a program started later, shows up without a restart or *Rescan*.
- `lycosa-agent models` lists what Lycosa can use on a computer.
- **You see what each computer's models can do and what fits** (ADR-064): the page of a
  computer lists them by program, with a default you choose. Where a program tells only
  a name, you say what the model can do. A computer without a model gets advice for its
  hardware and for the program it has.
- **The owner of a computer limits what Lycosa may use there:** `lycosa-agent run
  --only-model NAME` and `--only-program NAME`. The agent refuses everything else.
- **Workflow agents can use the model of any of your computers** (ADR-065), with the
  files and tools on the computer that runs Lycosa.
- **Tokens of every local model** (ADR-066). Where a program gives no count, Lycosa
  estimates it from the text, in any script, and marks it with ≈. An estimate never
  becomes a cost. A session also says how many turns have no count.
- **Adding a computer:** *Add node* offers to turn on *Network* before it makes a key,
  never shows an address that others can't reach, and gives one command that the agent
  remembers. On Windows, one button allows Lycosa in the firewall, for its own port and
  the local network only.
- **The agent installers fit the controller:** they set up their own version, another one
  (`LYCOSA_AGENT_VERSION`) or a local file (`LYCOSA_AGENT_FILE`). Every release holds the
  agent package with its checksum.
- **A computer that is online but gets no tasks says why**, in the list and on its page,
  which also shows the version of its agent.
- **Your Claude plan on this computer, with one button** (ADR-068): *Connect your Claude
  plan* → *Use this computer*. Lycosa's node then runs the Claude Code that you installed
  and signed in to, for your Lycosa user only. *This computer* turns it off again. The
  window also helps when Claude Code isn't installed or not signed in.
- **The models of your plan, by their real names, and how much they think** (ADR-069).
  The Claude plan lists what your own Claude Code offers, then the earlier versions, and
  says which model can need usage credits. *Effort* in a session's settings goes from
  *Low* to *Max*, with the levels of the chosen model. It works for the Claude plan, a
  ChatGPT plan, OpenCode Go and Z.ai. Alibaba and Command Code don't document one for
  their plans. With *High* or more, an answer has up to 10 minutes.
- A short tour of the app at the top of the README.
- Guides: what an agent may do, which models work, and how to back up, update and go
  back.
- **Answers are formatted** in CLI sessions, Chat and Workflows: bold text, headings,
  lists, tables and formulas instead of their marks (`**`, `##`, `\[`). Code, and text
  that is meant to be copied, stays as written and has a *Copy* button. Pictures in an
  answer are not loaded, and a link shows its address.

### Changed

- **The Chat icon is hidden** until something new takes its place. A CLI session in *Chat*
  mode does the same.

### Security

- **Agents use files and commands only on the computer that runs Lycosa** (ADR-067).
  Between two computers they would travel over plain HTTP, together with the token that
  allows them. Until that is encrypted, the controller refuses them on every other
  computer. Its models still work, and stopping or undoing earlier work does too. With a
  controller in Docker, name the host in `SAME_COMPUTER_HOSTS`.
- **LiteLLM and ClawRouter accounts no longer count as local**, because they hand prompts
  on to other servers: they aren't used for a private request, and an agent asks first.

### Fixed

- **Sign in with ChatGPT never reached OpenAI's sign-in page** (ADR-068). OpenAI refused
  the form of the ID that Lycosa sent for the computer, and the browser showed a short
  error text instead.
- **The Claude plan could not be turned on in the app:** its own node started without the
  two settings for it, so *Connect your Claude plan* never found a computer. Claude Code is
  now also found when its folder isn't in the app's `PATH`.
- **A ChatGPT plan** isn't sent a token limit or a temperature, which OpenAI refuses for a
  plan. Lycosa asks the plan for its models before it says "connected". A plan that
  isn't allowed, a used-up limit and a refused sign-in now have their own messages. A
  short failure while the sign-in is renewed no longer switches the account off.
- *Cancel* did nothing while a browser sign-in was waiting. It now ends it at once.
- A computer sometimes needed several tries to join, because the agent sent its request
  on a connection that the controller was just closing.
- The agent reported 0 tokens for a chat whose program gave no count.
- An open *Nodes* page asked for every computer's recommendations again at each
  heartbeat. It now does when a computer sends its hardware or models again.
- **Some local models never saw the tools they were given.** The chat template of a model
  can leave them out, and its server says nothing. Lycosa now sees it in the size of the
  prompt and gives the tools as text instead.
- A small model that writes `"True"` for a yes/no value, leaves an optional value empty,
  writes a tool call as its answer, or repeats the tool's name inside the call is
  understood. You approve what will really run.
- **A local model could do only one approved action.** Ollama gives its tool calls no
  names, and Lycosa refused the second one with "this approval was already used". The
  same could happen with other servers in a second session.
- **OpenCode's free models** said only "rate-limited". OpenCode gives them only to its
  own app; Lycosa now says so and doesn't list them. Its paid models work.
- Long folder paths and model names ran out of the Workflows panel.
- A task that failed on its only computer said "all 1 attempt(s) failed; last: node …".
  It now says only what went wrong.
- After an agent had used up its steps, every later prompt in that session failed at
  once.
- Chat could start with a paid model of an account. It now starts with your default
  route, or with a free model.
- On Linux and macOS, a folder swapped for a link while it was being listed could show
  file names from outside the allowed folder.
- `search_files` refused the argument `glob`, which models like to use.
- Arabic text in Chat and in the Workflows panel starts at the right.

## [0.7.0] - 2026-12-22

**48 providers, keys you can fix where they fail, and a knowledge base that
reads your documents and finds the right passage in any language.** Agent
turns also survive a controller restart, and local models show their tokens.

### Added

- **Every OpenAI-compatible provider Hermes Agent supports** (Sprint 17
  Phase D, ADR-051). The provider list is now data
  (`backend/config/llm_providers.yml`, validated at startup) and grows from
  17 to **48** providers:
  - **Cloud:** Fireworks AI, NovitaAI, Vercel AI Gateway, Z.ai (GLM, global
    or China), Kimi / Moonshot (global or China), Arcee AI, GMI Cloud,
    Nebius Token Factory, MiniMax China, Kilo Code Gateway, Xiaomi MiMo,
    Tencent TokenHub, Hugging Face Inference Providers, NVIDIA Build (NIM),
    Ollama Cloud, StepFun (global or China), Meta Model API, DeepInfra,
    Together AI, Groq and Cerebras.
  - **Subscription plans:** Z.ai GLM Coding Plan, Alibaba Cloud Coding Plan
    and Token Plan (personal only, as Alibaba's terms require), Command Code.
  - **On your network:** SGLang, llama.cpp `llama-server`, LiteLLM proxy,
    LocalAI, Jan and ClawRouter.
  - Every base URL was checked against the provider's own docs; each entry
    records where and when. Streaming, tools and the rest stay **unknown**
    until verified, so nothing is shown as supported on faith.
  - **Providers screen:** search, three groups (Cloud / On your network /
    Subscription plans), **Get a key** and **Docs** links (opened only
    through a new provider-page allowlist in the desktop app), and a warning
    where a free tier may train on your prompts (Gemini, OpenRouter,
    OpenCode Zen).
  - Regional endpoints are a choice of the documented URLs only; a look-alike
    host is refused.

- **Billing and sign-in labels** on every provider and account (Sprint 17
  Phase E, ADR-053): "API key, billed by the provider", "Plan key (your
  subscription)", "Plan sign-in (your subscription)", "Runs on your
  computer" (or "on your network"), plus "Free, may train on your data"
  where a free tier does.
- **Update key.** When the provider rejects a key (or the controller can't
  read it), Chat, the CLI (chat turns and agent turns) and Providers show a
  typed error naming the account and an **Update key** button. The new key
  replaces the old one in place and is checked straight away. Chat and a
  CLI session's settings show the same when a wrong key already stops the
  model list from loading, and Chat no longer starts on such an account.
  Providers marks it in red ("The provider rejected this key"); shared
  accounts tell operators to ask an admin, and sign-in plans say to sign in
  again.

- **Every common document type in Knowledge.** Besides PDF, Word (.docx),
  CSV, JSON, Markdown and plain text, the knowledge base now reads Excel
  (.xlsx, .xlsm, one record per row with the header as labels), PowerPoint
  (.pptx, slide text and speaker notes), OpenDocument (.odt, .ods, .odp),
  EPUB books, HTML pages, RTF and TSV, plus UTF-16 text (Windows Notepad's
  "Unicode"). Old binary .doc/.xls/.ppt files get a clear "save it as
  .docx/.xlsx/.pptx" message. **Upload documents** picks several files at
  once, filters to the supported types and reports each file.

### Changed

- **README** brought up to date for Sprint 17 (the agent in CLI sessions,
  terminal commands, hardware detection, best models, the provider catalog)
  and a new **docs/ARCHITECTURE.md**.

### Fixed

- **Keyword search finds the right passage, in any language** (ADR-055).
  Search only knew the letters a-z, so an Arabic document (or any text in
  another script) was never found. It now compares words in every script
  (with or without accents and Arabic vowel marks, "المكتبة" and "مكتبة"
  alike, ٢٠٢٦ and 2026), leaves common words out of the ranking ("Who owns
  the Vega telescope?" is decided by *Vega* and *telescope*), and looks at
  the file's name, so "What does hello.md say?" opens hello.md. Existing
  collections are re-indexed by themselves when the controller starts;
  nothing has to be uploaded again.
- **A CLI chat with a knowledge collection is a conversation.** The model is
  told to answer from the passages and name the file, and to say so when
  they don't cover the question, instead of replying "I cannot answer this
  based on the retrieved knowledge" to every follow-up or thank-you. Tasks
  and workflows keep the strict wording.
- **Upload results stay until you dismiss them.** After a big upload the
  messages for the first files were gone before they could be read, so a
  file that was missing or too big went unnoticed.
- **Testing a wrong key says the key is wrong.** The result used to open with
  "Account connected" and "not available through this subscription".
- **The file and folder pickers belong to the Lycosa window.** One click on
  the app used to hide the picker behind it while the button kept spinning.
- Session names are no longer squeezed out of narrow CLI cards by the mode
  chip, and Windows folders are shown without the `\\?\` prefix.
- **Token counts for local models.** A CLI session on a computer's own model
  (Ollama through the node) now shows the tokens Ollama reported (the node
  used to drop them), and streamed chats on LM Studio, llama.cpp
  (`llama-server`), SGLang and the LiteLLM proxy ask for usage as their docs
  describe. Counts always come from the runtime; nothing is estimated.
- **Knowledge in CLI sessions works as set.** Choosing a collection now
  searches it with each prompt (before, it was ignored unless a fixed
  knowledge query was also typed, so the model answered without the
  documents). A session with no knowledge is no longer turned into a
  grounded search because a prompt says "search" or "docs" (that is what
  returned "I cannot answer this based on the retrieved knowledge"). Plan,
  Agent and Autonomous turns now get the excerpts too, and the timeline
  shows which files were used. The collection is picked from a list, and a
  wrong name says so.
- **Deleting an account always removes its key from the OS keychain.** A
  keychain that refuses the delete now stops it ("nothing was changed")
  instead of leaving the key behind, and switching the credential store from
  the keychain to the database removes the old keychain entry.
- **A controller restart no longer leaves a CLI agent stuck in "running"**
  (ADR-052). Agent turns now hold the same lease as tasks and workflow runs:
  the worker running a turn renews it every 15 s, and the leader fails
  turns whose lease lapsed (about 2¼ minutes after a crash), with an error
  in the timeline and an `agent.session.reaped` audit entry. Migration
  `0018`.

## [0.6.0] - 2026-12-19

### Added

- **Smart hardware detection** (Sprint 17 Phase B). Each computer's
  **Hardware** card now lists every device, whatever the vendor:
  - **GPUs:** NVIDIA, AMD, Intel, Apple and unknown cards, each with its
    memory, the backend Ollama would use (CUDA, ROCm, Metal or Vulkan) and
    a chip saying how sure Lycosa is: **Detected**, **Estimated**,
    **Unknown** or **Set by you**. Old or unsupported GPUs are shown with
    the reason.
  - **Unified memory:** Apple Silicon, AMD APUs and integrated GPUs are
    estimated from shared RAM; large carve-outs (e.g. Strix Halo) count as
    GPU memory. Memory from different vendors is never added together.
  - **Also:** CPU SIMD level, sockets and NUMA; available RAM and container
    or WSL limits; NPUs (listed, not used by current runtimes); free space
    where Ollama keeps models; what Ollama actually has loaded.
  - **Refresh** probes the computer again; **Edit** corrects a device's
    memory or RAM, or adds a GPU Lycosa missed.
  - **API:** `GET /api/v1/nodes/{id}/hardware`, `POST …/hardware/refresh`,
    `PUT …/hardware/overrides`. Migration `0017`. The agent sends an
    additive `hardware_profile.v2`; older controllers ignore it.
- **Best models for this computer** (Sprint 17 Phase C). A new card on each
  computer recommends models that fit it:
  - **Catalog:** 32 current models from 1B to 70B (Gemma 4, Qwen3.5/3.6,
    Ministral 3, gpt-oss, Devstral Small 2, DeepSeek-R1, Llama 3.x and
    more), each with Ollama sizes per quantization, sources and a check
    date.
  - **Estimate:** weights + KV cache + runtime, for the context you pick.
    Each model says **Fits on the GPU**, **Partly on the GPU**, **CPU only**
    or **Doesn't fit**, with a memory range, a speed class and why.
  - **Top pick** per use case (chat, coding, vision, reasoning); **Show
    all** explains why a model doesn't fit.
  - **Get it** opens the model's official Ollama page (or the publisher's
    own Hugging Face file, pinned to a commit). Lycosa still never downloads
    models; **Rescan** picks up what you installed.
  - **API:** `GET /api/v1/nodes/{id}/recommendations?use_case=&context=`.
    The old `/llm-recommendations` endpoint is unchanged.

- **Terminal commands for the agent, like Claude Code** (ADR-049).
  - **Turn it on:** under **This computer**, next to the workspace folders.
    It's off by default and needs at least one allowed folder.
  - **How commands run:** in a real shell (Git Bash on Windows, PowerShell
    if Git Bash is missing), so pipes, `&&` and redirects work.
    - The working directory carries over between commands but can't leave
      the workspace.
    - Timeout: 2 min by default, 10 min max.
    - Servers and long jobs can run in the background; the CLI card lists
      them with **Stop**.
  - **Permissions:** read-only commands (`ls`, `cat`, `pwd`, `git status`,
    `grep`, `find`…) run directly. Everything else asks: **Yes**, **Yes, and
    don't ask again for `npm run *`**, or **No…** with a note telling the
    agent what to do instead.
    - Commands joined with `&&`, `|` or `;` run without asking only if every
      part is allowed.
    - Plan mode runs read-only commands only.
  - **Safety:** commands get no Lycosa tokens or API keys. Stop kills a
    running command and everything it started. Every command is in the
    audit log.
  - **Not a sandbox:** an approved command runs with your account's
    permissions and can't be undone. The approval card says so.
  - **API:** `/api/v1/agent/sessions/{id}/commands`, `…/rules`, and
    `remember`/`feedback` on approvals. Migration `0016`.

- **The file agent, inside your CLI sessions** (ADR-047, Sprint 17 §13). A
  model can now work in a folder you allow, through real tools that run on
  that computer. There is no separate Agent screen: each CLI session has a
  mode.
  - **Setup:** in a CLI session's settings, pick an account or an LLM route,
    a mode, the computer and one of its allowed folders. The legacy
    provider/node option stays Chat-only.
  - **Modes:** **Chat** (no tools, as before), **Plan** (read-only),
    **Agent** (every change asks), **Autonomous** (changes run; deletes and
    overwrites still ask).
  - **What you see:** every step appears in the session's card as it
    happens. Approve or reject actions, **Stop** the agent, or **Undo** a
    change from its checkpoint.
  - **Every connected model works**, including your **Claude plan**:
    - native tool calling where the provider has it;
    - otherwise **JSON tool calls in the prompt**, each checked strictly
      before anything runs, with at most 2 repair attempts. Claude Code's
      own tools stay off.
    - A model that fails the format twice in a session drops to Chat mode.
    - A Claude plan prompt takes at most 12 steps (each step is one Claude
      Code run on your plan).
  - **Cloud models:** these ask for your consent before any workspace content
    can reach them.
  - **Allowed folders:** on **This computer**, add them with the OS folder
    picker (the local node only works inside them).
  - API: `/api/v1/cli/sessions/{id}/agent/messages`, plus
    `/api/v1/agent/sessions/{id}` for events, approvals, stop and undo.
    Migrations `0014` and `0015`.

- **Sign in with ChatGPT.** You can now use your own ChatGPT Plus/Pro plan in
  Lycosa. It uses OpenAI's official sign-in for open-source apps: a browser
  sign-in that redirects back to this computer (loopback), with PKCE and the
  ID token verified against OpenAI's published signing keys.
  - The controller stores the tokens encrypted, refreshes them, and revokes
    them when you remove the account.
  - Plan accounts are personal and are never shared with other users.
  - Calls go through a new OpenAI Responses API adapter.
  - The token refresh request is not fully documented and still needs
    checking with a live account (ADR-045).
- **Workspace tools in the Local Agent** (ADR-046), the first part of the file
  agent. They work only in folders the computer's owner allows
  (`LYCOSA_WORKSPACE_ROOTS`, off by default).
  - **Tools:** read, list, search, create, edit, move, copy and delete files
    and folders, plus read-only `git status` and `git diff`.
  - **Safety:** paths are confined to the folder (links never followed).
    Deletes and overwrites need a single-use approval signed by the controller.
    Every change is checkpointed and can be rolled back.
  - **Not yet:** running commands. The agent loop and the desktop approval
    screens come next.
- **OpenCode Zen, OpenCode Go and MiniMax** providers, at the endpoints their
  official docs give. MiniMax takes an API key or an M Plan key.

### Changed

- **Lycosa no longer installs models.** Node model recommendations now link
  to each model's official download page (the Ollama library page), opened in
  your browser through an allowlist of official sites. A **Get Ollama** link
  appears when the runtime is missing, and **Rescan models**
  (`POST /api/v1/nodes/{id}/models/rescan`) picks up what you installed. The
  old one-click install (`POST /api/v1/nodes/{id}/models`) answers `410 Gone`
  unless `NODE_MODEL_INSTALL_ENABLED=true`, and the agent no longer pulls a
  model on first start unless `LYCOSA_AUTO_PULL_MODEL=true` (ADR-044).
- **OpenRouter accepts any model.** The legacy OpenRouter route was pinned to
  one free test model (Nemotron) with a zero-price cap. It now takes any
  OpenRouter model id, or `openrouter/auto` when none is chosen, billed to
  your own OpenRouter account. The provider is labelled "OpenRouter (any
  model)", and the workflow template uses `openrouter/auto` (ADR-044).

### Fixed

- `test_private_requests_never_reach_a_cloud_provider` no longer depends on
  real DNS, so the backend suite passes offline and in sandboxes.

- Enlarged the visible desktop icon by removing excess transparent padding
  before generating native icon sizes. The existing spider artwork now fills
  the taskbar, Task Manager and window icon area like other desktop apps.

## [0.5.1] - 2026-11-08

### Added

- **CLI workspaces and sessions** replace the Tasks screen, with saved
  conversations, per-session provider/model settings, node selection,
  concurrent execution, and archive/restore controls. Session history is
  isolated to its owner and stored by the controller.

### Fixed

- A single session fills the workspace; additional sessions automatically
  share the available space. Long transcripts scroll inside their session.
- Node dropdowns use readable colors in both light and dark themes.
- The native title bar follows the selected app theme. On Windows 11, its
  caption, text and border colors match the interface.
- Bundled Python source refreshes invalidate stale bytecode, preventing
  missing workspace/session endpoints. Runtime metadata now replaces the
  previous backend version and verifies the exact version before packaging.
- Agent installation and node setup work across Windows, macOS and Linux;
  explicitly selected nodes are honored when executing a session.

### Changed

- Updated the desktop, installer and repository branding with the supplied
  Lycosa spider artwork; removed the redundant logo from the app header.

### Upgrading

- Download the **0.5.1 installer for your operating system** from the release
  assets, close Lycosa, and install it over the existing app. User data is
  retained and the bundled controller applies the new database migration
  when it starts. Existing installations do not update automatically.
- If using a remote controller, update it to 0.5.1 as well to enable the new
  workspace/session APIs.

### Removed

- **The Flutter dashboard (`dashboard/`)** is gone from the repository,
  together with its CI job ("Dashboard analyze + test") and its Dependabot
  entry (ADR-039). The Tauri app in `desktop-tauri/` is the only desktop
  app; v0.5.0 already shipped only Tauri installers, so nothing changes for
  users. The Flutter app remains in git history and in the v0.1.0–v0.4.0
  releases.

## [0.5.0] - 2026-10-21

Sprint 15: the desktop app moves from Flutter to **Tauri 2 + React +
TypeScript** and becomes standalone (ADR-037). Install it and choose *Run
Lycosa on this computer*: the app starts its own bundled PostgreSQL, Qdrant
and Lycosa API, signs you in and supervises them. No Python, Node, Docker or
terminal needed. It still connects to any existing controller, such as the
Docker install.

This release also ships Sprints 13 and 14, which were merged after v0.4.0.

Sprint 13: a universal, provider-independent LLM layer with user-owned provider
accounts (ADR-031). Additive: legacy provider routes, task and workflow
contracts, and stored data are unchanged.

Sprint 14: use your own Claude plan through a node's Claude Code (ADR-032), a
desktop Chat screen, fixes from a live end-to-end QA run and a desktop
walkthrough (ADR-033), and leases that clean up work a controller crash
orphaned (ADR-034…036).

### Supported platforms and install

| OS | Download | Notes |
|---|---|---|
| Windows 10/11, x64 | `Lycosa-windows-x64-setup-0.5.0.exe` | Per-user install, no administrator needed. Unsigned: *More info → Run anyway*. |
| macOS 11+, Apple silicon | `Lycosa-macos-arm64-0.5.0.dmg` | Drag Lycosa to Applications. Unsigned (ad-hoc): right-click → *Open*, or run `xattr -dr com.apple.quarantine /Applications/Lycosa.app`. |
| macOS 11+, Intel | `Lycosa-macos-x64-0.5.0.dmg` | As above. |
| Linux x86_64, glibc 2.35+ (Ubuntu 22.04+, Debian 12+) | `Lycosa-linux-amd64-0.5.0.deb` or `Lycosa-linux-x86_64-0.5.0.AppImage` | `sudo apt install ./Lycosa-linux-amd64-0.5.0.deb`, or `chmod +x` and run the AppImage. Needs WebKitGTK 4.1, which the `.deb` installs. |

Then open Lycosa and choose **Run Lycosa on this computer** (the first start
takes about half a minute) or **Connect to a controller**. `SHA256SUMS.txt`
lists every installer's checksum. The controller image is
`ghcr.io/abdra7/lycosa-backend:0.5.0` for Docker installs.

### How this release was tested

- **Every installer, on its own OS:** CI built each package on a native
  runner and installed it: the Windows `.exe` silently, the Linux `.deb`
  with `apt` (and the AppImage as-is), and the macOS app from its `.dmg`.
  It then ran the app's smoke test. That test starts the bundled
  PostgreSQL, Qdrant and API, signs in, sends a document through the
  knowledge pipeline and retrieves it, stops cleanly, restarts, and
  checks the data survived. On Windows and Linux the package was then
  uninstalled, and CI checked that user data was kept. The same workflow
  ran as a dry run on the pull request before the tag.
- **Real services per OS:** the supervisor's integration tests run against
  real PostgreSQL, Qdrant and the API on Windows, Linux, macOS arm64 and
  macOS x64. A render check opens the app's window on each OS.
- **On a Windows 11 PC, by hand,** with the CI-built installer:
  - first run, about 25 s from *Start on this computer* to signed in;
  - relaunch, with the services starting by themselves;
  - the local node, the nodes graph and node detail;
  - a LAN scan;
  - closing the window, which stops every service in under 4 s;
  - recovery after the app was force-killed.
- **Suites:** backend 724, agent 70, desktop Rust 42 unit + 6 integration
  (real services), desktop frontend 71, runtime staging 4, and 120 for the
  Flutter reference app.

### Added

- **Tauri desktop app** (`desktop-tauri/`, ADR-037) — every screen of the
  Flutter dashboard, ported with its behavior:
  - controller profiles, sign-in and the live event stream;
  - Nodes, with a list, the force-directed graph, LAN discovery and Add
    node;
  - node detail, with usage, GPU, hardware, role and model install;
  - Tasks and Phantom, Chat, Workflows with approvals, and Knowledge;
  - Providers, with accounts, routing, tests, OpenRouter sign-in and the
    Claude subscription;
  - Admin.

  New in this version:
  - remove a saved controller;
  - after any 401 the app re-checks the session and returns to sign-in.
- **Standalone controller** — *This computer* runs PostgreSQL 16, Qdrant
  1.18.2 and the Lycosa API from a pinned runtime bundled with the app.
  - Startup is ordered, with readiness checks: database, migrations, admin
    account, API.
  - One-click sign-in with a generated admin account.
  - A crashed service is restarted, at most three times in ten minutes.
  - Everything stops cleanly when the app closes.
  - The service status, the redacted logs and a *Back up now* (`pg_dump`)
    button are in the app.
  - Optional: a **local node**, the agent on this computer, with a node key
    minted for it.
  - Optional: **network-controller mode**, where the API listens on the LAN
    so other devices can join. Off by default; loopback-only otherwise.
- **Release pipeline** — on native Windows, Linux and macOS runners: stage
  the runtime, build the installers, install each one and run
  `lycosa-desktop --smoke-test`. The test starts the services, signs in,
  sends a document through PostgreSQL and Qdrant, stops, restarts and
  checks the data survived. Only then is the package uploaded with a
  `SHA256SUMS.txt`. A new `Desktop standalone` workflow runs the
  supervisor's integration tests on every OS for pull requests.
- **Claude subscription** (ADR-032) — a node can run its owner's own,
  unmodified Claude Code, signed in with their Claude plan (`claude auth
  login`, Anthropic's own flow). Lycosa never signs in to Claude and never
  holds a Claude credential. The agent runtime is off by default
  (`LYCOSA_CLAUDE_SUBSCRIPTION=true` + `LYCOSA_CLAUDE_SUBSCRIPTION_OWNER`)
  and serves only that Lycosa user; each call runs in safe mode with no
  tools, MCP servers or saved session. The controller adds the
  `claude_subscription` provider: personal accounts bound to a node
  (migration `0009`), never shared, never a private/offline route, with live
  node status at `GET /api/v1/llm/claude-subscription/nodes`.
- **Chat** (desktop) — talk to any connected model or your default route;
  answers stream in, with stop, new chat and a model picker. The Providers
  screen gains a Claude connect flow (node status, plan usage, sign-in help)
  and Tasks can target a specific connected account.
- **Live desktop acceptance harness** (`dashboard/integration_test/`) —
  drives the real Windows app against a throwaway controller, with
  screenshots.
- **Workflow view and delete** (ADR-033) — `DELETE /api/v1/workflows/{id}`
  (admin or operator) removes a workflow and its run history and keeps the
  tasks its steps ran. It returns 409 while a run is still running or
  waiting for approval, and is audited as `workflow.delete`. The desktop
  Workflows list gains View (the definition, read-only) and Delete (with a
  confirmation).
- **Audit actors** (ADR-033) — `GET /api/v1/admin/audit-logs` entries carry
  `actor_email` and `actor_api_key_name`, so the Admin audit log shows who
  acted instead of "user".
- **Crash-orphan leases** (ADR-034…036) — workflow runs, tasks and document
  ingestions carry a `heartbeat_at` lease. The worker running each one
  renews it, and the leader fails the ones whose lease lapsed: a crash or
  restart no longer leaves them `running` forever. Workflow and task reaps
  are audited (`workflow.run.reaped`, `task.reaped`); ingestion reaps are
  logged. Migrations `0010`–`0012`. New settings:
  `WORKFLOW_HEARTBEAT_INTERVAL_SECONDS` (15) and
  `WORKFLOW_STALE_AFTER_SECONDS` (120), which cover runs and tasks, and
  `INGEST_HEARTBEAT_INTERVAL_SECONDS` (15) and `INGEST_STALE_AFTER_SECONDS`
  (120). Startup refuses a stale threshold under 3× its interval.

- **Universal LLM layer** (`backend/app/llm`) — normalized requests, responses,
  streaming events, tool calls, structured output, vision and reasoning over
  plain HTTP adapters for OpenAI, Anthropic, Gemini, DeepSeek, Qwen, xAI,
  Mistral, OpenRouter, Ollama, LM Studio, vLLM and custom OpenAI-compatible
  endpoints. Each adapter implements generate, stream, model listing and a real
  health check; capabilities are reported as supported, unsupported or unknown,
  never guessed. No provider SDKs were added.
- **Provider accounts** — personal accounts (owner-only use) and shared
  deployment accounts (admin-managed), several per provider; real connection
  tests that record API access; per-account and aggregated model discovery;
  OpenRouter's official OAuth PKCE sign-in.
- **Routing, fallback and retries** — per-purpose routes (default, coding,
  reasoning, vision, cheap, private, offline) with a primary model and up to
  four fallbacks; exponential backoff honoring `Retry-After`; per-attempt and
  overall time limits; streams fall back only before their first event.
- **Usage and cost** — an `llm_usage` row per attempt (tokens, latency,
  attempts, fallback position; no content); provider-reported cost (OpenRouter)
  or configured prices in `backend/config/llm_pricing.yml` (shipped empty);
  Prometheus metrics `lycosa_llm_*`.
- **API** `/api/v1/llm`: providers, accounts, test, health, models, routing,
  chat (JSON or server-sent events), test prompt, usage, OpenRouter sign-in.
  Tasks and workflow task steps accept `route` (incl. `auto`) or
  `llm_account_id` + `model`.
- **Desktop app** — a Providers screen to connect, test, browse models, set the
  default model and edit fallback routes; an LLM route picker on Tasks.
- Migration `0008` (four new tables). New optional settings:
  `CREDENTIAL_ENCRYPTION_KEY`, `LLM_CREDENTIAL_STORE`, `LLM_LOCAL_NETWORKS`,
  `LLM_USER_ENDPOINT_NETWORKS`, `LLM_REQUEST_TIMEOUT_SECONDS`,
  `LLM_TOTAL_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_MODELS_CACHE_SECONDS`,
  `LLM_PRICING_FILE`.

### Security

- Desktop app boundary (ADR-037):
  - The webview has no shell, filesystem, HTTP or opener access, only 32
    typed commands granted one by one.
  - Requests go through a Rust proxy that reaches only `/api/v1/*` and
    `/healthz`, adds the token itself, never follows redirects, and requires
    HTTPS or loopback for API keys and Phantom input.
  - Session tokens stay in the OS keychain, never in the webview or a file.
  - Uploads use a Rust-side file picker.
  - The CSP is strict.
- Standalone controller:
  - Every secret is generated (PostgreSQL password, Qdrant API key, JWT
    secret, admin password) and kept owner-only.
  - PostgreSQL uses SCRAM and loopback only; Qdrant runs with an API key
    and on loopback only.
  - Every service log line is redacted before it is stored or shown,
    including the `?token=` that the backend's access log carries (Backlog
    O1).
- Account credentials are AES-256-GCM encrypted with the account id as
  associated data; the key never touches the database, and a malformed key
  fails startup. This works in the Docker image and with `WORKERS>1`, where
  the legacy keyring/session store could not hold keys.
- Provider calls go through a guarded transport that checks every resolved
  address at connect time (cloud metadata and link-local always refused, DNS
  rebinding defeated), follows no redirects, ignores proxy variables and caps
  response sizes. Upstream errors are normalized to fixed messages and never
  reported as the caller's 401/403.

### Fixed

- Found in the Sprint 14 live QA run:
  - `/metrics` showed only the worker that served each scrape when
    `WORKERS>1`, so counters jumped and Prometheus saw resets. Metrics now
    use prometheus_client's multiprocess mode (`PROMETHEUS_MULTIPROC_DIR`,
    set in the image and emptied at launch) and are aggregated across
    workers.
  - A whitespace-only task prompt or workflow run input was accepted and
    produced a task or run that could only fail; it is now refused with 422.
  - Desktop: leaving Tasks while a task ran made the answer update a closed
    screen (an error in release builds, an assertion in debug); the same
    guard now covers dialogs that can be closed mid-request.
  - Desktop: node detail lists the Claude runtime a node offers, and a node
    without Ollama explains that instead of offering Install buttons that
    could only fail.
- Found by driving the desktop app (computer use):
  - The app could not add or switch controllers after the first one. Sign-in
    now offers "Use a different controller" and a switch menu, and the
    account chip has "Add controller…".
  - Chat answers could mention Claude Code's temporary working folder.
  - Disabled outlined and text buttons looked enabled.
  - Revoking an API key needed no confirmation, and could cut a node off with
    one click.
  - Admin's "Providers" button is now "Legacy provider keys", so it no longer
    shares a name with the Providers section. The Admin panels use the full
    window width.
  - Tasks starts on the default model route when one is configured.
  - The Anthropic card points Claude Pro/Max users to Claude subscription.
  - Knowledge shows "keyword search" or "semantic search" instead of the
    embedder name.
- A uvicorn worker respawned more than 600 s after boot could fail document
  ingestions that other workers were still running (ADR-036).
- Found in live QA against the real providers: Gemini and xAI report an
  invalid key as HTTP 400 ("API key not valid" / "Incorrect API key
  provided"); these now count as authentication failures, not bad
  parameters. OpenRouter's model list is public, so its health check now
  validates the key on the authenticated `GET /key` first; a fake key no
  longer showed as ready.

### Changed

- **The desktop installers are now the Tauri app.** The release assets are
  `Lycosa-windows-x64-setup-<v>.exe` (per-user NSIS),
  `Lycosa-linux-amd64-<v>.deb`, `Lycosa-linux-x86_64-<v>.AppImage`,
  `Lycosa-macos-arm64-<v>.dmg` and `Lycosa-macos-x64-<v>.dmg`. The Flutter
  dashboard (`dashboard/`) is no longer released; it stays in the repo, with
  its CI job, as the reference implementation.
- The desktop app identifier is `com.lycosa.desktop`. Flutter-era saved
  controller profiles are not imported: add your controller again on first
  launch.
- CI type-checks `backend/app/llm` with mypy. `cryptography` is now a declared
  backend dependency (it was already installed through `keyring`).
- The one-shot startup ingest recovery and its `ingest-recovery` lock are
  replaced by the ingestion lease (ADR-036).

### Upgrade notes

- **Docker controllers:** the API image runs migrations `0008` → `0012` on
  start. Back up the database and the `api_data` volume first: the volume
  now holds `credential-encryption.key`, without which stored provider keys
  cannot be decrypted.
- **Desktop:** install the new app. It does not reuse the Flutter app's
  saved profiles. The standalone controller keeps its data in
  `%LOCALAPPDATA%\com.lycosa.desktop`, `~/Library/Application
  Support/com.lycosa.desktop` or `~/.local/share/com.lycosa.desktop`.
  Updates and uninstalls leave that data in place, and later versions back
  up the database before migrating it.

### Known limitations

- The installers are not code-signed (as before). On Windows, use *More
  info → Run anyway*. On macOS, right-click and choose *Open*, or clear the
  quarantine flag.
- The standalone controller runs one API worker without Redis, Prometheus
  or Grafana. Use the Docker install for a multi-worker, monitored
  controller.
- Models are not bundled. Use LLM provider accounts, or install Ollama (on
  this computer, with the local node, or on any node).
- Windows caps paths at 260 characters, and Qdrant nests its files deeply.
  Very long user-profile paths can make collections fail; the app logs a
  warning when the data folder path is long.
- The standalone PostgreSQL major is 16. A future major upgrade needs its
  own migration step.
- The macOS and Linux builds were verified on clean CI machines (install,
  smoke test, render check), not yet by hand on a physical Mac or Linux
  desktop.
- Linux: before showing its window, the app (like every Tauri app) asks
  the desktop portal for the light/dark setting. Where a portal is
  installed but not working, the window appears only after that request
  times out (about 30 s on CI).
- The Linux packages were tested on Ubuntu 22.04. The bundled PostgreSQL
  also uses common system libraries (readline, for one), so the AppImage
  expects a desktop distribution with glibc 2.35 or newer.

## [0.4.0] - 2026-07-12

Knowledge-plane format fixes and a multi-worker controller: `.docx` and
scanned-PDF ingestion handled properly (silent-corruption bug fixed), and the
API can now run across multiple uvicorn workers with shared throttles,
cluster-wide WebSocket events, and single-leader background jobs (opt-in via
Redis; single-worker defaults unchanged).

### Fixed

- **`.docx` uploads were silently corrupted (ADR-025, #28)** — a `.docx` fell
  through to the plain-text fallback, so its ZIP bytes were embedded as
  replacement-character garbage while the document still reported `embedded`.
  DOCX is now parsed with `python-docx` (paragraphs and table rows become
  retrievable chunks), and the plain-text fallback refuses binary content
  (ZIP/OLE2 signatures, NUL bytes, high replacement-character ratio) with a
  clear extraction error instead of storing junk.

### Added

- **Multi-worker controller (ADR-028, closes #4)** — set `WORKERS=N` (with
  `REDIS_URL` and the `redis` compose profile) to run the API across N
  uvicorn worker processes. WebSocket events are relayed through Redis
  pub/sub so dashboards on any worker see every event; the offline sweeper
  and stuck-ingestion recovery elect a single leader instead of running once
  per worker; and `WORKERS>1` without `REDIS_URL` fails fast at startup
  rather than silently multiplying every rate limit. New `TRUSTED_PROXIES`
  setting: behind a reverse proxy you control, the rate limiter and login
  throttle key on the forwarded client IP (header ignored by default —
  spoofable). Defaults unchanged: single worker, no Redis.
- **Shared rate-limit / login-guard state via Redis (ADR-027, #4 phase 1)** —
  the request rate limiter and the failed-login throttle now keep their
  sliding windows behind a store abstraction. By default nothing changes
  (in-process buckets, no Redis required); setting `REDIS_URL` moves both
  windows into Redis so they hold their configured limits across multiple
  uvicorn workers. An optional `redis` compose service ships behind
  `--profile redis`. If Redis is unreachable, the rate limiter fails open
  (admits and logs) while the login guard fails closed.
- **Scanned-PDF detection + opt-in OCR (ADR-026, #29)** — a PDF with pages but
  no text layer (a scan) now fails with an actionable message telling the
  operator it looks like a scanned document and how to enable OCR, instead of
  the generic "no extractable text in document". Installing the new backend
  `[ocr]` extra (`pytesseract` + `pillow`, plus the `tesseract` binary) turns
  on OCR over the page images, making scanned PDFs retrievable; the base
  install stays unchanged. Text-layer PDFs are unaffected.
- **Structure-aware CSV/JSON ingestion (ADR-024, #2)** — uploaded `.csv` and
  `.json` documents are now parsed by structure instead of decoded as one
  opaque text blob. Each CSV row becomes a `header: value | …` record and each
  JSON array element / object leaf becomes a `path: value` line, so retrieval
  can isolate an individual row or record. Malformed files report a clean
  extraction error rather than a 500. Text, markdown, code, and PDF are
  unchanged.
- **Embedding backend benchmark (#3)** — `backend/scripts/benchmark_embeddings.py`
  measures precision@k / recall@k / MRR of the default `hashing` backend against
  `fastembed` on a labeled retrieval set. Measured results and guidance on when
  to switch backends are in `docs/rag_embedding_benchmark.md` (fastembed reached
  perfect recall@3 and MRR on the paraphrased-query set; hashing stayed
  keyword-level).

## [0.3.1] - 2026-07-12

### Fixed

- **Desktop app displayed the wrong version** — the in-app version constant
  (`dashboard/lib/core/app_info.dart`) wasn't bumped alongside `pubspec.yaml`
  for the 0.3.0 release, so the dashboard's shell screen showed `v0.2.1` on the
  0.3.0 build. Corrected to match the release, with a test asserting the
  constant tracks `pubspec.yaml` so the two can't drift again.

## [0.3.0] - 2026-07-12

Production-readiness release: zero-configuration startup, hardened deployment
scaffolding, and a brute-force defense on login. Full detail in
`docs/QA_v0.3.0.md` (release audit + readiness scorecard).

### Added

- **Zero-configuration startup (ADR-022)** — a fresh clone now runs with no
  `.env`: `docker compose -f infra/docker-compose.yml up --build -d` boots
  directly against committed safe defaults (`infra/compose-defaults.env`). The
  API generates a strong `JWT_SECRET` and a random admin password on first run,
  persists them in the `api_data` volume, and prints the admin password once in
  the `api` container logs. An optional root `.env` still overrides everything
  (the installers continue to generate one), so existing setups are unchanged.

- **Login brute-force throttle (ADR-023)** — `/api/v1/auth/login` now enforces a
  per-IP failed-login sliding window on top of the global rate limit. After
  `AUTH_MAX_FAILED_LOGINS` failures (default 10) within
  `AUTH_LOGIN_WINDOW_SECONDS` (default 300 s) an IP gets `429` + `Retry-After`
  and an `auth.login.throttled` audit event; a successful login clears the
  counter. Per-IP rather than per-account so an attacker can't lock out a known
  admin. Set `AUTH_MAX_FAILED_LOGINS=0` to disable.

### Changed

- **Deployment hardening (ADR-022)** — Postgres, Qdrant, and Prometheus now bind
  to `127.0.0.1` instead of every interface (Qdrant ships no auth by default and
  was previously LAN-reachable, bypassing API auth); only the API (`:8000`) and
  Grafana (`:3001`) stay LAN-exposed. Every service gained `restart:
  unless-stopped` and json-file log rotation (10 MB × 3), Grafana now waits for a
  healthy Prometheus, and `QDRANT_API_KEY` is plumbed through the backend client
  for operators who enable Qdrant auth.

- **Dashboard theme no longer flashes on launch** — the saved light/dark choice
  is read before the first frame instead of asynchronously after startup, so
  dark-mode users no longer see a light flash on every launch. Light remains the
  default.

### Security

- **Fail-fast on default secrets in production (#7, ADR-022)** — with
  `ENVIRONMENT=production` the API refuses to start when the database password is
  a known default/placeholder (and, as defense-in-depth, when the JWT or admin
  secrets are placeholders), instead of silently serving with weak credentials.

- **Login brute-force throttle (ADR-023)** — see Added. The v0.3.0 security probe
  also re-confirmed no path-traversal / zip-slip exposure in document ingestion
  (uploaded filenames never touch the filesystem and no archive is ever
  extracted) and that the node model-pull API is token-gated.

## [0.2.1] - 2026-07-11

### Security

- **Rate-limit bypass fixed (F-2, ADR-020)** — the in-process rate limiter keyed
  each bucket on the presented `X-API-Key` header, so a caller could send a
  different arbitrary key on every request to get a fresh bucket and escape the
  limit — including credential brute-force throttling on `/api/v1/auth/login`.
  Buckets are now keyed on client IP only, so a forged/rotating header can't
  spawn a new bucket. Found and reproduced live in the v0.2.0 Phase 7 security
  audit (150 brute-force logins with a rotating header → 0 throttled).

## [0.2.0] - 2026-07-11

### Added

- **Grounded knowledge answers (ADR-019)** — knowledge-driven tasks now answer
  strictly from retrieved context. The orchestrator injects a grounding
  instruction telling the model to use only the retrieved context and, when the
  answer isn't there, to reply "I cannot answer this based on the retrieved
  knowledge." If retrieval finds nothing relevant, the controller returns that
  refusal directly without calling an LLM. A tunable `RETRIEVAL_MIN_SCORE`
  (default off) drops low-score chunks before they reach the model. Found by the
  v0.2.0 Phase 4 & 5 live validation, where an out-of-scope question previously
  made the model fabricate an answer and cite the context for it.

### Fixed

- **Add-node command no longer hands out an unreachable `localhost`** — when the
  dashboard is connected to the controller over `localhost` (the common case
  when it runs on the controller PC), the generated agent command now
  substitutes the controller host's detected LAN IP so it works when pasted on
  a different device. It skips virtual adapters (VirtualBox 192.168.56.x,
  Docker/WSL 172.16–31.x, link-local 169.254.x) and prefers a real
  192.168.x/10.x address, warning clearly if none can be detected.

### Added

- **Zero-config agent setup** — installing the agent is now the whole job.
  `scripts/install-agent.ps1` already opens the needed firewall ports
  (UDP 5353 mDNS, TCP 8010 exec API) with elevation; on first run the agent
  now also configures its own model: if Ollama is empty, it asks the
  controller which model best fits its hardware (node keys may read their own
  node's recommendations), pulls it, and re-registers with the updated
  inventory — all over the agent's outbound connection, so no inbound ports
  or operator action are required. Opt out with `LYCOSA_AUTO_PULL_MODEL=false`.

- **Per-device LLM recommendations & one-click model install** — clicking a
  device (a node row, or a discovered LAN device that is registered) opens its
  detail page with a new "Recommended models" card: the controller ranks a
  tunable catalog (`backend/config/llm_catalog.yml`) against the device's
  hardware (GPU VRAM first, CPU-RAM fallback) and explains why each model
  does or doesn't fit. Pressing **Install** configures the agent with that
  model: the controller calls the agent's new `POST /models/pull` endpoint,
  Ollama downloads the weights, and the node's installed-model inventory
  refreshes immediately (`GET /api/v1/nodes/{id}/llm-recommendations`,
  `POST /api/v1/nodes/{id}/models`, audited). Discovered-but-unregistered
  devices open the add-node key flow on click instead.

- **Delete collection (Ticket #105)** —
  `DELETE /api/v1/knowledge/collections/{id}` removes a knowledge collection:
  its Qdrant vectors, documents, and embedding jobs (retrieval audit rows are
  kept with the collection reference cleared). The dashboard's Knowledge
  screen gained a delete button with a confirmation dialog on each
  collection.

- **LAN discovery (Ticket #103, ADR-018)** — agents now advertise themselves
  over mDNS (`_lycosa-agent._tcp`, opt out with
  `LYCOSA_DISCOVERY_ENABLED=false`), and the dashboard's Nodes screen gained
  a "Discovered on LAN" scan that lists machines running `lycosa-agent` and
  flags the ones not yet registered. The README documents the ports involved
  (8000/TCP controller, 8010/TCP agent exec, 5353/UDP mDNS) for firewall
  troubleshooting.

### Fixed

- **Stuck ingestions recovered on restart** — a controller crash mid-ingest
  (power loss, OOM-kill, `docker restart`) used to strand the document in
  `uploaded` with its embedding job `running` forever, since the in-request
  safety timeout dies with the process. Startup now recovers those orphans:
  they are marked `failed` with a "re-upload the document" error so the
  operator sees an actionable state instead of a forever-pending upload.
  Found by the E2E-02 recovery tests.

- **Upload/delete race on knowledge collections** — deleting a collection
  while one of its documents was still embedding let the in-flight ingestion
  re-create the collection's Qdrant store and write orphaned vectors, then
  crash with an unhandled 500. The losing upload now receives a clean
  `409 Conflict` and any vectors written after the delete are removed, so a
  deleted collection can never leave zombie embeddings behind. Found by the
  IT-API-02 concurrency tests, which now cover parallel uploads, client
  disconnect mid-ingestion, and this race.

- **LAN scan on Windows (Ticket #106)** — the dashboard's mDNS scan no longer
  crashes with errno 10042 (`WSAENOPROTOOPT`) when a virtual adapter (VPN
  tunnel, Docker/WSL switch) refuses multicast group membership; those
  adapters are now skipped and discovery proceeds over the remaining
  interfaces.

- **Knowledge ingestion freeze (Ticket #104)** — a document upload whose
  caller disconnects or times out mid-run no longer leaves the document stuck
  in `uploaded` with its embedding job `running` forever: ingestion now runs
  shielded on its own DB session (the same treatment task dispatch got in
  Ticket #102), CPU-bound embedding happens off the event loop in a worker
  thread, and a 5-minute safety-net timeout marks a stuck run `failed` with
  an actionable error instead of hanging indefinitely.

- **Task history (Ticket #102)** — completed tasks no longer vanish from the
  dashboard: `POST /api/v1/tasks` dispatch is now shielded from client
  disconnects and runs on its own DB session, so a task whose caller times
  out mid-run still gets its terminal state (succeeded/failed) recorded
  instead of hanging in `running` forever. The dashboard's task submission
  timeout now covers the controller's worst-case synchronous dispatch
  (7 minutes, was 15 s), and a dropped connection explains that the task may
  still finish and appear in Recent.

- **Knowledge ingestion (Ticket #101)** — document upload failures now surface
  actionable errors instead of raw tracebacks or silent timeouts: corrupt and
  password-protected PDFs are reported as such, a missing `fastembed` extra or
  a failed model download says how to fix it, and Qdrant outages name the
  service and URL to check. The dashboard no longer aborts uploads after 15 s
  (synchronous ingestion gets a 5-minute budget), shows connection failures,
  and refreshes the document list even when ingestion fails so failed rows and
  their errors are visible.

## [0.1.0] - 2026-07-05

First public release: a LAN-first distributed multi-agent AI orchestration
platform — headless controller stack, per-node Local Agent, and a native
desktop dashboard.

### Added

- **Control plane (FastAPI)** — versioned REST API under `/api/v1` with a
  consistent machine-readable error envelope and in-process rate limiting.
- **Auth & RBAC** — JWT logins backed by revocable server-side sessions,
  argon2id password hashing, prefixed API keys for services/nodes, and
  role-based access control (`admin`, `operator`, `node`) over a unified
  principal model.
- **Node fabric** — API-key-bound node registration (idempotent across
  reboots), 15-second heartbeats with live metrics, offline sweeper, and a
  transparent rule-based role recommender (AI Compute · Hybrid · Knowledge ·
  Tool · Vision · Storage) with per-role scores and rationale.
- **Local Agent** (`lycosa-agent`) — self-registering node runtime with a
  token-secured execution API and pluggable model runtimes (Ollama first).
- **Task orchestration** — submit → classify (keyword rules) → schedule
  (role/capacity scoring) → dispatch with ordered-candidate failover and a
  full per-attempt execution trace.
- **Knowledge plane** — document ingestion (text/PDF) with paragraph-aware
  chunking, pluggable embedders (hermetic hashing default, ONNX MiniLM via
  `[embeddings]` extra), Qdrant vector storage, and a federated-lite
  retrieval router that injects context into dispatched tasks.
- **Workflow engine** — declarative multi-step definitions (task, retrieve,
  approval, parallel) with template context propagation, conditional
  branching, retries, and pause/resume for human approval.
- **Desktop dashboard (Flutter)** — native macOS/Windows/Linux operator app:
  multi-controller profiles in the OS keychain, node inventory and role
  management, add-node key minting, tasks, workflows, knowledge, and admin
  screens, with live updates over WebSocket.
- **Observability** — structured JSON logs with request/task/workflow
  correlation ids, Prometheus metrics at `/metrics`, provisioned Grafana
  dashboards (System Overview, Node Health), alert rules, and a
  `WS /api/v1/events` live event stream.
- **Packaging & install** — one-command controller install
  (`scripts/install.sh` / `install.ps1`) on Docker Compose, GHCR backend
  image, desktop installers (.dmg / .exe / .AppImage) built by a tagged
  release workflow, and an agent installer script.

[Unreleased]: https://github.com/abdra7/Lycosa/compare/v0.12.0...HEAD
[0.12.0]: https://github.com/abdra7/Lycosa/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/abdra7/Lycosa/compare/v0.10.5...v0.11.0
[0.10.5]: https://github.com/abdra7/Lycosa/compare/v0.10.2...v0.10.5
[0.10.2]: https://github.com/abdra7/Lycosa/compare/v0.10.1...v0.10.2
[0.10.1]: https://github.com/abdra7/Lycosa/compare/v0.10.0...v0.10.1
[0.10.0]: https://github.com/abdra7/Lycosa/compare/v0.9.1...v0.10.0
[0.9.1]: https://github.com/abdra7/Lycosa/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/abdra7/Lycosa/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/abdra7/Lycosa/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/abdra7/Lycosa/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/abdra7/Lycosa/compare/v0.5.1...v0.6.0
[0.5.1]: https://github.com/abdra7/Lycosa/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/abdra7/Lycosa/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/abdra7/Lycosa/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/abdra7/Lycosa/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/abdra7/Lycosa/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/abdra7/Lycosa/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/abdra7/Lycosa/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/abdra7/Lycosa/releases/tag/v0.1.0
