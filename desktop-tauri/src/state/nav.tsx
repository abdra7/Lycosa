// State-driven navigation inside the shell (no router, as in ADR-015): a
// selected section plus a stack of pushed views (node detail, a workflow
// run, one bot).

import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import type { ChatPlace } from "../api/cli";

export type Section = "nodes" | "tasks" | "bots" | "workflows" | "knowledge" | "providers" | "admin" | "local" | "usage" | "appearance" | "about";

export type View =
  | { kind: "node"; nodeId: string }
  | { kind: "run"; workflowId: string; runId: string; workflowName: string }
  | { kind: "bot"; botId: string; tab?: "chat" | "overview" | "settings"; chatId?: string | null };

interface NavApi {
  section: Section;
  view: View | null;
  go: (section: Section) => void;
  push: (view: View) => void;
  back: () => void;
  /** Go to a chat, wherever it is. Its page takes it with `useArrival`. */
  open: (chat: ChatPlace) => void;
  wanted: ChatPlace | null;
  arrived: () => void;
}

export const SECTION_OF: Record<ChatPlace["kind"], Section> = { session: "tasks", bot: "bots", group: "bots", agent: "workflows" };

const NavContext = createContext<NavApi | null>(null);

export function NavProvider({ children, initial = "nodes" }: { children: ReactNode; initial?: Section }) {
  const [section, setSection] = useState<Section>(initial);
  const [stack, setStack] = useState<View[]>([]);
  const [wanted, setWanted] = useState<ChatPlace | null>(null);
  const api = useMemo<NavApi>(
    () => ({
      section,
      view: stack[stack.length - 1] ?? null,
      go: (s) => {
        setStack([]);
        setSection(s);
      },
      push: (v) => setStack((st) => [...st, v]),
      back: () => setStack((st) => st.slice(0, -1)),
      open: (chat) => {
        setSection(SECTION_OF[chat.kind]);
        setStack(chat.kind === "bot" ? [{ kind: "bot", botId: chat.place_id, tab: "chat", chatId: chat.session_id }] : []);
        setWanted(chat.kind === "bot" ? null : chat);
      },
      wanted,
      arrived: () => setWanted(null),
    }),
    [section, stack, wanted],
  );
  return <NavContext.Provider value={api}>{children}</NavContext.Provider>;
}

export function useNav(): NavApi {
  const value = useContext(NavContext);
  if (!value) throw new Error("useNav outside NavProvider");
  return value;
}

/** A page that was opened for one of its chats shows that one. */
export function useArrival(kind: ChatPlace["kind"], show: (chat: ChatPlace) => void) {
  const { wanted, arrived } = useNav();
  useEffect(() => {
    if (wanted?.kind !== kind) return;
    show(wanted);
    arrived();
  });
}
