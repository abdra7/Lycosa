// The left bar on every page: three states, kept on this computer (Sprint 26, A1).
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { signedIn } from "./fakeTransport";
import { openPage, renderApp } from "./render";

const bar = () => screen.queryByRole("navigation", { name: "Sections" });
const press = (init: object) => fireEvent.keyDown(window, { ctrlKey: true, ...init });

describe("the left bar", () => {
  beforeEach(() => localStorage.removeItem("lycosa_left_bar"));

  it("starts with icons, and one button goes through its three states", async () => {
    renderApp(signedIn());
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Show the names in the left bar" }));
    expect(bar()).toHaveClass("open");
    await user.click(screen.getByRole("button", { name: "Hide the left bar" }));
    expect(bar()).toBeNull();
    await user.click(screen.getAllByRole("button", { name: "Show the left bar" })[0]!);
    expect(bar()).toHaveClass("icons");
  });

  it("goes and comes back the way it was with Ctrl + \\, on an Arabic keyboard too", async () => {
    renderApp(signedIn());
    await userEvent.setup().click(await screen.findByRole("button", { name: "Show the names in the left bar" }));
    press({ key: "\\", code: "Backslash" });
    expect(bar()).toBeNull();
    press({ key: "ذ", code: "Backslash" });
    expect(bar()).toHaveClass("open");
    fireEvent.keyDown(window, { key: "\\", code: "Backslash" }); // typed in a text
    expect(bar()).toHaveClass("open");
  });

  it("is still hidden at the next start, and a click on the edge brings it back", async () => {
    const first = renderApp(signedIn());
    await screen.findByRole("navigation", { name: "Sections" });
    press({ key: "\\", code: "Backslash" });
    first.unmount();
    renderApp(signedIn());
    const edge = (await screen.findAllByRole("button", { name: "Show the left bar" })).find((b) => b.className === "bar-edge")!;
    expect(bar()).toBeNull();
    fireEvent.click(edge);
    expect(bar()).toBeInTheDocument();
  });

  it("shows itself while the mouse is on the edge, and goes again", async () => {
    renderApp(signedIn());
    await screen.findByRole("navigation", { name: "Sections" });
    press({ key: "\\", code: "Backslash" });
    fireEvent.mouseEnter(document.querySelector(".bar-edge")!);
    expect(bar()).toHaveClass("over");
    fireEvent.mouseLeave(bar()!);
    await waitFor(() => expect(bar()).toBeNull());
  });

  it("gets wider with the arrow keys, but only as far as it should", async () => {
    renderApp(signedIn());
    await userEvent.setup().click(await screen.findByRole("button", { name: "Show the names in the left bar" }));
    const edge = screen.getByRole("separator", { name: "Width of the left bar" });
    expect(edge).toHaveAttribute("aria-valuenow", "248");
    for (let i = 0; i < 10; i++) fireEvent.keyDown(edge, { key: "ArrowRight" });
    expect(edge).toHaveAttribute("aria-valuenow", "320");
    expect(JSON.parse(localStorage.getItem("lycosa_left_bar")!)).toMatchObject({ state: "open", width: 320 });
  });

  it("is not broken by what somebody wrote into the storage", async () => {
    localStorage.setItem("lycosa_left_bar", '{"state":"gone","width":"wide"}');
    renderApp(signedIn());
    expect(await screen.findByRole("navigation", { name: "Sections" })).toHaveClass("icons");
  });

  it("marks the page where somebody waits, in words too", async () => {
    const ask = { session_id: "g1", kind: "agent", place_id: "w1", chat_id: "a1", who: "Writer", place: "Shop", folder: "", computer: null, expires_at: null, event: { seq: 1, kind: "question", payload: { question_id: "q1", question: "Which?", options: [] }, created_at: "2027-01-01T00:00:00Z" } };
    renderApp(signedIn().route("GET /api/v1/agent/asks", [ask]));
    const there = () => within(bar()!);
    await waitFor(() => expect(there().getByRole("button", { name: "Workflows" })).toHaveAccessibleDescription("Waits for you"));
    expect(there().getByRole("button", { name: "Nodes" })).not.toHaveAccessibleDescription("Waits for you");
  });

  it("has the spider between the pages and Settings; without a voice model a click opens its settings", async () => {
    renderApp(signedIn());
    const spider = await screen.findByRole("button", { name: "Prince, the voice assistant" });
    expect(spider.querySelector(".spider")).toHaveAttribute("data-motion", "idle");
    await waitFor(() => { fireEvent.click(spider); expect(screen.getByRole("heading", { name: "Voice assistant" })).toBeInTheDocument(); });
    await openPage("Appearance");
    expect(await screen.findByRole("heading", { name: "Appearance" })).toBeInTheDocument();
  });
});
