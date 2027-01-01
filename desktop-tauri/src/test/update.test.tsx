// A new version of Lycosa: said on every page, and never installed without a click (ADR-094).
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { working } from "../features/update/UpdateCard";
import type { UpdateStatus, Work } from "../state/update";
import { signedIn } from "./fakeTransport";
import { openPage, renderApp } from "./render";

const STATUS: UpdateStatus = { phase: "found", version: "0.11.1", notes: "**Faster** chats", got: 0, total: null, byHand: false, lookedAt: Date.now() };
const NEWEST: UpdateStatus = { ...STATUS, phase: "none", version: null, notes: null };

beforeEach(() => { localStorage.clear(); vi.useFakeTimers({ shouldAdvanceTime: true }); });
afterEach(() => { vi.useRealTimers(); });

/** A Rust side with a new version. `work`: what works on this computer, which a test can change. */
function start(more: Partial<UpdateStatus> = {}, work: Work | null = {}) {
  const state = { work, now: { ...STATUS, ...more } };
  const put = (next: Partial<UpdateStatus>) => { state.now = { ...state.now, ...next }; return state.now; };
  const fake = signedIn().on("app_info", { version: "0.11.0", os: "windows", standaloneAvailable: true }).on("open_lycosa_page", true)
    .on("update_status", NEWEST).on("update_look", () => state.now).on("update_get", () => put({ phase: "ready" })).on("update_work", () => state.work);
  renderApp(fake);
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
  return { fake, user, state, card: () => screen.findByRole("region", { name: "Update" }), press: async (name: string) => user.click(within(await screen.findByRole("region", { name: "Update" })).getByRole("button", { name })) };
}
const gone = () => waitFor(() => expect(screen.queryByRole("region", { name: "Update" })).not.toBeInTheDocument());

describe("the card of a new version", () => {
  it("says what is new and that there is no way back, and updates with one click", async () => {
    const { fake, card, press } = start();
    expect(await card()).toHaveTextContent("Lycosa 0.11.1 is here");
    expect(await card()).toHaveTextContent("Faster chats");
    expect(await card()).toHaveTextContent("You have 0.11.0. You can't go back to an older version afterwards.");
    expect(fake.called("update_get")).toHaveLength(0);
    await press("Update now");
    await waitFor(() => expect(fake.called("update_install")).toHaveLength(1));
  });

  it("goes with Later, and comes back when the user looks himself", async () => {
    const { user, card, press } = start();
    await card();
    await press("Later");
    await gone();
    await openPage("About");
    expect(screen.getByText(/0\.11\.1 is here · looked at \d\d:\d\d/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Check for updates" }));
    expect(await card()).toHaveTextContent("Lycosa 0.11.1 is here");
  });

  it("stops nothing that works: it waits until all of it is done", async () => {
    const { fake, state, card, press } = start({}, { agents: 2, workflows: 1, groups: 0 });
    await card();
    await press("Update now");
    await waitFor(async () => expect(await card()).toHaveTextContent("2 agents and 1 workflow work now. The update closes Lycosa."));
    await press("When they are done");
    state.work = { agents: 1 };
    await act(() => vi.advanceTimersByTimeAsync(11_000));
    expect(await card()).toHaveTextContent("1 agent works now. The update starts when nothing works any more");
    // and a message that isn't sent yet would be lost
    const box = document.body.appendChild(document.createElement("textarea"));
    box.value = "half a message";
    state.work = { agents: 0 };
    await act(() => vi.advanceTimersByTimeAsync(11_000));
    expect(fake.called("update_install")).toHaveLength(0);
    box.remove();
    await act(() => vi.advanceTimersByTimeAsync(11_000));
    expect(fake.called("update_install")).toHaveLength(1);
  });

  it("asks again when the work ends before the user said anything", async () => {
    const { fake, state, card, press } = start({}, { agents: 1 });
    await card();
    await press("Update now");
    await waitFor(async () => expect(await card()).toHaveTextContent("1 agent works now."));
    state.work = {};
    await act(() => vi.advanceTimersByTimeAsync(11_000));
    expect(await card()).toHaveTextContent("Lycosa 0.11.1 is ready");
    expect(fake.called("update_install")).toHaveLength(0);
    await press("Update now");
    await waitFor(() => expect(fake.called("update_install")).toHaveLength(1));
  });

  it("says when it can't see what works, and lets the user decide", async () => {
    const { fake, card, press } = start({}, null);
    await card();
    await press("Update now");
    await waitFor(async () => expect(await card()).toHaveTextContent("can't see whether something works now"));
    expect(fake.called("update_install")).toHaveLength(0);
    await press("Update now");
    await waitFor(() => expect(fake.called("update_install")).toHaveLength(1));
  });

  it("shows the download, which can be stopped", async () => {
    const { fake, card, press } = start();
    fake.on("update_get", () => new Promise(() => {}));
    await card();
    await press("Update now");
    act(() => fake.emit("lycosa://update", { ...STATUS, phase: "getting", got: 88_000_000, total: 190_000_000 }));
    expect(await card()).toHaveTextContent("Getting Lycosa 0.11.1");
    expect(await card()).toHaveTextContent("88 of 190 MB");
    expect(within(await card()).getByRole("progressbar", { name: "Downloaded" })).toHaveAttribute("aria-valuenow", "88000000");
    await press("Stop");
    expect(fake.called("update_stop")).toHaveLength(1);
  });

  it("says why it didn't work, with another way", async () => {
    const { fake, card, press } = start();
    fake.on("update_get", () => { throw { kind: "internal", message: "The file doesn't have the signature of Lycosa's releases, so it was thrown away." }; });
    await card();
    await press("Update now");
    expect(await within(await card()).findByRole("alert")).toHaveTextContent("so it was thrown away");
    await press("Open the page of the new version");
    expect(fake.called("open_lycosa_page")[0]!.args["url"]).toBe("https://github.com/abdra7/Lycosa/releases/latest");
  });

  it("only leads to the page where the app can't change itself", async () => {
    localStorage.setItem("lycosa_updates", JSON.stringify({ get: true }));
    const { fake, card } = start({ byHand: true });
    expect(await card()).toHaveTextContent("This Lycosa can't update itself");
    expect(within(await card()).queryByRole("button", { name: "Update now" })).not.toBeInTheDocument();
    expect(fake.called("update_get")).toHaveLength(0);
  });
});

describe("the settings", () => {
  it("nothing is asked from the internet when the user doesn't want it", async () => {
    localStorage.setItem("lycosa_updates", JSON.stringify({ look: false }));
    const { fake, user } = start();
    await openPage("About");
    await act(() => vi.advanceTimersByTimeAsync(7 * 60 * 60_000));
    expect(fake.called("update_look")).toHaveLength(0);
    expect(screen.getByRole("checkbox", { name: "Get them by itself. Installing still asks." })).toBeDisabled();
    await user.click(screen.getByRole("checkbox", { name: "Look for updates by itself" }));
    await waitFor(() => expect(fake.called("update_look")).toHaveLength(1));
  });

  it("gets a new version by itself when the user wants it, and still asks", async () => {
    const { fake, user, card, press } = start();
    await card();
    await press("Later");
    await openPage("About");
    await user.click(screen.getByRole("checkbox", { name: "Get them by itself. Installing still asks." }));
    await waitFor(async () => expect(await card()).toHaveTextContent("Lycosa 0.11.1 is ready"));
    expect(fake.called("update_install")).toHaveLength(0);
    expect(JSON.parse(localStorage.getItem("lycosa_updates")!)).toEqual({ look: true, get: true });
  });

  it("says nothing by itself without internet, and says it when the user looks", async () => {
    const { fake, user } = start(NEWEST);
    fake.on("update_look", () => { throw { kind: "internal", message: "GitHub can't be reached." }; });
    await openPage("About");
    await act(() => vi.advanceTimersByTimeAsync(7 * 60 * 60_000));
    expect(screen.queryByText("GitHub can't be reached.")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Check for updates" }));
    expect(await screen.findByText("GitHub can't be reached.")).toBeInTheDocument();
  });
});

it("names what works in words", () => {
  expect(working({ agents: 1 })).toBe("1 agent works now.");
  expect(working({ downloads: 2 })).toBe("2 model downloads work now.");
  expect(working({ agents: 2, workflows: 1, groups: 1 })).toBe("2 agents, 1 workflow and 1 group work now.");
});
