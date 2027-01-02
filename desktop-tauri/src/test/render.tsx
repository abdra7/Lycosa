import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { expect } from "vitest";

import { Root } from "../App";
import { setTransport } from "../ipc/transport";
import type { FakeTransport } from "./fakeTransport";

const newClient = () =>
  new QueryClient({
    defaultOptions: { queries: { retry: false, refetchInterval: false, gcTime: 0 }, mutations: { retry: false } },
  });

/** Render the whole app against a fake Rust side. */
export function renderApp(fake: FakeTransport) {
  setTransport(fake);
  const client = newClient();
  return { ...render(<Root client={client} />), client };
}

/** One part of the app alone. */
export function renderWith(fake: FakeTransport, part: ReactNode) {
  setTransport(fake);
  return render(<QueryClientProvider client={newClient()}>{part}</QueryClientProvider>);
}

/** What an agent did stands in one line: open it, and every step in it. */
export async function openSteps(place: HTMLElement) {
  const user = userEvent.setup();
  const closed = () => place.querySelector<HTMLElement>(".steps-head [aria-expanded=false], .steps-row [aria-expanded=false]");
  await waitFor(() => expect(place.querySelector(".steps-head")).not.toBeNull());
  for (let next = closed(); next; next = closed()) await user.click(next);
}

/** A computer, from the list beside the page. */
export async function openNode(name: string) {
  const list = await screen.findByRole("navigation", { name: "Nodes" });
  await userEvent.setup().click(await within(list).findByRole("button", { name: new RegExp(`^${name}`) }));
}

const IN_SETTINGS = ["Voice assistant", "Usage", "Appearance", "About", "Providers", "Admin", "This computer"];

/** Open a page through the menu, as a user does. */
export async function openPage(page: string) {
  const user = userEvent.setup();
  if (!IN_SETTINGS.includes(page)) return user.click(await screen.findByRole("button", { name: page }));
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  await user.click(within(screen.getByRole("navigation", { name: "Settings" })).getByRole("button", { name: page }));
}
