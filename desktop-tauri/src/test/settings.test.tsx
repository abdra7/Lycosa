// Settings at the bottom of the menu, the panel, and the pages in it (ADR-079).

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { signedIn } from "./fakeTransport";
import { openPage, renderApp } from "./render";

const settings = () => screen.findByRole("button", { name: "Settings" });
const rows = () => screen.getAllByRole("menuitem").map((r) => r.getAttribute("aria-label"));

describe("the Settings panel", () => {
  it("is the last entry of the menu, and the three pages are in it and no longer beside it", async () => {
    renderApp(signedIn());
    await settings();
    const menu = screen.getByRole("navigation", { name: "Sections" });
    expect(within(menu).getAllByRole("button").map((b) => b.textContent)).toEqual(["Nodes", "CLI", "Bots", "Workflows", "Knowledge", "Voice", "Settings"]);
    expect(screen.queryByRole("menu")).toBeNull();
    await userEvent.setup().click(await settings());
    await waitFor(() => expect(rows()).toEqual(["Usage", "Appearance", "About", "Providers", "Admin", "This computer"]));
    expect(within(screen.getByRole("group", { name: "System & access" })).getAllByRole("menuitem")).toHaveLength(3);
  });

  it("offers This computer only where the app can run a controller", async () => {
    renderApp(signedIn().on("app_info", { version: "0.10.1", os: "linux", standaloneAvailable: false }));
    await userEvent.setup().click(await settings());
    expect(rows()).toEqual(["Usage", "Appearance", "About", "Providers", "Admin"]);
  });

  it("opens a page, closes, and stays marked while that page is open", async () => {
    renderApp(signedIn());
    const user = userEvent.setup();
    expect(await settings()).not.toHaveAttribute("aria-current");
    await openPage("This computer");
    expect(await screen.findByRole("heading", { name: "This computer" })).toBeInTheDocument();
    expect(screen.queryByRole("menu")).toBeNull();
    expect(await settings()).toHaveAttribute("aria-current", "page");
    await user.click(await settings());
    expect(screen.getByRole("menuitem", { name: "This computer" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("menuitem", { name: "This computer" })).toHaveFocus();
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Nodes" }));
    expect(await settings()).not.toHaveAttribute("aria-current");
  });

  it("works with the keyboard alone, and Escape gives the focus back", async () => {
    renderApp(signedIn());
    const user = userEvent.setup();
    const button = await settings();
    button.focus();
    await user.keyboard("{Enter}");
    const item = (name: string) => screen.getByRole("menuitem", { name });
    expect(item("Usage")).toHaveFocus();
    await user.keyboard("{ArrowDown}{ArrowDown}{ArrowDown}");
    expect(item("Providers")).toHaveFocus();
    await user.keyboard("{Home}{ArrowUp}");
    expect(screen.getAllByRole("menuitem").at(-1)).toHaveFocus();
    await user.keyboard("{ArrowDown}");
    expect(item("Usage")).toHaveFocus();
    await user.keyboard("{End}{ArrowUp}");
    expect(item("Admin")).toHaveFocus();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(button).toHaveFocus();
    await user.keyboard("{Enter}{ArrowDown}{Enter}");
    expect(await screen.findByRole("heading", { name: "Appearance" })).toBeInTheDocument();
    expect(button).toHaveFocus();
  });

  it("closes on a click beside it and on a second click on Settings", async () => {
    renderApp(signedIn());
    const user = userEvent.setup();
    await user.click(await settings());
    await user.click(screen.getByRole("main"));
    expect(screen.queryByRole("menu")).toBeNull();
    await user.click(await settings());
    await user.click(await settings());
    expect(screen.queryByRole("menu")).toBeNull();
  });
});

describe("Appearance", () => {
  it("chooses the theme, together with the button at the top", async () => {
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
    await user.click(screen.getByRole("button", { name: "Switch to light mode" }));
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
