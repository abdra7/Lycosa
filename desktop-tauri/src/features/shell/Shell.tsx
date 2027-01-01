import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { isApiError } from "../../api/errors";
import { eventSummary, type LycosaEvent } from "../../api/types";
import { Corner } from "../../components/Corner";
import { PageFault } from "../../components/PageFault";
import { useLiveEvents } from "../../state/events";
import { useBar } from "../../state/bar";
import { useKept, withCtrl } from "../../state/kept";
import { NEW_SESSION, useNav, type Section } from "../../state/nav";
import { useSession } from "../../state/session";
import { useStandalone } from "../../state/standalone";
import { useTheme } from "../../state/theme";
import { useToast } from "../../state/toast";
import { AskCards } from "../asks/AskCards";
import { ASKS, useAsks } from "../asks/useAsks";
import { useNotice } from "../asks/useNotice";
import { AdminScreen } from "../admin/AdminScreen";
import { BotsScreen } from "../bots/BotsScreen";
import { groupChanged } from "../bots/groups/useGroup";
import { KnowledgeScreen } from "../knowledge/KnowledgeScreen";
import { ProvidersScreen } from "../llm/ProvidersScreen";
import { LocalControllerScreen } from "../local/LocalControllerScreen";
import { NodesScreen } from "../nodes/NodesScreen";
import { AboutScreen } from "../settings/AboutScreen";
import { AppearanceScreen } from "../settings/AppearanceScreen";
import { isSettings } from "../settings/pages";
import { SettingsList } from "../settings/SettingsList";
import { TasksScreen } from "../tasks/TasksScreen";
import { UpdateCard } from "../update/UpdateCard";
import { UsageScreen } from "../usage/UsageScreen";
import { Notice } from "../voice/Notice";
import { VoiceProvider } from "../voice/useVoice";
import { VoiceScreen } from "../voice/VoiceScreen";
import { WordsPanel } from "../voice/WordsPanel";
import { RunView } from "../workflows/RunView";
import { WorkflowsScreen } from "../workflows/WorkflowsScreen";
import { LeftBar } from "./LeftBar";
import { Palette, type Deed } from "./Palette";
import { RightCards } from "./RightCards";
import { SlotsProvider } from "./slots";
import { TopBar } from "./TopBar";
import "../../styles/settings.css";
import "../../styles/shell.css";

/** The frame around every page: the top bar, the left bar, the list of Settings and the cards at
 * the right, fed by the /events WebSocket (ADR-016). */
export function Shell() {
  const nav = useNav();
  const toast = useToast();
  const queries = useQueryClient();
  const { info } = useStandalone();
  useSessionExpiry();

  useEffect(() => { // Ctrl + S puts a draft aside (MessageBox); the window never saves its page
    const stop = (e: KeyboardEvent) => { if (e.code === "KeyS" && (e.ctrlKey || e.metaKey)) e.preventDefault(); };
    // a file that misses a box would open in the window, in place of Lycosa
    const miss = (e: DragEvent) => { if (!e.defaultPrevented && e.dataTransfer?.types.includes("Files")) { e.preventDefault(); e.dataTransfer.dropEffect = "none"; } };
    window.addEventListener("keydown", stop);
    window.addEventListener("dragover", miss);
    window.addEventListener("drop", miss);
    return () => { window.removeEventListener("keydown", stop); window.removeEventListener("dragover", miss); window.removeEventListener("drop", miss); };
  }, []);

  const [last, setLast] = useState<LycosaEvent | null>(null);
  const { connected } = useLiveEvents((event) => {
    // these say nothing to a person: only that there is news for this page
    if (event.type === "asks.changed") return void queries.invalidateQueries({ queryKey: ASKS });
    if (event.type === "bot_group.changed") return groupChanged(queries, event.data["group_id"]);
    setLast(event);
    // push beats polling: refresh the node list right away. A heartbeat brings new
    // readings and nothing else, so what follows from the hardware and the models
    // is not asked for again: that comes with `node.registered`.
    if (event.type === "node.metrics.updated") {
      void queries.invalidateQueries({ queryKey: ["nodes"], exact: true });
      void queries.invalidateQueries({ queryKey: ["nodes", event.data["node_id"]], exact: true });
    } else if (event.type.startsWith("node.")) void queries.invalidateQueries({ queryKey: ["nodes"] });
    if (event.type === "alert.created") toast.show(eventSummary(event), "error");
  });

  const asks = useAsks();
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set());
  const bar = useBar();

  useNotice(asks);
  const [searching, setSearching] = useState(false);
  const cards = useSide("lycosa_right_cards", CARDS_ROOM);
  // without the left bar one reads and writes, and nothing else is there
  const list = useSide("lycosa_second_panel", PANEL_ROOM, bar.state === "hidden");
  const [panel, setPanel] = useState<HTMLElement | null>(null);
  const [title, setTitle] = useState<HTMLElement | null>(null);
  const [cardsAt, setCardsAt] = useState<HTMLElement | null>(null);
  const [hasPanel, setHasPanel] = useState(false);
  const [inspected, setInspected] = useState(false);
  const slots = useMemo(() => ({ bar: bar.state, onBar: bar.set, panel, title, cards: cardsAt, onInspector: setInspected, onPanel: setHasPanel, chosen: list.close, callList: list.call }), [bar.state, bar.set, panel, title, cardsAt, list.close, list.call]);
  const settings = useSettingsWay();
  const theme = useTheme();

  const session = () => nav.open({ kind: "session", place_id: NEW_SESSION, session_id: null });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (withCtrl(e, "k", "KeyK")) { e.preventDefault(); setSearching((on) => !on); }
      if (withCtrl(e, "j", "KeyJ")) { e.preventDefault(); cards.toggle(); }
      // not behind a window that waits for an answer
      if (withCtrl(e, "n", "KeyN")) { e.preventDefault(); if (!document.querySelector("[aria-modal=true]")) session(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  const deeds: Deed[] = [
    { id: "session", icon: "terminal", label: "New session in the CLI", keys: "Ctrl N", run: session },
    { id: "bar", icon: "view", label: bar.state === "hidden" ? "Show the left bar" : "Hide the left bar", keys: "Ctrl \\", run: bar.toggle },
    { id: "cards", icon: "grid", label: cards.shown ? "Hide the cards at the right" : "Show the cards at the right", keys: "Ctrl J", run: cards.toggle },
    ...(hasPanel ? [{ id: "list", icon: "list", label: list.shown ? "Hide the list" : "Show the list", run: list.toggle }] : []),
    { id: "theme", icon: theme.mode === "dark" ? "sun" : "moon", label: theme.mode === "dark" ? "Light mode" : "Dark mode", run: theme.toggle },
  ];

  return (
    <SlotsProvider value={slots}><VoiceProvider asks={asks}><div className={`shell bar-${bar.state}`}>
      <TopBar bar={bar.state} onBar={bar.set} panel={hasPanel ? list.shown : null} onPanel={list.toggle} title={setTitle} cards={cards.shown} onCards={cards.toggle} onSearch={() => setSearching(true)} connected={connected} waiting={asks.length} onWaiting={() => setHidden(new Set())} />
      <LeftBar bar={bar} asks={asks} onSettings={settings.enter} />
      {settings.inside && <div className="second-panel settings"><SettingsList onLeave={settings.leave} /></div>}
      {hasPanel && list.shown && <div className={`second-panel${list.beside ? "" : " over"}`} ref={setPanel} onKeyDown={(e) => { if (!list.beside && e.key === "Escape" && !e.defaultPrevented) list.close(); }} />}
      <main className="main">
        <PageFault page={nav.view?.kind ?? nav.section} version={info?.version}>
          <Content />
        </PageFault>
      </main>
      {cards.shown && !(inspected && cards.beside) && <RightCards connected={connected} last={last} over={!cards.beside} onClose={cards.close} slot={setCardsAt} />}
      <Corner>
        <AskCards asks={asks} hidden={hidden} onHide={(id) => setHidden((old) => new Set([...old, id]))} />
        <UpdateCard />
      </Corner>
      <WordsPanel bar={bar} />
      <Notice />
      {searching && <Palette deeds={deeds} onClose={() => setSearching(false)} />}
    </div></VoiceProvider></SlotsProvider>
  );
}

/** A part at the side stands beside the page from its width on. Below it, it lies over the page,
 * only when it is called, so that it never squeezes the page. */
const CARDS_ROOM = "(min-width: 1440px)";
const PANEL_ROOM = "(min-width: 1100px)";
/** `hold`: it doesn't stand beside the page now, and can still be called. */
function useSide(key: string, room: string, hold = false) {
  const [kept, keep] = useKept(key, true);
  const [called, setCalled] = useState(false);
  const [fits, setFits] = useState(() => !!window.matchMedia?.(room).matches);
  useEffect(() => {
    const wide = window.matchMedia?.(room);
    if (!wide) return;
    const look = () => { setFits(wide.matches); setCalled(false); };
    wide.addEventListener("change", look);
    return () => wide.removeEventListener("change", look);
  }, [room]);
  const beside = fits && !hold;
  const shown = (beside && kept) || called;
  const toggle = () => { setCalled(!beside && !shown); if (beside) keep(!shown); };
  return { beside, shown, toggle, call: useCallback(() => setCalled(true), []), close: useCallback(() => setCalled(false), []) };
}

/** Into Settings where one was last, and out to the page before it. */
function useSettingsWay() {
  const nav = useNav();
  const inside = isSettings(nav.section) && !nav.view;
  const last = useRef<{ page: Section; setting: Section }>({ page: "nodes", setting: "appearance" });
  useEffect(() => { last.current[isSettings(nav.section) ? "setting" : "page"] = nav.section; }, [nav.section]);
  return { inside, enter: () => nav.go(last.current.setting), leave: () => nav.go(last.current.page) };
}

function Content() {
  const nav = useNav();
  if (nav.view?.kind === "node") return <NodesScreen nodeId={nav.view.nodeId} />;
  if (nav.view?.kind === "run") return <RunView {...nav.view} />;
  switch (nav.section) {
    case "nodes":
      return <NodesScreen />;
    case "tasks":
      return <TasksScreen />;
    case "bots":
      return <BotsScreen />;
    case "workflows":
      return <WorkflowsScreen />;
    case "knowledge":
      return <KnowledgeScreen />;
    case "voice":
      return <VoiceScreen />;
    case "providers":
      return <ProvidersScreen />;
    case "admin":
      return <AdminScreen />;
    case "local":
      return <LocalControllerScreen />;
    case "usage":
      return <UsageScreen />;
    case "appearance":
      return <AppearanceScreen />;
    case "about":
      return <AboutScreen />;
  }
}

/** A 401 anywhere means the session ended (expired or revoked token):
 * re-validate, which drops to the sign-in screen when it is gone. */
function useSessionExpiry() {
  const queries = useQueryClient();
  const session = useSession();
  useEffect(() => {
    const check = (error: unknown) => {
      if (isApiError(error, 401)) void session.restore();
    };
    const unsubQueries = queries.getQueryCache().subscribe((event) => {
      if (event.type === "updated" && event.action.type === "error") check(event.action.error);
    });
    const unsubMutations = queries.getMutationCache().subscribe((event) => {
      if (event.type === "updated" && event.action.type === "error") check(event.action.error);
    });
    return () => {
      unsubQueries();
      unsubMutations();
    };
  }, [queries, session]);
}
