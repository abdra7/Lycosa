// What waits for the user finds him on every page (ADR-093).
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DEFAULT_CLI_SETTINGS, type CliSession } from "../api/cli";
import type { Ask } from "../api/types";
import { fits } from "../features/asks/AskCards";
import { signedIn } from "./fakeTransport";
import { renderApp } from "./render";

const at = (minutes: number) => new Date(Date.now() + minutes * 60_000).toISOString();
const ask = (id: string, payload: object, more: Partial<Ask> = {}): Ask => ({
  session_id: `g-${id}`, kind: "agent", place_id: "w1", chat_id: "a1", who: "Writer", place: "Shop", folder: "C:\\Work\\site", computer: "ABD-PC",
  event: { seq: 3, kind: "approval_requested", payload: { approval_id: id, ...payload }, created_at: at(-1) }, expires_at: at(8.5), ...more,
});
const COMMAND = ask("p1", { tool: "run_command", risk: "command", arguments: { command: "npm run build" }, cwd: ".", shell: "powershell", suggestions: ["npm run *"] });
const SEND = ask("p2", { tool: "browser_click", risk: "browser", arguments: { site: "example.com", what: 'button "Send"' }, suggestions: [] }, { kind: "bot", place_id: "b1", chat_id: "c1", who: "Report Bot", place: "" });
const EDIT = ask("p3", { tool: "edit_files", risk: "write", arguments: { edits: ["app.ts", "main.ts", "b.ts"].map((path) => ({ path, old_text: "a\n".repeat(20), new_text: "b" })) } }, { kind: "group", place_id: "t1", chat_id: null, who: "Coder", place: "Team" });
const QUESTION = ask("q1", {}, { kind: "session", place_id: "w1", chat_id: "s1", who: "Planner", place: "Lab", expires_at: null, event: { seq: 1, kind: "question", payload: { question_id: "q1", question: "Which language should the report have?", options: [] }, created_at: at(-1) } });

async function open(list: Ask[]) {
  const state = { list };
  const fake = signedIn().route("GET /api/v1/agent/asks", () => state.list)
    .route("POST /api/v1/agent/sessions/:id/approvals/:approval", (_: unknown, [, approval]: string[]) => { state.list = state.list.filter((a) => a.event.payload["approval_id"] !== approval); return {}; });
  renderApp(fake);
  const user = userEvent.setup();
  await screen.findByRole("button", { name: "Nodes" });
  const region = list.length ? await screen.findByRole("region", { name: "Waiting for you" }) : document.body;
  const card = () => within(screen.getByRole("region", { name: "Waiting for you" }));
  return { fake, user, state, region, card };
}
const answers = (fake: Awaited<ReturnType<typeof open>>["fake"]) => fake.apiCalls.filter((c) => c.method === "POST").map((c) => [c.path.split("/").at(-1), c.body]);

describe("the card of a question", () => {
  it("is there on a page that has nothing to do with it, and says what a yes covers", async () => {
    const { fake, user, region, card } = await open([COMMAND]);
    expect(screen.getByRole("button", { name: "Nodes" })).toHaveAttribute("aria-current", "page");
    expect(region).toHaveTextContent("Writer needs your yesShop · workflow · 9 min left");
    expect(region).toHaveTextContent("$ npm run build");
    expect(region).toHaveTextContent("in C:\\Work\\site on ABD-PC · PowerShell.");
    await user.click(card().getByRole("button", { name: "Always for npm run *" }));
    await waitFor(() => expect(answers(fake)).toEqual([["p1", { decision: "approve", remember: true }]]));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Waiting for you" })).not.toBeInTheDocument());
    expect(screen.queryByText(/for you$/)).not.toBeInTheDocument();
  });

  it("counts the minutes from when it comes, also in an app that is open for hours", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const { fake, state } = await open([]);
      await act(() => vi.advanceTimersByTimeAsync(3 * 60 * 60_000));
      state.list = [{ ...COMMAND, expires_at: at(9.9) }];
      act(() => fake.emit("lycosa://events", { type: "event", event: { type: "asks.changed", ts: "", data: {} } }));
      expect((await screen.findByText(/min left$/)).textContent).toBe("Shop · workflow · 10 min left");
    } finally { vi.useRealTimers(); }
  });

  it("comes with the event, and goes when it was answered in the chat", async () => {
    const { fake, state, card } = await open([COMMAND]);
    state.list = [COMMAND, SEND];
    act(() => fake.emit("lycosa://events", { type: "event", event: { type: "asks.changed", ts: "", data: {} } }));
    expect(await card().findByText("1 of 2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "2 wait for you" })).toBeInTheDocument();
    state.list = [SEND]; // a yes in the chat of the first one
    act(() => fake.emit("lycosa://events", { type: "event", event: { type: "asks.changed", ts: "", data: {} } }));
    await waitFor(() => expect(card().getByText("Report Bot", { selector: "b" })).toBeInTheDocument());
    expect(screen.queryByText("npm run build", { exact: false })).not.toBeInTheDocument();
  });

  it("shows one after the other, and the X only hides it", async () => {
    const { fake, user, card } = await open([COMMAND, SEND, EDIT]);
    await user.click(card().getByRole("button", { name: "The next question" }));
    expect(card().getByText(/looks like something that sends/)).toBeInTheDocument();
    expect(card().queryByRole("button", { name: /^Always/ })).not.toBeInTheDocument();
    await user.click(card().getByRole("button", { name: "No" }));
    await waitFor(() => expect(answers(fake)).toEqual([["p2", { decision: "reject" }]]));
    expect(await card().findByText("1 of 2")).toBeInTheDocument();
    await user.click(card().getByRole("button", { name: "Hide this card" }));
    await user.click(card().getByRole("button", { name: "Hide this card" }));
    expect(screen.queryByRole("region", { name: "Waiting for you" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "2 wait for you" }));
    expect(card().getByText("1 of 2")).toBeInTheDocument();
    expect(answers(fake)).toHaveLength(1);
  });

  it("takes Ctrl + Enter and Esc only while the focus is in it", async () => {
    const { fake, user, card } = await open([COMMAND, SEND]);
    await user.keyboard("{Control>}{Enter}{/Control}{Escape}");
    expect(answers(fake)).toHaveLength(0);
    card().getByRole("button", { name: "Hide this card" }).focus();
    await user.keyboard("{Control>}{Enter}{/Control}");
    await waitFor(() => expect(answers(fake)).toEqual([["p1", { decision: "approve" }]]));
    (await card().findByRole("button", { name: "Hide this card" })).focus();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(answers(fake)[1]).toEqual(["p2", { decision: "reject" }]));
  });

  it("wants a look first when it says more than fits", async () => {
    const { user, card, region } = await open([EDIT]);
    expect(region).toHaveTextContent("Change these files? 3 edits: app.ts, main.ts, b.ts");
    expect(region).toHaveTextContent("In a group every action asks, so there is no “Always”.");
    expect(card().queryByRole("button", { name: "Yes" })).not.toBeInTheDocument();
    await user.click(card().getByRole("button", { name: "Look at it first" }));
    expect(screen.getByRole("tab", { name: /Group Chat/ })).toHaveAttribute("aria-selected", "true");
  });

  it("is too late after ten minutes", async () => {
    const { card, region } = await open([{ ...COMMAND, expires_at: at(-1) }]);
    expect(region).toHaveTextContent("This question ended after 10 minutes. Nothing was done.");
    expect(card().queryByRole("button", { name: "Yes" })).not.toBeInTheDocument();
    expect(card().getByRole("button", { name: "Open the chat" })).toBeInTheDocument();
  });

  it("leads to the chat that asks, and isn't there beside it", async () => {
    const session: CliSession = { id: "s1", workspace_id: "w1", name: "Planner", archived: false, node_id: null, settings: { ...DEFAULT_CLI_SETTINGS, agent: { mode: "agent", node_id: "n1", workspace: "C:\\Work", cloud_consent: true } }, tasks: [], created_at: at(-5), agent: { session_id: "g-q1", mode: "agent", status: "awaiting_approval", asks: "question", last_error: null } };
    const { fake, user, card } = await open([QUESTION]);
    fake.route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lab", created_at: "" }]).route("GET /api/v1/cli/workspaces/:id/sessions", [session]).route("GET /api/v1/agent/sessions/:id/events", [QUESTION.event]);
    expect(card().getByText("Which language should the report have?")).toBeInTheDocument();
    await user.click(card().getByRole("button", { name: "Answer" }));
    expect(await screen.findByRole("group", { name: "The agent asks you" })).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("region", { name: "Waiting for you" })).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: "1 waits for you" })).toBeInTheDocument();
  });
});

it("knows what fits into a card", () => {
  const command = (text: string) => ({ tool: "run_command", arguments: { command: text } });
  expect([fits(command("npm run build")), fits(command("x".repeat(300))), fits(command("a\n".repeat(9)))]).toEqual([true, false, false]);
  expect(fits({ tool: "browser_point", risk: "point", place: { x: 1 }, arguments: {} })).toBe(false);
  expect(fits({ tool: "browser_fill", arguments: { what: ['textbox "Name"'], fields: [{ ref: "e1", text: "Ali" }] } })).toBe(true);
  vi.restoreAllMocks();
});
