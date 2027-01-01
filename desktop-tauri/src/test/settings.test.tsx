// Settings at the bottom of the menu, the panel, and the pages in it (ADR-079).

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { signedIn } from "./fakeTransport";
import { openPage, renderApp } from "./render";

const settings = () => screen.findByRole("button", { name: "Settings" });
const list = () => within(screen.getByRole("navigation", { name: "Settings" }));
const rows = () => list().getAllByRole("button").map((r) => r.textContent);

describe("Settings", () => {
  it("is the last entry of the left bar, and its pages are in a list beside it", async () => {
    renderApp(signedIn());
    const user = userEvent.setup();
    await settings();
    const bar = screen.getByRole("navigation", { name: "Sections" });
    expect(within(bar).getAllByRole("button").map((b) => b.textContent)).toEqual(["Nodes", "CLI", "Bots", "Workflows", "Knowledge", "Voice", "Settings"]);
    expect(screen.queryByRole("navigation", { name: "Settings" })).toBeNull();
    await user.click(await settings());
    await waitFor(() => expect(rows()).toEqual(["Appearance", "Voice assistant", "Providers", "Usage", "This computer", "Admin", "About"]));
    expect(await screen.findByRole("heading", { name: "Appearance" })).toBeInTheDocument();
  });

  it("offers This computer only where the app can run a controller", async () => {
    renderApp(signedIn().on("app_info", { version: "0.10.1", os: "linux", standaloneAvailable: false }));
    await userEvent.setup().click(await settings());
    expect(rows()).toEqual(["Appearance", "Voice assistant", "Providers", "Usage", "Admin", "About"]);
  });

  it("stays marked, goes back to the page before, and comes again where one was", async () => {
    renderApp(signedIn());
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Knowledge" }));
    expect(await settings()).not.toHaveAttribute("aria-current");
    await openPage("About");
    expect(list().getByRole("button", { name: "About" })).toHaveAttribute("aria-current", "page");
    expect(within(screen.getByRole("navigation", { name: "Sections" })).getByRole("button", { name: "Settings" })).toHaveAttribute("aria-current", "page");
    await user.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByRole("button", { name: "Knowledge" })).toHaveAttribute("aria-current", "page");
    await user.click(await settings());
    expect(list().getByRole("button", { name: "About" })).toHaveAttribute("aria-current", "page");
  });

  it("is searched with /, by what a page is for too, and Enter opens the first", async () => {
    renderApp(signedIn());
    const user = userEvent.setup();
    await user.click(await settings());
    await user.keyboard("/");
    expect(screen.getByRole("searchbox", { name: "Search settings" })).toHaveFocus();
    await user.keyboard("audit");
    expect(rows()).toEqual(["Admin"]);
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("heading", { name: "Admin" })).toBeInTheDocument();
    await user.keyboard("nothing like it");
    expect(screen.getByRole("status")).toHaveTextContent("Nothing in Settings has this name.");
  });
});

describe("Appearance", () => {
  it("chooses the theme, together with the account menu", async () => {
    renderApp(signedIn());
    const user = userEvent.setup();
    await openPage("Appearance");
    const choice = (name: string) => screen.getByRole("button", { name });
    expect(choice("Light")).toHaveAttribute("aria-pressed", "true");
    await user.click(choice("Dark"));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(choice("Dark")).toHaveAttribute("aria-pressed", "true");
    await user.click(choice("Dark")); // the same again changes nothing
    expect(document.documentElement.dataset.theme).toBe("dark");
    await user.click(screen.getByRole("button", { name: "Account and controllers" }));
    await user.click(screen.getByRole("menuitem", { name: "Light mode" }));
    expect(choice("Light")).toHaveAttribute("aria-pressed", "true");
  });
});

describe("About", () => {
  it("names the version and opens only Lycosa's own pages", async () => {
    const fake = signedIn().on("app_info", { version: "0.10.1", os: "windows", standaloneAvailable: true }).on("open_lycosa_page", true);
    renderApp(fake);
    await openPage("About");
    expect(screen.getByText(/Version 0\.10\.1/)).toBeInTheDocument();
    const user = userEvent.setup();
    for (const name of [/Lycosa on GitHub/, /What is new/, /License/, /The work of others/]) await user.click(screen.getByRole("button", { name }));
    const opened = fake.called("open_lycosa_page").map((c) => String(c.args["url"]));
    expect(opened).toHaveLength(4);
    expect(opened.every((url) => url.startsWith("https://github.com/abdra7/Lycosa/"))).toBe(true);
  });
});
