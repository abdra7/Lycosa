// State-driven navigation inside the shell (no router, as in ADR-015): a
// selected section plus a stack of pushed views (node detail, a workflow
// run, one bot).

import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import type { ChatPlace } from "../api/cli";

export type Section = "nodes" | "tasks" | "bots" | "workflows" | "knowledge" | "voice" | "providers" | "admin" | "local" | "usage" | "appearance" | "about";

/** What a page can be opened for: a chat, or a collection of documents. */
export type Goal = Omit<ChatPlace, "kind"> & { kind: ChatPlace["kind"] | "collection"; /** A workflow: with its window to run it. */ run?: boolean };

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
  /** The place before this one, and after it. Null: there is none. */
  before: (() => void) | null;
  after: (() => void) | null;
  /** Go to a chat or a collection, wherever it is. Its page takes it with `useArrival`. */
  open: (goal: Goal) => void;
  wanted: Goal | null;
  arrived: () => void;
}

/** In the place of a workspace: the CLI opens its window for a new session. */
export const NEW_SESSION = "new";

export const SECTION_OF: Record<Goal["kind"], Section> = { session: "tasks", bot: "bots", group: "bots", agent: "workflows", collection: "knowledge" };

/** How a chat is named and drawn in a list, wherever it is. */
export const CHAT_KINDS: Record<ChatPlace["kind"], { label: string; icon: string }> = {
  session: { label: "CLI", icon: "terminal" },
  bot: { label: "Bot", icon: "bot" },
  agent: { label: "Workflow", icon: "workflows" },
  group: { label: "Group", icon: "chat" },
};

const NavContext = createContext<NavApi | null>(null);

interface Place { section: Section; stack: View[] }
interface Way { here: Place; past: Place[]; future: Place[] }
const KEPT = 50;
const moved = (way: Way, here: Place): Way => ({ here, past: [...way.past, way.here].slice(-KEPT), future: [] });

export function NavProvider({ children, initial = "nodes" }: { children: ReactNode; initial?: Section }) {
  const [way, setWay] = useState<Way>({ here: { section: initial, stack: [] }, past: [], future: [] });
  const [wanted, setWanted] = useState<Goal | null>(null);
  const api = useMemo<NavApi>(() => {
    const { section, stack } = way.here;
    return {
      section,
      view: stack[stack.length - 1] ?? null,
      go: (to) => setWay((w) => (w.here.section === to && !w.here.stack.length ? w : moved(w, { section: to, stack: [] }))),
      push: (v) => setWay((w) => moved(w, { ...w.here, stack: [...w.here.stack, v] })),
      back: () => setWay((w) => moved(w, { ...w.here, stack: w.here.stack.slice(0, -1) })),
      before: way.past.length ? () => setWay((w) => (w.past.length ? { here: w.past.at(-1)!, past: w.past.slice(0, -1), future: [w.here, ...w.future] } : w)) : null,
      after: way.future.length ? () => setWay((w) => (w.future.length ? { here: w.future[0]!, past: [...w.past, w.here], future: w.future.slice(1) } : w)) : null,
      open: (chat) => {
        setWay((w) => moved(w, { section: SECTION_OF[chat.kind], stack: chat.kind === "bot" ? [{ kind: "bot", botId: chat.place_id, tab: "chat", chatId: chat.session_id }] : [] }));
        setWanted(chat.kind === "bot" ? null : chat);
      },
      wanted,
      arrived: () => setWanted(null),
    };
  }, [way, wanted]);
  return <NavContext.Provider value={api}>{children}</NavContext.Provider>;
}

export function useNav(): NavApi {
  const value = useContext(NavContext);
  if (!value) throw new Error("useNav outside NavProvider");
  return value;
}

/** A page that was opened for one of its chats or collections shows that one. */
export function useArrival(kind: Goal["kind"], show: (goal: Goal) => void) {
  const { wanted, arrived } = useNav();
  useEffect(() => {
    if (wanted?.kind !== kind) return;
    show(wanted);
    arrived();
  });
}
