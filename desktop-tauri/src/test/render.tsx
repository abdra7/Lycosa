import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient } from "@tanstack/react-query";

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

const IN_SETTINGS = ["Usage", "Appearance", "About", "Providers", "Admin", "This computer"];

/** Open a page through the menu, as a user does. */
export async function openPage(page: string) {
  const user = userEvent.setup();
  if (!IN_SETTINGS.includes(page)) return user.click(await screen.findByRole("button", { name: page }));
  await user.click(await screen.findByRole("button", { name: "Settings" }));
  await user.click(within(screen.getByRole("navigation", { name: "Settings" })).getByRole("button", { name: page }));
}
