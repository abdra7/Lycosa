// The pictures of web pages in the chat (ADR-084), and the question about a place (ADR-082).
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DEFAULT_CLI_SETTINGS } from "../api/cli";
import { apiError, signedIn } from "./fakeTransport";
import { openSteps, renderApp } from "./render";

const NOW = "2026-12-31T01:00:00Z";
const LINE = (n: number) => `Picture of github.com, 1280 × 720, 04:0${n}`;
const saw = (n: number) => ({ kind: "tool_result", payload: { tool: "browser_look", status: "succeeded", affected_paths: [], picture: LINE(n), picture_id: `p${n}` } });
const PLACE = { kind: "approval_requested", payload: { tool: "browser_point", approval_id: "a9", risk: "point", site: "maps.org", suggestions: [], place: { picture_id: "cut", x: 80, y: 45, width: 320, height: 180 }, arguments: { site: "maps.org", what: "drawing without a name", x: 640, y: 360, reason: "to open the station", picture: "ab", cut: "cd" } } };

async function chat(kept: string[], ...events: { kind: string; payload: Record<string, unknown> }[]) {
  const agent = { mode: "agent" as const, node_id: "n1", workspace: "/lab", cloud_consent: false };
  const session = { id: "s1", workspace_id: "w1", name: "Eyes", archived: false, node_id: null, tasks: [], created_at: NOW, settings: { ...DEFAULT_CLI_SETTINGS, agent }, agent: { session_id: "a1", mode: "agent", status: "awaiting_approval", last_error: null } };
  const fake = signedIn()
    .route("GET /api/v1/cli/workspaces", [{ id: "w1", name: "Lycosa", created_at: NOW }])
    .route("GET /api/v1/cli/workspaces/:id/sessions", [session])
    .route("GET /api/v1/agent/sessions/a1/events", events.map((e, i) => ({ ...e, seq: i + 1, created_at: NOW })))
    .route("GET /api/v1/agent/sessions/a1/pictures", { pictures: kept })
    .route("GET /api/v1/agent/sessions/a1/pictures/:id", (_: unknown, [id]: string[]) => {
      if (!kept.includes(id!)) throw apiError(404, "This picture isn't kept any more");
      return { media_type: "image/png", base64: btoa(id!) };
    });
  renderApp(fake);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "CLI" }));
  const log = await screen.findByRole("log", { name: "Transcript for Eyes" });
  return { fake, user, log };
}
const src = (id: string) => `data:image/png;base64,${btoa(id)}`;

describe("a picture of a web page in the chat", () => {
  it("stands under its line, and one that is gone is only its line", async () => {
    const { log, fake } = await chat(["p2"], saw(1), saw(2));
    await openSteps(log);
    expect(await within(log).findByRole("img", { name: LINE(2) })).toHaveAttribute("src", src("p2"));
    expect(log).toHaveTextContent(LINE(1));
    expect(within(log).getAllByRole("img", { name: /Picture of/ })).toHaveLength(1);
    expect(fake.apiCall("GET", "/api/v1/agent/sessions/a1/pictures/p1")).toHaveLength(0);
    expect(fake.apiCall("GET", "/api/v1/agent/sessions/a1/pictures")).toHaveLength(1);
  });

  it("shows the agent's mouse with its name where it clicked", async () => {
    const clicked = saw(2);
    const { log, user } = await chat(["p1", "p2"], saw(1), { ...clicked, payload: { ...clicked.payload, tool: "browser_point", mouse: { x: 320, y: 180 } } });
    await openSteps(log);
    const big = (n: number) => waitFor(() => { const found = log.querySelector<HTMLElement>(`.page-picture [aria-label="Open ${LINE(n)}"]`); expect(found).not.toBeNull(); return found!; });
    const picture = await big(2);
    const mouse = picture.querySelector<HTMLElement>(".agent-mouse")!;
    expect(mouse).toHaveTextContent("Eyes");
    expect([mouse.style.left, mouse.style.top]).toEqual(["25%", "25%"]);
    expect((await big(1)).querySelector(".agent-mouse")).toBeNull();
    await user.click(picture);
    await waitFor(() => expect(screen.getByRole("dialog").querySelector(".agent-mouse")).toHaveTextContent("Eyes"));
  });

  it("opens big, with the ones before and after it, in real size, and closes", async () => {
    const { log, user } = await chat(["p1", "p2", "p3"], saw(1), saw(2), saw(3));
    await user.click(await within(log).findByRole("button", { name: `Open ${LINE(2)}` }));
    const view = screen.getByRole("dialog", { name: LINE(2) });
    expect(view).toHaveTextContent("2 of 3");
    await user.click(within(view).getByRole("button", { name: "Next" }));
    expect(await within(view).findByRole("img")).toHaveAttribute("src", src("p3"));
    expect(within(view).getByRole("button", { name: "Next" })).toBeDisabled();
    await user.keyboard("{ArrowLeft}{ArrowLeft}{ArrowLeft}");
    expect(view).toHaveTextContent("1 of 3");
    await user.click(within(view).getByRole("button", { name: "Show in real size" }));
    expect(within(view).getByRole("button", { name: "Fit to the window" })).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("is saved where the user chooses, and copied", async () => {
    const { log, user, fake } = await chat(["p1"], saw(1));
    fake.on("save_picture", true);
    const write = vi.fn(async () => {});
    vi.stubGlobal("ClipboardItem", class { constructor(public items: Record<string, Blob>) {} });
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { write } });
    await user.click(await within(log).findByRole("button", { name: `Open ${LINE(1)}` }));
    await user.click(screen.getByRole("button", { name: "Save…" }));
    expect(await screen.findByText("Picture saved")).toBeInTheDocument();
    expect(fake.called("save_picture")[0]!.args).toEqual({ line: LINE(1), base64: btoa("p1") });
    await user.click(screen.getByRole("button", { name: "Copy" }));
    expect(await screen.findByText("Picture copied")).toBeInTheDocument();
    expect(write).toHaveBeenCalledOnce();
    vi.unstubAllGlobals();
  });
});

describe("the question about a place without a name", () => {
  it("shows the place with a ring, and never offers to stop asking", async () => {
    await chat(["cut"], PLACE);
    const card = await screen.findByRole("group", { name: "Approve click" });
    expect(card).toHaveTextContent("Click at this place on maps.org?");
    expect(card).toHaveTextContent("The agent says: “to open the station”");
    expect(await within(card).findByRole("img")).toHaveAttribute("src", src("cut"));
    const ring = card.querySelector<HTMLElement>(".place-ring")!;
    expect([ring.style.left, ring.style.top]).toEqual(["25%", "25%"]);
    await waitFor(() => expect(within(card).getByRole("button", { name: "Yes" })).toBeEnabled());
    expect(within(card).getAllByRole("button").map((b) => b.textContent)).toEqual(["Yes", "No…"]);
  });

  it("takes no yes to a picture that isn't there", async () => {
    await chat([], PLACE);
    const card = await screen.findByRole("group", { name: "Approve click" });
    expect(await within(card).findByText("This picture isn't kept any more.")).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Yes" })).toBeDisabled();
    expect(within(card).getByRole("button", { name: "No…" })).toBeEnabled();
  });
});
