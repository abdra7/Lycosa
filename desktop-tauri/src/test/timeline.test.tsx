// What a user reads in the timeline of an agent (Sprint 21, F-13).
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { DEFAULT_CLI_SETTINGS, type CliSession } from "../api/cli";
import { signedIn } from "./fakeTransport";
import { openSteps, renderApp } from "./render";

const NOW = "2026-12-26T07:00:00Z";
const session = (changes: Partial<CliSession> = {}): CliSession => ({ id: "s1", workspace_id: "w1", name: "Searcher", archived: false, node_id: null, settings: DEFAULT_CLI_SETTINGS, tasks: [], agent: null, created_at: NOW, ...changes });
const open = async (one: CliSession, more: (fake: ReturnType<typeof signedIn>) => void) => {
  const fake = signedIn().route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lycosa", created_at: NOW }]).route("GET /api/v1/cli/workspaces/:id/sessions", [one]);
  more(fake);
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "CLI" }));
  return { fake, user };
};

describe("the timeline", () => {
  const steps = async (...events: { kind: string; payload: Record<string, unknown> }[]) => {
    const settings = { ...DEFAULT_CLI_SETTINGS, agent: { mode: "agent" as const, node_id: "n1", workspace: "/lab", cloud_consent: false } };
    await open(session({ settings, agent: { session_id: "a1", mode: "agent", status: "awaiting_approval", last_error: null } }), (fake) =>
      fake.route("GET /api/v1/agent/sessions/a1/events", events.map((e, i) => ({ ...e, seq: i + 1, created_at: NOW }))));
    const log = await screen.findByRole("log", { name: "Transcript for Searcher" });
    await waitFor(() => expect(log.querySelector(".steps-head, .cli-approval")).not.toBeNull());
    if (log.querySelector(".steps-head")) await openSteps(log);
    return log;
  };
  const SEARCH = "mcp__lycosa_web__web_search";

  it("says web search, the words, and which engine answered", async () => {
    const log = await steps(
      { kind: "tool_call", payload: { tool: SEARCH, arguments: { query: "ferry times" }, risk: "external" } },
      { kind: "tool_result", payload: { tool: SEARCH, status: "succeeded", engine: "Parallel", affected_paths: [] } },
    );
    expect(log).toHaveTextContent("web search ferry times");
    expect(log).toHaveTextContent("web search: results from Parallel");
    expect(log).not.toHaveTextContent(/mcp__|[{}]/);
  });

  it("asks in words, and shows everything that will be sent", async () => {
    const log = await steps({ kind: "approval_requested", payload: { tool: "mcp__lycosa_web__web_fetch", approval_id: "p1", arguments: { url: "https://example.org/a?b=1" }, risk: "external" } });
    expect(screen.getByRole("group", { name: "Approve web page" })).toHaveTextContent("Approve web page?");
    expect(log).toHaveTextContent("https://example.org/a?b=1");
    expect(log).not.toHaveTextContent("mcp__");
  });

  it("names another server's tool with its server, and its values without JSON", async () => {
    const log = await steps(
      { kind: "tool_call", payload: { tool: "mcp__github__create_issue", arguments: { title: "Bug", labels: ["a", "b"], body: "first\nsecond" }, risk: "external" } },
      { kind: "tool_result", payload: { tool: "mcp__github__create_issue", status: "failed", error: "no access", affected_paths: [] } },
      { kind: "tool_call", payload: { tool: "read_file", arguments: { path: "notes.txt" }, risk: "read" } },
    );
    expect(log).toHaveTextContent('create issue (github) title: Bug · labels: ["a","b"] · body: first…');
    expect(log).toHaveTextContent("create issue (github): no access");
    expect(log).toHaveTextContent("read_file notes.txt");
  });

  const asks = (tool: string, args: Record<string, unknown>, suggestions: string[] = []) =>
    ({ kind: "approval_requested", payload: { tool, approval_id: "p1", arguments: { site: "github.com", ...args }, site: "github.com", risk: "browser", suggestions } });

  it("asks for a click with the website and the button, and offers not to ask again only when that is allowed", async () => {
    await steps(asks("browser_click", { ref: "e5", what: 'button "Star"' }, ["browser_click@github.com"]));
    const card = screen.getByRole("group", { name: "Approve click" });
    expect(card).toHaveTextContent('Click this on github.com?button "Star"');
    expect(card).not.toHaveTextContent(/e5|browser_/);
    expect(within(card).getByRole("button", { name: "Yes, and don't ask again for clicks on github.com" })).toBeEnabled();
  });

  it("has no such offer for a button that buys", async () => {
    await steps(asks("browser_click", { ref: "e5", what: 'button "Buy now"' }));
    const card = screen.getByRole("group", { name: "Approve click" });
    expect(card).toHaveTextContent("this always asks");
    expect(within(card).getAllByRole("button").map((b) => b.textContent)).toEqual(["Yes", "No…"]);
  });

  it("asks for a click at a place what it asks for a click on the button there", async () => {
    const place = { x: 640, y: 360, reason: "to star it", picture: "ab".repeat(32), what: 'button "Star"' };
    const asked = asks("browser_point", place, ["browser_click@github.com"]);
    await steps({ ...asked, payload: { ...asked.payload, risk: "point" } });
    const card = screen.getByRole("group", { name: "Approve click" });
    expect(card).toHaveTextContent('Click this on github.com?button "Star"Lycosa can\'t undo what a website does after a click.');
    expect(card).not.toHaveTextContent(/640|abab|browser_/);
    expect(within(card).getByRole("button", { name: "Yes, and don't ask again for clicks on github.com" })).toBeEnabled();
  });

  it("shows every field with its whole text in one question", async () => {
    const long = `${"a".repeat(300)}\nthe end`;
    await steps(asks("browser_fill", { fields: [{ ref: "e1", text: "Sara" }, { ref: "e2", text: long }, { ref: "e3", text: "" }], what: ['textbox "Name"', 'textbox "Message"', 'textbox "Note"'] }));
    const card = screen.getByRole("group", { name: "Approve fill in" });
    expect(card).toHaveTextContent('Fill in these fields on github.com?field "Name"Sara');
    expect(card).toHaveTextContent("the end");
    expect(card).toHaveTextContent('field "Note"(empty)');
  });

  it("asks with the whole address before another website, and sends the answer", async () => {
    let sent: unknown;
    const settings = { ...DEFAULT_CLI_SETTINGS, agent: { mode: "agent" as const, node_id: "n1", workspace: "/lab", cloud_consent: false } };
    const url = `https://example.org/${"x".repeat(200)}?secret=1`;
    const { user } = await open(session({ settings, agent: { session_id: "a1", mode: "agent", status: "awaiting_approval", last_error: null } }), (fake) =>
      fake.route("GET /api/v1/agent/sessions/a1/events", [{ ...asks("browser_open", { url, site: "example.org", what: url }, ["browser_open@example.org"]), seq: 1, created_at: NOW }])
        .route("POST /api/v1/agent/sessions/:id/approvals/:approval", (request: { body?: unknown }) => { sent = request.body; return {}; }));
    const card = await screen.findByRole("group", { name: "Approve open website" });
    expect(card).toHaveTextContent("Open example.org?");
    expect(card).toHaveTextContent(url);
    await user.click(within(card).getByRole("button", { name: "Yes, and don't ask again for opening pages on example.org" }));
    await waitFor(() => expect(JSON.stringify(sent)).toContain('"remember":true'));
  });

  it("says the steps in the browser in words", async () => {
    const log = await steps(
      { kind: "tool_call", payload: { tool: "browser_open", arguments: { url: "https://github.com/x", site: "github.com", what: "https://github.com/x" }, risk: "browser" } },
      { kind: "tool_call", payload: { tool: "browser_click", arguments: { ref: "e5", site: "github.com", what: 'link "Issues"' }, risk: "browser" } },
      { kind: "tool_result", payload: { tool: "browser_click", status: "succeeded", affected_paths: [] } },
      { kind: "approval_decided", payload: { decision: "approve", saved_rules: ["browser_click@github.com"] } },
    );
    expect(log).toHaveTextContent("open website https://github.com/x");
    expect(log).toHaveTextContent('click link "Issues" on github.com');
    expect(log).toHaveTextContent("won't ask again for clicks on github.com");
    expect(log).not.toHaveTextContent(/browser_|e5/);
  });

  it("says that the model saw the page, with the website, the size and the time", async () => {
    const log = await steps(
      { kind: "tool_call", payload: { tool: "browser_look", arguments: {}, risk: "look" } },
      { kind: "tool_result", payload: { tool: "browser_look", status: "succeeded", affected_paths: [], picture: "Picture of github.com, 1280 × 720, 03:12" } },
    );
    expect(log).toHaveTextContent("look at website: Picture of github.com, 1280 × 720, 03:12");
    expect(log).not.toHaveTextContent(/browser_|[{}]/);
  });

  it("says a click at a place and a scroll in words", async () => {
    const log = await steps(
      { kind: "tool_call", payload: { tool: "browser_scroll", arguments: { way: "down" }, risk: "look" } },
      { kind: "tool_call", payload: { tool: "browser_point", arguments: { x: 1, y: 2, reason: "r", picture: "ab", site: "github.com", what: 'link "Issues"' }, risk: "point" } },
      { kind: "tool_result", payload: { tool: "browser_point", status: "succeeded", affected_paths: [], picture: "Picture of github.com, 1280 × 720, 03:12" } },
    );
    expect(log).toHaveTextContent("scroll down");
    expect(log).toHaveTextContent('click link "Issues" on github.com');
    expect(log).toHaveTextContent("click: Picture of github.com, 1280 × 720, 03:12");
    expect(log).not.toHaveTextContent(/browser_|[{}]/);
  });

  it("says in one sentence that a model can't see", async () => {
    const log = await steps(
      { kind: "tool_call", payload: { tool: "browser_look", arguments: {}, risk: "look" } },
      { kind: "blind", payload: { message: "This model can't see pictures: its provider refused one." } },
    );
    expect(log).toHaveTextContent("This model can't see pictures: its provider refused one.");
  });
});
