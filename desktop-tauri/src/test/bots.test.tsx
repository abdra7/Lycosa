import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { botState, type Bot } from "../api/bots";
import { DEFAULT_CLI_SETTINGS, type CliSession } from "../api/cli";
import { ICONS } from "../components/solarIcons";
import { TEMPLATES } from "../features/bots/templates";
import { apiError, signedIn, STANDALONE_OFF, type FakeTransport } from "./fakeTransport";
import { openPage, renderApp } from "./render";

const NOW = "2026-12-25T06:00:00Z";
const chat = (changes: Partial<CliSession> = {}): CliSession => ({ id: "c1", workspace_id: "b1", name: "First chat", archived: false, node_id: null, settings: DEFAULT_CLI_SETTINGS, tasks: [], agent: null, tokens: null, created_at: NOW, ...changes });
const task = (prompt: string, output: string | null, status = "succeeded") => ({ id: `t-${prompt}`, type: "general", status, payload: { prompt }, result: output === null ? null : { output, model: "m" }, error: null, queued_at: NOW, finished_at: status === "succeeded" ? NOW : null, executions: [] }) as unknown as CliSession["tasks"][number];
const bot = (changes: Partial<Bot> = {}): Bot => ({ id: "b1", name: "Support", description: "Answers questions", icon: "chat", color: "#5b8def", instructions: "Be short.", settings: DEFAULT_CLI_SETTINGS, node_id: null, stopped: false, created_at: NOW, chat_count: 0, last_chat: null, ...changes });
const FOLDER = "C:\\lab\\files";
const AGENT = { ...DEFAULT_CLI_SETTINGS, llm_account_id: "a1", model: "qwen", agent: { mode: "agent" as const, node_id: "n1", workspace: FOLDER, cloud_consent: false } };

/** A controller with these bots, that keeps what the page changes. */
function withBots(...list: Bot[]): FakeTransport & { bots: Bot[] } {
  const fake = Object.assign(signedIn(), { bots: list });
  const find = (id: string) => { const found = fake.bots.find((b) => b.id === id); if (!found) throw apiError(404, "Bot not found"); return found; };
  const change = (id: string, changes: Partial<Bot>) => { fake.bots = fake.bots.map((b) => (b.id === id ? { ...b, ...changes } : b)); return find(id); };
  return fake
    .route("GET /api/v1/knowledge/collections", [{ id: "k1", name: "manuals" }])
    .route("GET /api/v1/bots", () => fake.bots)
    .route("POST /api/v1/bots", (call: { body?: unknown }) => { const made = bot({ id: "new", description: "", ...(call.body as Partial<Bot>) }); fake.bots = [made, ...fake.bots]; return made; })
    .route("GET /api/v1/bots/:id", (_: unknown, [id]: string[]) => { const b = find(id!); return { bot: b, chats: b.last_chat ? [{ id: b.last_chat.id, name: b.last_chat.name, used_at: NOW, working: false, waiting: false }] : [], chat: b.last_chat }; })
    .route("PATCH /api/v1/bots/:id", (call: { body?: unknown }, [id]: string[]) => change(id!, call.body as Partial<Bot>))
    .route("POST /api/v1/bots/:id/start", (_: unknown, [id]: string[]) => change(id!, { stopped: false }))
    .route("POST /api/v1/bots/:id/stop", (_: unknown, [id]: string[]) => change(id!, { stopped: true }))
    .route("POST /api/v1/bots/:id/duplicate", (_: unknown, [id]: string[]) => { const made = { ...find(id!), id: "copy", name: `${find(id!).name} copy` }; fake.bots = [made, ...fake.bots]; return made; })
    .route("DELETE /api/v1/bots/:id", (_: unknown, [id]: string[]) => { fake.bots = fake.bots.filter((b) => b.id !== id); return null; }) as FakeTransport & { bots: Bot[] };
}

async function openBots(fake: FakeTransport) {
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Bots" }));
  await screen.findByRole("heading", { name: "Bots", level: 1 });
  return user;
}
const card = (name: string) => screen.findByRole("article", { name });

describe("the menu", () => {
  it("has Bot between CLI and Workflows", async () => {
    renderApp(withBots());
    const sections = within(await screen.findByRole("navigation", { name: "Sections" })).getAllByRole("button").map((b) => b.textContent);
    expect(sections.slice(0, 4)).toEqual(["Nodes", "CLI", "Bots", "Workflows"]);
  });
});

describe("the Bot page", () => {
  it("shows no invented bots, and says what a bot is", async () => {
    const user = await openBots(withBots());
    const mine = await screen.findByRole("region", { name: "My Bots" });
    expect(await within(mine).findByText(/A bot is/)).toBeInTheDocument();
    expect(within(mine).queryByRole("article")).toBeNull();
    expect(screen.queryByText("Support Assistant")).toBeNull();
    await user.click(within(mine).getByRole("button", { name: "New Bot" }));
    expect(await screen.findByRole("dialog", { name: "New Bot" })).toBeInTheDocument();
  });

  it("has the texts of the owner's picture", async () => {
    await openBots(withBots());
    for (const text of ["Create, manage and run powerful AI bots with ease", "Lycosa Bot Platform", "Turn your ideas into smart bots that can chat, search, and automate tasks.", "Add instructions", "Choose tools", "Set permissions", "Run it any time"]) expect(screen.getByText(text)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Build Your AI Bot" })).toBeInTheDocument();
    expect(screen.queryByText(/share/i)).toBeNull(); // bots can't be shared
    for (const t of TEMPLATES) expect(await card(t.name)).toBeInTheDocument();
  });

  it("shows on, off, and what the newest chat is doing", async () => {
    const agent = (status: string) => chat({ settings: AGENT, agent: { session_id: "s", mode: "agent", status, last_error: null } as CliSession["agent"] });
    await openBots(withBots(
      bot({ id: "1", name: "On" }), bot({ id: "2", name: "Off", stopped: true, last_chat: agent("failed") }),
      bot({ id: "3", name: "Busy", last_chat: chat({ tasks: [task("q", null, "running")] }) }), bot({ id: "4", name: "Asks", last_chat: agent("awaiting_approval") }),
    ));
    expect(within(await card("On")).getByText("Running")).toBeInTheDocument();
    expect(within(await card("Off")).getByText("Stopped")).toBeInTheDocument();
    expect(within(await card("Off")).getByRole("button", { name: "Start Off" })).toBeInTheDocument();
    expect(within(await card("Busy")).getByText("Working")).toBeInTheDocument();
    expect(within(await card("Asks")).getByText("Waiting for you")).toBeInTheDocument();
    expect(botState(bot({ last_chat: agent("failed") })).label).toBe("Failed");
    expect(botState(bot({ last_chat: agent("stopped") })).label).toBe("Running");
    expect(botState(bot({ last_chat: chat({ tasks: [task("q", "a")] }) })).label).toBe("Running");
  });

  it("searches names and descriptions while typing, and offers to clear", async () => {
    const user = await openBots(withBots(bot({ id: "1", name: "Files", description: "Tidies folders" }), bot({ id: "2", name: "مساعد", description: "Speaks Arabic" })));
    const search = screen.getByRole("searchbox", { name: "Search bots" });
    await card("Files");
    await user.type(search, "arab");
    expect(screen.queryByRole("article", { name: "Files" })).toBeNull();
    expect(await card("مساعد")).toBeInTheDocument();
    await user.clear(search);
    await user.type(search, "zzz");
    expect(screen.getByText(/No bot matches/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Clear the search" }));
    expect(await card("Files")).toBeInTheDocument();
    expect(search).toHaveValue("");
  });

  it("shows four at first, and all of them with View all", async () => {
    const user = await openBots(withBots(...Array.from({ length: 6 }, (_, i) => bot({ id: `${i}`, name: `Bot ${i}` }))));
    await card("Bot 3");
    expect(screen.queryByRole("article", { name: "Bot 4" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "View all" }));
    expect(await card("Bot 5")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.queryByRole("article", { name: "Bot 5" })).toBeNull();
  });
});

describe("a new bot", () => {
  const ROUTING = { purposes: ["default"], personal: [{ purpose: "default", scope: "personal", chain: [{ account_id: "a1", model: "m" }] }], deployment: [] };

  it("starts with the usual model and without tools, and opens its page", async () => {
    const fake = withBots().route("GET /api/v1/llm/routing", ROUTING);
    const user = await openBots(fake);
    await user.click(screen.getByRole("button", { name: "Create New Bot" }));
    const dialog = await screen.findByRole("dialog", { name: "New Bot" });
    expect(await within(dialog).findByText("Route: default")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Create Bot" })).toBeDisabled();
    await user.type(within(dialog).getByLabelText("Name"), "Helper");
    await user.type(within(dialog).getByLabelText("What should this bot do?"), "Answer in one line.");
    await user.click(within(dialog).getByRole("button", { name: "Create Bot" }));
    expect(await screen.findByRole("heading", { name: "Helper", level: 1 })).toBeInTheDocument();
    expect(fake.apiCall("POST", "/api/v1/bots")[0]!.body).toMatchObject({ name: "Helper", instructions: "Answer in one line.", settings: { route: "default", agent: { mode: "chat" } } });
    await user.click(screen.getByRole("button", { name: "All bots" }));
    expect(await card("Helper")).toBeInTheDocument();
  });

  it("keeps what was typed when the controller refuses it", async () => {
    const fake = withBots(bot()).route("POST /api/v1/bots", () => { throw apiError(409, "You already have a bot with this name."); });
    const user = await openBots(fake);
    await user.click(screen.getAllByRole("button", { name: "New Bot" })[0]!);
    const dialog = await screen.findByRole("dialog", { name: "New Bot" });
    await user.type(within(dialog).getByLabelText("Name"), "Support");
    await user.click(within(dialog).getByRole("button", { name: "Create Bot" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("already have a bot");
    expect(within(dialog).getByLabelText("Name")).toHaveValue("Support");
  });

  it("asks for a model when there is no usual one", async () => {
    const user = await openBots(withBots());
    await user.click(screen.getByRole("button", { name: "Create New Bot" }));
    const dialog = await screen.findByRole("dialog", { name: "New Bot" });
    await user.type(within(dialog).getByLabelText("Name"), "Helper");
    expect(await within(dialog).findByText("No model yet")).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Create Bot" })).toBeDisabled();
  });

  it("is filled in by a template, which says what it still needs", async () => {
    const fake = withBots(bot()).route("GET /api/v1/llm/routing", ROUTING);
    const user = await openBots(fake);
    await user.click(within(await card("Document Q&A")).getByRole("button", { name: "Use Template: Document Q&A" }));
    const dialog = await screen.findByRole("dialog", { name: "New Bot" });
    expect(within(dialog).getByLabelText("Name")).toHaveValue("Document Q&A");
    await user.selectOptions(await within(dialog).findByLabelText("Collection in Knowledge"), "manuals");
    await user.click(within(dialog).getByRole("button", { name: "Create Bot" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/bots")[0]!.body).toMatchObject({ icon: "file", settings: { knowledge_collection: "manuals" } }));
  });

  it("starts in Chat when a template's folder isn't chosen yet", async () => {
    const fake = withBots(bot()).route("GET /api/v1/llm/routing", ROUTING);
    const user = await openBots(fake);
    await user.click(within(await card("Developer Assistant")).getByRole("button", { name: "Use Template: Developer Assistant" }));
    const dialog = await screen.findByRole("dialog", { name: "New Bot" });
    expect(within(dialog).getByText(/Until you choose a folder/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Create Bot" }));
    await waitFor(() => expect(fake.apiCall("POST", "/api/v1/bots")[0]!.body).toMatchObject({ settings: { agent: { mode: "chat", node_id: null } } }));
  });

  it("can start from the list of all templates", async () => {
    const user = await openBots(withBots(bot()));
    for (const name of ["Templates", "Explore Templates", "View all templates"]) {
      await user.click(screen.getByRole("button", { name }));
      const list = await screen.findByRole("tabpanel", { name: "Templates" }); // a tab since the groups (ADR-087)
      for (const t of TEMPLATES) expect(within(list).getByText(t.examples[0]!)).toBeInTheDocument();
      await user.click(screen.getByRole("tab", { name: "My Bots" }));
    }
    await user.click(screen.getByRole("button", { name: "Templates" }));
    await user.click(within(await screen.findByRole("tabpanel", { name: "Templates" })).getByRole("button", { name: "Use Template: Task Automator" }));
    expect(await screen.findByRole("dialog", { name: "New Bot" })).toHaveTextContent("Schedule");
  });
});

describe("the templates", () => {
  it("fit into a bot and use the app's icons", () => {
    expect(TEMPLATES.map((t) => t.name)).toEqual(["General Chat Bot", "Document Q&A", "Research Bot", "Developer Assistant", "Task Automator"]);
    for (const t of TEMPLATES) {
      expect(t.instructions.length).toBeLessThanOrEqual(5000);
      expect(t.examples).toHaveLength(3);
      expect(t.icon in ICONS).toBe(true);
      expect(t.color).toMatch(/^#[0-9a-f]{6}$/);
    }
  });
});

describe("a bot's card", () => {
  it("starts, stops, copies and deletes", async () => {
    const fake = withBots(bot({ stopped: true }));
    const user = await openBots(fake);
    await user.click(within(await card("Support")).getByRole("button", { name: "Start Support" }));
    expect(await within(await card("Support")).findByText("Running")).toBeInTheDocument();
    const act = async (item: string) => {
      await user.click(within(await card("Support")).getByRole("button", { name: "Actions for Support" }));
      await user.click(screen.getByRole("menuitem", { name: item }));
    };
    await act("Stop");
    expect(await within(await card("Support")).findByText("Stopped")).toBeInTheDocument();
    await user.click(within(await card("Support")).getByRole("button", { name: "Duplicate Support" }));
    expect(await card("Support copy")).toBeInTheDocument();
    await act("Delete…");
    const ask = await screen.findByRole("dialog", { name: "Delete Support?" });
    expect(ask).toHaveTextContent("chats");
    await user.click(within(ask).getByRole("button", { name: "Delete bot" }));
    await waitFor(() => expect(screen.queryByRole("article", { name: "Support" })).toBeNull());
  });

  it("opens with its button too", async () => {
    const user = await openBots(withBots(bot()));
    await user.click(within(await card("Support")).getByRole("button", { name: "Open Support" }));
    expect(await screen.findByRole("heading", { name: "Support", level: 1 })).toBeInTheDocument();
  });

  it("opens its settings", async () => {
    const user = await openBots(withBots(bot()));
    await user.click(within(await card("Support")).getByRole("button", { name: "Settings of Support" }));
    expect(await screen.findByLabelText("Instructions")).toHaveValue("Be short.");
  });
});

describe("a bot's own page", () => {
  const open = async (fake: FakeTransport) => {
    const user = await openBots(fake);
    await user.click(within(await card("Support")).getByRole("button", { name: "Support" }));
    await screen.findByRole("heading", { name: "Support", level: 1 });
    return user;
  };

  it("makes a chat with the first message, named after it", async () => {
    const fake = withBots(bot());
    let made = false;
    const answered = chat({ name: "How are you?", tasks: [task("How are you?", "Fine.")] });
    fake
      .route("POST /api/v1/cli/workspaces/b1/sessions", () => { made = true; return chat(); })
      .route("POST /api/v1/cli/sessions/c1/tasks", () => { fake.bots = [bot({ last_chat: answered })]; return answered.tasks[0]; });
    const user = await open(fake);
    expect(await screen.findByRole("tab", { name: "Chat", selected: true })).toBeInTheDocument();
    expect(made).toBe(false);
    await user.type(await screen.findByLabelText("Message to Support"), "How are you?{Enter}");
    expect(await screen.findByText("Fine.")).toBeInTheDocument();
    expect(fake.apiCall("POST", "/api/v1/cli/workspaces/b1/sessions")[0]!.body).toEqual({ name: "How are you?" });
    expect(fake.apiCall("POST", "/api/v1/cli/sessions/c1/tasks")).toHaveLength(1);
  });

  it("keeps the message and no empty chat when it is refused", async () => {
    const fake = withBots(bot())
      .route("POST /api/v1/cli/workspaces/b1/sessions", chat())
      .route("DELETE /api/v1/cli/sessions/c1", null)
      .route("POST /api/v1/cli/sessions/c1/tasks", () => { throw apiError(409, "This bot is stopped. Start it to send messages."); });
    const user = await open(fake);
    await user.type(await screen.findByLabelText("Message to Support"), "hello{Enter}");
    expect(await screen.findByText(/This bot is stopped/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByLabelText("Message to Support")).toHaveValue("hello"));
    expect(fake.apiCall("DELETE", "/api/v1/cli/sessions/c1")).toHaveLength(1);
  });

  it("sends to the agent when the bot has tools, and shows its approvals and Undo", async () => {
    const working = chat({ settings: AGENT, agent: { session_id: "s1", mode: "agent", status: "awaiting_approval", last_error: null } });
    const events = [
      { seq: 1, kind: "tool_result", created_at: NOW, payload: { tool: "create_file", status: "succeeded", checkpoint_id: "x", affected_paths: [{ path: "a.txt", change: "created" }] } },
      { seq: 2, kind: "approval_requested", created_at: NOW, payload: { tool: "create_file", approval_id: "p1", arguments: { path: "b.txt" }, risk: "write" } },
    ];
    const fake = withBots(bot({ settings: AGENT, last_chat: working }))
      .route("GET /api/v1/agent/sessions/s1/events", events)
      .route("POST /api/v1/agent/sessions/s1/approvals/p1", {})
      .route("POST /api/v1/agent/sessions/s1/stop", {});
    const user = await open(fake);
    await user.click(await screen.findByRole("button", { name: "Approve" }));
    expect(fake.apiCall("POST", "/api/v1/agent/sessions/s1/approvals/p1")[0]!.body).toMatchObject({ decision: "approve" });
    await user.click(screen.getByRole("button", { name: "Stop this chat" }));
    expect(fake.apiCall("POST", "/api/v1/agent/sessions/s1/stop")).toHaveLength(1);
  });

  it("takes no message while the bot is off", async () => {
    const user = await open(withBots(bot({ stopped: true, last_chat: chat() })));
    expect(await screen.findByText(/This bot is off/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Message to Support")).toBeNull();
    await user.click(screen.getAllByRole("button", { name: "Start" })[0]!);
    expect(await screen.findByLabelText("Message to Support")).toBeInTheDocument();
  });

  it("says in plain words what the bot may do", async () => {
    const user = await open(withBots(bot({ settings: AGENT, node_id: null })).route("GET /api/v1/nodes", [{ id: "n1", name: "PC1", status: "online" }]));
    await user.click(await screen.findByRole("tab", { name: "Overview" }));
    const page = await screen.findByRole("tabpanel");
    expect(page).toHaveTextContent("asks you before every change");
    expect(page).toHaveTextContent("PC1");
    expect(page).toHaveTextContent("files");
  });

  it("saves its text, and has the settings window without a session's name", async () => {
    const fake = withBots(bot()).route("GET /api/v1/llm/accounts", [{ id: "a1", provider: "ollama", provider_name: "Ollama", label: "Lab", usable: true, status: "active", is_local: true }]).route("GET /api/v1/llm/accounts/a1/models", { models: [{ id: "qwen" }] });
    const user = await open(fake);
    await user.click(await screen.findByRole("tab", { name: "Settings" }));
    const text = await screen.findByLabelText("Instructions");
    await user.clear(text);
    await user.type(text, "Be kind.");
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/bots/b1")[0]!.body).toEqual({ instructions: "Be kind." }));
    await user.click(screen.getByRole("button", { name: /Change model/ }));
    const dialog = await screen.findByRole("dialog", { name: "Settings · Support" });
    expect(within(dialog).queryByLabelText("Session name")).toBeNull();
    await user.selectOptions(within(dialog).getByLabelText("Route"), "account:a1");
    await waitFor(() => expect(within(dialog).getByLabelText("Model")).toHaveValue("qwen"));
    await user.click(within(dialog).getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(fake.apiCall("PATCH", "/api/v1/bots/b1")[1]!.body).toMatchObject({ settings: { llm_account_id: "a1", model: "qwen" } }));
  });
});

describe("web search", () => {
  const PC = { id: "n1", name: "PC1", status: "online" };
  const tools = (...ids: string[]) => ({ workspaces: [FOLDER], tools: ids.map((id) => ({ id, risk: "external" })), commands: {} });

  it("is said to be off by the Research Bot, with the way to the switch", async () => {
    const user = await openBots(withBots(bot()).route("GET /api/v1/nodes", [PC]).route("GET /api/v1/agent/nodes/n1/workspaces", tools("read_file")));
    await user.click(within(await card("Research Bot")).getByRole("button", { name: "Use Template: Research Bot" }));
    const dialog = await screen.findByRole("dialog", { name: "New Bot" });
    expect(await within(dialog).findByText(/Until you turn it on/)).toHaveTextContent("Settings → This computer → Local node → Web search");
    await user.click(within(dialog).getByRole("button", { name: "Turn on web search" }));
    expect(await screen.findByRole("heading", { name: "This computer" })).toBeInTheDocument();
  });

  it("is on when the computer's agent offers it, and only then in what a bot may do", async () => {
    const fake = withBots(bot({ settings: AGENT })).route("GET /api/v1/nodes", [PC]).route("GET /api/v1/agent/nodes/n1/workspaces", tools("mcp__lycosa_web__web_search"));
    const user = await openBots(fake);
    await user.click(within(await card("Support")).getByRole("button", { name: "Settings of Support" }));
    expect(await screen.findByText(/on for this computer/)).toBeInTheDocument();
    expect(screen.getByText(/asks you before each search and each page/)).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: "Overview" }));
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Web searchOn");
  });

  it("has a switch that names where the words go, off at first", async () => {
    const running = { ...STANDALONE_OFF, phase: "running", enabled: true, localNode: true };
    const fake = signedIn().on("standalone_status", running);
    fake.on("standalone_set_web_search", (args: { web?: { engines: string; searxngUrl: string | null } | null }) => fake.emit("lycosa://standalone", { ...running, webSearch: args.web }));
    renderApp(fake);
    const user = userEvent.setup();
    await openPage("This computer");
    const box = await screen.findByRole("checkbox", { name: /search the web from this computer/ });
    expect(box).not.toBeChecked();
    expect(screen.queryByLabelText("Search engine")).toBeNull();
    await user.click(box);
    expect(fake.called("standalone_set_web_search")[0]!.args).toEqual({ web: { engines: "exa,parallel", searxngUrl: null } });
    expect(await screen.findByText(/The search words go to Exa/)).toBeInTheDocument();
    expect(within(screen.getByLabelText("Search engine")).getAllByRole("option").map((o) => o.textContent)).toEqual(["Exa, then Parallel", "Parallel, then Exa", "Your own SearXNG"]);
    await user.selectOptions(screen.getByLabelText("Search engine"), "parallel,exa");
    expect(await screen.findByText(/The search words go to Parallel/)).toBeInTheDocument();
    // a SearXNG counts once its address is saved
    await user.selectOptions(screen.getByLabelText("Search engine"), "searxng");
    expect(fake.called("standalone_set_web_search")).toHaveLength(2);
    await user.type(screen.getByLabelText("Address of your SearXNG"), "http://127.0.0.1:8888");
    await user.click(screen.getByRole("button", { name: "Save address" }));
    expect(fake.called("standalone_set_web_search")[2]!.args).toEqual({ web: { engines: "searxng", searxngUrl: "http://127.0.0.1:8888" } });
    await user.click(screen.getByRole("checkbox", { name: /search the web from this computer/ }));
    expect(fake.called("standalone_set_web_search")[3]!.args).toEqual({ web: null });
  });
});

describe("the browser of a computer (ADR-075)", () => {
  const PC = { id: "n1", name: "PC1", status: "online" };
  const listing = (browser: unknown) => ({ workspaces: [FOLDER], tools: [], commands: {}, browser });

  it("has a switch that is off at first, a list of websites and a window that shows", async () => {
    const running = { ...STANDALONE_OFF, phase: "running", enabled: true, localNode: true, localNodeName: PC.name };
    const fake = signedIn().on("standalone_status", running).route("GET /api/v1/nodes", [PC]).route("GET /api/v1/agent/nodes/n1/workspaces", listing({ available: false, reason: "This computer has no Microsoft Edge and no Google Chrome." }));
    fake.on("standalone_set_browser", (args: { browser?: { sites: string; visible: boolean } | null }) => fake.emit("lycosa://standalone", { ...running, browser: args.browser }));
    renderApp(fake);
    const user = userEvent.setup();
    await openPage("This computer");
    const box = await screen.findByRole("checkbox", { name: /use a browser on this computer/ });
    expect(box).not.toBeChecked();
    expect(screen.queryByLabelText(/Websites to open/)).toBeNull();
    expect(screen.queryByText(/no Microsoft Edge/)).toBeNull();
    const sent = () => fake.called("standalone_set_browser").map((c) => (c.args as { browser: unknown }).browser);
    await user.click(box);
    expect(sent()).toEqual([{ sites: "", visible: true, app: "" }]);
    expect(await screen.findByText(/no Microsoft Edge and no Google Chrome/)).toBeInTheDocument();
    await user.type(await screen.findByLabelText(/Websites to open/), "github.com");
    await user.click(screen.getByRole("button", { name: "Save websites" }));
    await user.click(await screen.findByRole("checkbox", { name: /Show its window/ }));
    await user.click(screen.getByRole("checkbox", { name: /use a browser on this computer/ }));
    expect(sent().slice(1)).toEqual([{ sites: "github.com", visible: true, app: "" }, { sites: "github.com", visible: false, app: "" }, null]);
  });

  it("is the one that the owner chooses, of those that are installed", async () => {
    const saved = { sites: "github.com", visible: true, app: "" };
    const running = { ...STANDALONE_OFF, phase: "running", enabled: true, localNode: true, localNodeName: PC.name, browser: saved };
    const browsers = [{ id: "edge", name: "Microsoft Edge" }, { id: "brave", name: "Brave" }];
    const fake = signedIn().on("standalone_status", running).route("GET /api/v1/nodes", [PC]).route("GET /api/v1/agent/nodes/n1/workspaces", listing({ available: true, browsers }));
    fake.on("standalone_set_browser", (args: { browser?: unknown }) => fake.emit("lycosa://standalone", { ...running, browser: args.browser }));
    renderApp(fake);
    const user = userEvent.setup();
    await openPage("This computer");
    const choice = await screen.findByRole("combobox", { name: "Browser that agents use" });
    await waitFor(() => expect(within(choice).getAllByRole("option").map((o) => o.textContent)).toEqual(["Automatic (Microsoft Edge)", "Microsoft Edge", "Brave"]));
    await user.selectOptions(choice, "Brave");
    expect(fake.called("standalone_set_browser")[0]!.args).toEqual({ browser: { ...saved, app: "brave" } });
    await waitFor(() => expect(choice).toHaveValue("brave"));
    await user.selectOptions(choice, "auto");
    expect(fake.called("standalone_set_browser")[1]!.args).toEqual({ browser: saved });
  });

  it("is said in what a bot may do, and can be taken from one bot", async () => {
    let saved: unknown;
    const fake = withBots(bot({ settings: AGENT })).route("GET /api/v1/nodes", [PC]).route("GET /api/v1/agent/nodes/n1/workspaces", listing({ available: true }))
      .route("PATCH /api/v1/bots/:id", (request: { body?: unknown }) => { saved = request.body; return bot({ settings: AGENT }); });
    const user = await openBots(fake);
    await user.click(within(await card("Support")).getByRole("button", { name: "Settings of Support" }));
    expect(await screen.findByText(/It can use a browser/)).toBeInTheDocument();
    await user.click(screen.getByRole("checkbox", { name: /Let this bot use the browser/ }));
    await waitFor(() => expect(JSON.stringify(saved)).toContain('"browser":false'));
  });
});
