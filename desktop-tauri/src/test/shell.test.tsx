// The frame around every page: top bar, search, cards at the right, notices (Sprint 26, A1).
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { FakeTransport, signedIn, STANDALONE_OFF } from "./fakeTransport";
import { openPage, renderApp } from "./render";

const ctrl = (key: string, code: string) => fireEvent.keyDown(document.activeElement ?? window, { key, code, ctrlKey: true });
const here = (name: string) => expect(screen.getByRole("button", { name })).toHaveAttribute("aria-current", "page");
const started = () => screen.findByRole("navigation", { name: "Sections" });
beforeEach(() => localStorage.clear());

describe("the top bar", () => {
  it("goes back and forward through the pages, and a new one ends the way forward", async () => {
    renderApp(signedIn());
    await started();
    const user = userEvent.setup();
    const [back, forward] = ["Go back", "Go forward"].map((name) => screen.getByRole("button", { name })) as [HTMLElement, HTMLElement];
    expect(back).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "CLI" }));
    await user.click(screen.getByRole("button", { name: "CLI" })); // the same page is no step
    await user.click(screen.getByRole("button", { name: "Knowledge" }));
    await user.click(back);
    here("CLI");
    await user.click(back);
    here("Nodes");
    expect(back).toBeDisabled();
    await user.click(forward);
    here("CLI");
    await user.click(screen.getByRole("button", { name: "Bots" }));
    expect(forward).toBeDisabled();
  });

  it("has the buttons of the window only where the system draws none", async () => {
    const first = renderApp(signedIn().on("window_frame", { ownTitleBar: false, maximized: false }));
    await started();
    expect(screen.queryByRole("button", { name: "Minimize" })).toBeNull();
    first.unmount();
    const fake = signedIn().on("window_frame", { ownTitleBar: true, maximized: false });
    renderApp(fake);
    const user = userEvent.setup();
    for (const name of ["Minimize", "Maximize", "Close"]) await user.click(await screen.findByRole("button", { name }));
    expect(fake.called("window_action").map((c) => c.args["action"])).toEqual(["minimize", "toggle_maximize", "close"]);
    fake.on("window_frame", { ownTitleBar: true, maximized: true });
    act(() => { window.dispatchEvent(new Event("resize")); });
    expect(await screen.findByRole("button", { name: "Restore" })).toBeInTheDocument();
  });

  it("moves the window between its buttons, never from a button", async () => {
    const fake = signedIn().on("window_frame", { ownTitleBar: true, maximized: false });
    renderApp(fake);
    await screen.findByRole("button", { name: "Minimize" });
    fireEvent.mouseDown(screen.getByRole("button", { name: /^Search/ }), { button: 0, detail: 1 });
    expect(fake.called("window_action")).toHaveLength(0);
    const bar = screen.getByRole("banner", { name: "Application header" });
    fireEvent.mouseDown(bar, { button: 0, detail: 1 });
    fireEvent.mouseDown(bar, { button: 0, detail: 2 });
    fireEvent.doubleClick(bar, { button: 0 });
    expect(fake.called("window_action").map((c) => c.args["action"])).toEqual(["drag", "toggle_maximize"]);
  });

  it("can close Lycosa while it starts, and with a dialog open", async () => {
    const first = new FakeTransport().on("window_frame", { ownTitleBar: true, maximized: false })
      .on("session_restore", { session: { profiles: [], activeId: null, keychainPersistent: true }, principal: null, unreachable: false })
      .on("standalone_status", STANDALONE_OFF);
    const start = renderApp(first);
    await screen.findByRole("button", { name: "Use another computer" });
    fireEvent.mouseDown(document.querySelector(".waiting-page")!, { button: 0, detail: 1, clientY: 20 });
    fireEvent.mouseDown(document.querySelector(".waiting-page")!, { button: 0, detail: 1, clientY: 300 });
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(first.called("window_action").map((c) => c.args["action"])).toEqual(["drag", "close"]);
    start.unmount();
    renderApp(signedIn().on("window_frame", { ownTitleBar: true, maximized: false }));
    await started();
    ctrl("k", "KeyK");
    expect(screen.getByRole("dialog", { name: "Search" }).contains(screen.getByRole("button", { name: "Close" }))).toBe(false);
  });
});

describe("the search", () => {
  const full = () => signedIn()
    .route("GET /api/v1/cli/workspaces", [{ id: "w9", name: "Weekly report" }])
    .route("GET /api/v1/bots", []).route("GET /api/v1/bots/groups", [])
    .route("GET /api/v1/cli/search", [{ kind: "session", place_id: "w1", session_id: "s1", chat: "Plain", place: "Lab", mine: true, text: "the weekly numbers", at: "2027-01-01T00:00:00Z" }]);
  const options = () => screen.getAllByRole("option").map((o) => o.textContent);

  it("opens with Ctrl + K, on an Arabic keyboard too, and goes to a page with the keyboard alone", async () => {
    renderApp(full());
    await started();
    const user = userEvent.setup();
    ctrl("ن", "KeyK");
    expect(screen.getByRole("combobox")).toHaveFocus();
    await user.keyboard("know");
    expect(screen.getByRole("option", { selected: true })).toHaveTextContent("Knowledge");
    await user.keyboard("{Enter}");
    expect(screen.queryByRole("dialog", { name: "Search" })).toBeNull();
    here("Knowledge");
  });

  it("finds settings by what they are for, things by name, and words in chats", async () => {
    renderApp(full());
    await started();
    const user = userEvent.setup();
    ctrl("k", "KeyK");
    await user.keyboard("audit");
    expect(options()).toEqual(["AdminSettings"]);
    await user.clear(screen.getByRole("combobox"));
    await user.keyboard("weekly");
    expect(await screen.findByRole("option", { name: /^Weekly report/ })).toHaveTextContent("Workflow");
    expect(await screen.findByRole("option", { name: /the weekly numbers/ })).toHaveTextContent("Lab · Plain");
  });

  it("goes round with the arrows, closes with Escape and gives the focus back", async () => {
    renderApp(full());
    await started();
    const user = userEvent.setup();
    screen.getByRole("button", { name: "Bots" }).focus();
    ctrl("k", "KeyK");
    await user.keyboard("{ArrowUp}");
    const last = screen.getAllByRole("option").at(-1)!;
    expect(last).toHaveAttribute("aria-selected", "true");
    // more is found above it, and the same one stays chosen
    await screen.findByRole("option", { name: /^Weekly report/ });
    expect(screen.getByRole("option", { selected: true })).toHaveTextContent(last.textContent!);
    await user.keyboard("{ArrowDown}");
    expect(screen.getAllByRole("option")[0]).toHaveAttribute("aria-selected", "true");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Search" })).toBeNull();
    expect(screen.getByRole("button", { name: "Bots" })).toHaveFocus();
  });

  it("does things: the left bar goes", async () => {
    renderApp(full());
    await started();
    const user = userEvent.setup();
    ctrl("k", "KeyK");
    await user.keyboard("left bar{Enter}");
    expect(screen.queryByRole("navigation", { name: "Sections" })).toBeNull();
    ctrl("k", "KeyK");
    await user.keyboard("zzz");
    expect(await screen.findByText("Nothing found.")).toBeInTheDocument();
  });
});

describe("the cards at the right", () => {
  const wide = (matches: boolean) => vi.stubGlobal("matchMedia", () => ({ matches, addEventListener: () => {}, removeEventListener: () => {} }));

  it("lie over the page in a narrow window, only when they are called", async () => {
    wide(false);
    renderApp(signedIn());
    await started();
    expect(screen.queryByRole("complementary", { name: "Details" })).toBeNull();
    ctrl("j", "KeyJ");
    expect(screen.getByRole("complementary", { name: "Details" })).toHaveClass("over");
    ctrl("j", "KeyJ");
    expect(screen.queryByRole("complementary", { name: "Details" })).toBeNull();
    vi.unstubAllGlobals();
  });

  it("stand beside it in a wide one, until he hides them, also the next time", async () => {
    wide(true);
    const first = renderApp(signedIn());
    await started();
    expect(screen.getByRole("complementary", { name: "Details" })).not.toHaveClass("over");
    expect(screen.getByRole("complementary", { name: "Details" })).toHaveTextContent("Home lab");
    ctrl("j", "KeyJ");
    first.unmount();
    renderApp(signedIn());
    await started();
    expect(screen.queryByRole("complementary", { name: "Details" })).toBeNull();
    vi.unstubAllGlobals();
  });
});

describe("the notice of the system", () => {
  const ask = (id: string, who: string) => ({ session_id: `g-${id}`, kind: "agent", place_id: "w1", chat_id: "a1", who, place: "Shop", folder: "", computer: null, expires_at: null, event: { seq: 1, kind: "question", payload: { question_id: id, question: "secret", options: [] }, created_at: "2027-01-01T00:00:00Z" } });

  it("comes once for each question, with who waits and nothing else", async () => {
    let list = [ask("q1", "Writer")];
    const fake = signedIn().route("GET /api/v1/agent/asks", () => list);
    renderApp(fake);
    await waitFor(() => expect(fake.called("notify_waiting").map((c) => c.args)).toEqual([{ who: "Writer" }]));
    list = [ask("q1", "Writer"), ask("q2", "Coder")];
    act(() => fake.emit("lycosa://events", { type: "event", event: { type: "asks.changed", ts: "", data: {} } }));
    await waitFor(() => expect(fake.called("notify_waiting").map((c) => c.args)).toEqual([{ who: "Writer" }, { who: "Coder" }]));
    await openPage("Knowledge");
    expect(fake.called("notify_waiting")).toHaveLength(2);
    expect(within(screen.getByRole("navigation", { name: "Sections" })).getByRole("button", { name: "Workflows" })).toHaveAccessibleDescription("Waits for you");
  });
});
