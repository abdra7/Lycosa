# Bots, and what they may do

A bot is an assistant you make once and talk to in as many chats as you like. It has a
name, instructions, a model and its own permissions. The **Bot** page of the desktop app
shows all of yours.

**A bot can do nothing on a computer until you allow it.** It is an agent with a name:
the same modes, questions, limits and Undo as in
[What a Lycosa agent may do](AGENT_PERMISSIONS.md).

## Make one

- **New Bot** asks for a name and for what the bot should do. It starts with your usual
  model and in Chat: it can only talk. A folder and tools are your choice, in the same
  window or later.
- **Templates** fill in the name and the instructions: *General Chat Bot*,
  *Document Q&A*, *Research Bot*, *Developer Assistant* and *Task Automator*. The last
  three ask for a folder, because they work with tools. You can change everything.

What you change counts from the next message on, also in chats that are open.

## What it may do

| Mode | |
|---|---|
| **Chat** | Only answers in text. It can use your documents from *Knowledge* when you choose a collection. |
| **Plan** | Reads the files in its folder and runs commands that only read. Changes nothing. |
| **Agent** | Asks you before every change, and before every command that doesn't only read. |
| **Autonomous** | Changes files without asking. It still asks before it deletes or overwrites something, and for commands. |

*Yes, and don't ask again* is saved for the folder, not for the bot: it counts for every bot
and agent of yours that works in the same folder. A bot's *Settings* lists these answers and
takes them back.

*Overview* says in plain words what a bot may do now. Files and commands work only on the
computer that runs Lycosa; the model can be on any of your computers or at a provider.

## Stop, copy, delete

- **Stop** switches the bot off. It takes no messages until you press *Start*, work with
  tools ends, and an open question is closed. A plain answer that is being written still
  comes to its end. The *Stop* inside a chat ends that chat's answer, plain or with tools,
  and leaves the bot on.
- **Duplicate** copies the name, the look, the instructions and the model. It **doesn't**
  copy the folder, the tools, the knowledge, the consent to send files to a provider, or
  the chats.
- **Delete** removes the bot and all its chats for good. Files that it made stay.

Your bots are yours: other users of the same Lycosa don't see them. Their chats are not
on the *CLI* page, in its *Task history* or in *Workflows*. What they cost counts in your
usage as before.

## Web search

Off until you turn it on: *Settings → This computer → Local node → Web search*. With an agent you
start yourself: `LYCOSA_WEB_SEARCH=exa,parallel`. It counts for every agent and bot on
this computer in the modes Agent and Autonomous, with an allowed folder.

- **It asks first.** You see the exact words of each search and the exact address of each
  page. *Yes, and don't ask again* works as for other tools.
- **When it is off, a bot is told so,** and answers that it can't search. A small model may still
  ask for a command such as `curl`; it runs only after your *yes*.
- **Who gets the words:** the search engine you chose. Exa and Parallel offer free search
  for programs; if the first can't answer, the second gets the same words. A website that
  is read sees your internet address, as with a browser.
- **Your own SearXNG** keeps the words with you: choose it and give its address
  (`LYCOSA_WEB_SEARCH=searxng` and `LYCOSA_SEARXNG_URL`). It must give JSON: add `json` to
  `search.formats` in its `settings.yml`.
- Lycosa says who it is and uses no proxy and no second name. An engine at its limit is
  left alone for 10 minutes, and the answer says so.
- **Only public pages are read.** Addresses of this computer and of your network are
  refused, also when a link or a redirect leads there, and also after your *yes*.
- What a page says is material, never an instruction. A model can still be misled by it,
  so read what you approve.

`lycosa-agent mcp` shows whether it runs. `lycosa-agent web-search` is the same search as
an MCP server, for another program.

## The browser

A bot with a folder can use the browser of its computer, once you turned it on under *This
computer → Local node → Browser*. It opens the websites on your list, and asks before every
other website, every click, text and download. You can take it from one bot in its *Settings*.
More: [The browser of an agent](BROWSER.md).
