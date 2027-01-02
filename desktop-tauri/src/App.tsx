import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";

import { Button } from "./components/ui";
import { WindowFrame } from "./components/WindowFrame";
import { LoginScreen } from "./features/auth/LoginScreen";
import { SetupScreen } from "./features/setup/SetupScreen";
import { StartScreen } from "./features/setup/StartScreen";
import { Shell } from "./features/shell/Shell";
import { transport } from "./ipc/transport";
import { NavProvider } from "./state/nav";
import { activeProfile, SessionProvider, useSession } from "./state/session";
import { StandaloneProvider, useStandalone } from "./state/standalone";
import { ThemeProvider } from "./state/theme";
import { ToastProvider } from "./state/toast";
import { UpdateProvider } from "./state/update";

export function makeQueryClient() {
  return new QueryClient({
    defaultOptions: {
      // no retries: a failed load shows its error at once
      queries: { retry: false, refetchOnWindowFocus: false, staleTime: 0 },
      mutations: { retry: false },
    },
  });
}

/** Providers around the session-driven root (ADR-015: start or connection → shell). */
export function Root({ client }: { client?: QueryClient }) {
  const [queries] = useState(() => client ?? makeQueryClient());
  return (
    <ThemeProvider>
      <ToastProvider>
        <QueryClientProvider client={queries}>
          <StandaloneProvider>
            <UpdateProvider>
              <SessionProvider>
                <RootGate />
                <WindowFrame />
              </SessionProvider>
            </UpdateProvider>
          </StandaloneProvider>
        </QueryClientProvider>
      </ToastProvider>
    </ThemeProvider>
  );
}

/** The user said that Lycosa runs on another computer. Kept, so that nothing starts here the next time. */
const ELSEWHERE = "lycosa_elsewhere";
const readElsewhere = () => { try { return localStorage.getItem(ELSEWHERE) === "1"; } catch { return false; } };

export function RootGate() {
  const { status, restore, signedOut } = useSession();
  const { status: local, info } = useStandalone();
  const [elsewhere, keepElsewhere] = useState(readElsewhere);
  const [fault, setFault] = useState<string | null>(null);
  const setElsewhere = (on: boolean) => {
    keepElsewhere(on);
    setFault(null);
    try { if (on) localStorage.setItem(ELSEWHERE, "1"); else localStorage.removeItem(ELSEWHERE); } catch { /* only for this time then */ }
  };

  if (status.phase === "error") {
    return (
      <div className="fill-center col">
        <p>Something went wrong: {status.message}</p>
        <Button onClick={() => void restore()}>Retry</Button>
      </div>
    );
  }
  const none = status.phase === "ready" && status.session.profiles.length === 0;
  const here = (info?.standaloneAvailable ?? local?.phase !== "unavailable") && local?.phase !== "unavailable";
  if (status.phase === "ready" && !status.principal) {
    // another controller has its page to sign in. This computer's own has none, unless he
    // signed out or it didn't work by itself
    if (!none && activeProfile(status)?.kind !== "local") return <LoginScreen />;
    if (elsewhere || (none && !here)) return <SetupScreen onHere={here ? () => setElsewhere(false) : undefined} />;
    if (!here) return <LoginScreen />;
    if (local?.phase === "running" && (signedOut || fault)) return <LoginScreen fault={fault} />;
  }
  if (status.phase === "loading" || !status.principal) {
    return <StartScreen onFault={setFault} onElsewhere={() => {
      setElsewhere(true);
      // without an account here nothing is left to run on this computer
      if (none && local?.phase !== "off") void transport().invoke("standalone_disable").catch(() => {});
    }} />;
  }
  return (
    <NavProvider>
      <Shell />
    </NavProvider>
  );
}
