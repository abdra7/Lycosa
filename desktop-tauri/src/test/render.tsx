import type { ReactElement } from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { Root } from "../App";
import { setTransport } from "../ipc/transport";
import { NavProvider } from "../state/nav";
import { SessionProvider, useSession } from "../state/session";
import { ToastProvider } from "../state/toast";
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
  await user.click(within(screen.getByRole("menu", { name: "Settings" })).getByRole("menuitem", { name: page }));
}

/** Render one signed-in screen that no section opens. */
export function renderScreen(fake: FakeTransport, screen: ReactElement) {
  setTransport(fake);
  return render(
    <ToastProvider>
      <QueryClientProvider client={newClient()}>
        <SessionProvider>
          <NavProvider>
            <SignedIn>{screen}</SignedIn>
          </NavProvider>
        </SessionProvider>
      </QueryClientProvider>
    </ToastProvider>,
  );
}

function SignedIn({ children }: { children: ReactElement }) {
  const { status } = useSession();
  return status.phase === "ready" && status.principal ? children : null;
}
