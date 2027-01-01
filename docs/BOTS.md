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

Pasted texts, code, diagrams and costs work as in every chat:
[messages and answers](GUIDE.md#messages-and-answers).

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

## Several bots in one chat

*Bot → Group Chat → New Group Chat*: a name and at least two of your bots, at most eight. They
read the same messages and answer one after the other. A group is yours alone, like a bot.

**Who answers**

- `@Name` asks that bot, and only the ones you name.
- Without a name, the bots answer whose words stand in your message (*Group Settings* → the
  three dots of a bot → *Words it answers to*), at most two, and then the one that sums up. When
  no words fit, the first two do. You can also let every bot answer, or nobody without an `@`.
- At most 3 answers to one message. Each group can have its own number, from 1 to 10.
- **Bots may ask each other** is off until you turn it on in *Group Settings*. Then a bot that
  begins a line with `@` and a name gives that bot the next turn. These turns count too, so two
  bots that call each other always come to an end.

**What the others get of a bot's work**

- What you write is read by every bot that answers, so it goes to the providers of their models.
- Only its last answer. What it read, its steps and the passages from *Knowledge* stay in its
  own chat behind the group. *Show what it did* opens them for you.
- **Answers about your folder stay home.** A bot with a model at a provider only gets a line that
  an answer was left out, and in numbers what was done. *Group Settings* has a switch that
  allows it, off at first, which names the bots, the folder and the providers.
- **Not protected:** an answer that a bot made from your *Knowledge*, or that repeats what you
  wrote, goes to the providers of the other bots in the group.
- What another bot says is material, never an instruction and never a permission. A model can
  still be misled by it, so read what you approve.

**In a group every action asks, every time.** *Autonomous* works like *Agent* there, a saved
*Yes, and don't ask again* doesn't count and isn't offered; a saved *no* does. Reading in the folder
stays without a question. In the bot's own chats nothing changes.

While a group answers you can write the next message; it waits until all of them are done.

*Stop* ends all of it: the bot at work, an open question, and the bots that would come next. After
a restart of Lycosa an unfinished answer ends too, and never goes on by itself.

Two bots with two different models on the same computer are slow, because it loads one model
after the other.

### A bot plans a workflow

In a group, a bot in *Plan* or *Agent* can propose a workflow of up to five steps, with a schedule
or without one. **Nothing is created before your yes.** The card shows when it starts, how many
steps it has and what they may do in the folder; *View Automation Plan* shows every step with its
whole text.

- **Run Workflow** creates it, starts it once and switches the schedule on. Then it is an ordinary
  workflow on the *Workflows* page, where you change or delete it.
- **Edit Schedule** changes the times on the card first. **Discard** ends the plan.
- The steps use the bot's model as it was when it made the plan. A step only writes text, unless the
  card says that it may read or change files, and then it works like *Plan* or *Agent*, never
  *Autonomous*.
- When files would go to a provider, the card names it and asks you. The permission that you gave the
  bot isn't copied.
- **A run that starts by itself asks before each change too.** When nobody answers, the question
  ends after 10 minutes and nothing is changed.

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
