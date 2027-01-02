import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { useQuery } from "@tanstack/react-query";

import { agentWorkflowApi } from "../../api/agentWorkflows";
import { searchChats } from "../../api/cli";
import { Icon } from "../../components/icons";
import { useLater } from "../../state/later";
import { CHAT_KINDS, useNav } from "../../state/nav";
import { useStandalone } from "../../state/standalone";
import { useBots } from "../bots/useBots";
import { useGroups } from "../bots/groups/useGroup";
import { fitsWords, settingsFor } from "../settings/pages";
import { SECTIONS } from "./sections";

/** What the shell can do by itself. */
export interface Deed { id: string; icon: string; label: string; keys?: string; run: () => void }
interface Entry extends Deed { /** What it is, at the right. */ kind?: string; /** More words that find it. */ more?: string }

const MOST = 8;

/** Ctrl + K: to a page, to something by its name, or something to do. With the left bar hidden
 * it is the way around. Words inside chats are found too. */
export function Palette({ deeds, onClose }: { deeds: Deed[]; onClose: () => void }) {
  const nav = useNav();
  const { info } = useStandalone();
  const [words, setWords] = useState("");
  // by its name, not its place: more can be found above it while one chooses
  const [picked, setPicked] = useState<string | null>(null);
  const list = useRef<HTMLDivElement>(null);
  const before = useRef(document.activeElement as HTMLElement | null);
  const flows = useQuery({ queryKey: ["agent-workflows", "names"], queryFn: agentWorkflowApi.list, staleTime: 30_000 });
  const bots = useBots();
  const groups = useGroups();
  const wanted = useLater(words.trim());
  const chats = useQuery({ queryKey: ["cli", "search", wanted], queryFn: () => searchChats(wanted), enabled: wanted.length > 1, staleTime: 10_000, retry: false });
  useEffect(() => { const back = before.current; return () => back?.focus?.(); }, []);

  const shown = useMemo(() => {
    const pages: Entry[] = [
      ...SECTIONS.map((s) => ({ id: `go-${s.id}`, icon: s.icon, label: s.label, run: () => nav.go(s.id) })),
      ...settingsFor(!!info?.standaloneAvailable).flatMap((g) => g.pages.map((p) => ({ id: `go-${p.id}`, icon: p.icon, label: p.label, more: p.help, kind: "Settings", run: () => nav.go(p.id) }))),
    ];
    const things: Entry[] = [
      ...(flows.data ?? []).map((f) => ({ id: `flow-${f.id}`, icon: "workflows", label: f.name, kind: "Workflow", run: () => nav.open({ kind: "agent" as const, place_id: f.id, session_id: null }) })),
      ...(bots.data ?? []).map((b) => ({ id: `bot-${b.id}`, icon: "bot", label: b.name, kind: "Bot", run: () => nav.open({ kind: "bot" as const, place_id: b.id, session_id: null }) })),
      ...(groups.data ?? []).map((g) => ({ id: `group-${g.id}`, icon: "chat", label: g.name, kind: "Group", run: () => nav.open({ kind: "group" as const, place_id: g.id, session_id: null }) })),
    ];
    const look = words.trim();
    const fit = (all: Entry[]) => all.filter((e) => fitsWords(look, e.label, e.kind ?? "", e.more ?? "")).slice(0, MOST + (look ? 0 : 4));
    const found: Entry[] = look.length > 1 && look === wanted ? (chats.data ?? []).slice(0, MOST).map((c, i) => ({ id: `chat-${i}`, icon: CHAT_KINDS[c.kind].icon, label: c.text, kind: c.kind === "group" ? c.place : `${c.place} · ${c.chat}`, run: () => nav.open(c) })) : [];
    const runs: Entry[] = look ? (flows.data ?? []).map((f) => ({ id: `run-${f.id}`, icon: "play", label: `Run ${f.name}`, kind: "Workflow", run: () => nav.open({ kind: "agent" as const, place_id: f.id, session_id: null, run: true }) })) : [];
    return [["Go to", fit(pages)], ["Open", look ? fit(things) : fit(things).slice(0, 5)], ["In chats", found], ["Do", fit([...deeds, ...runs])]].filter(([, all]) => all!.length) as [string, Entry[]][];
  }, [words, wanted, flows.data, bots.data, groups.data, chats.data, deeds, nav, info]);
  const all = shown.flatMap(([, entries]) => entries);
  const chosen = Math.max(0, all.findIndex((e) => e.id === picked));
  useEffect(() => { list.current?.querySelector("[aria-selected=true]")?.scrollIntoView?.({ block: "nearest" }); }, [chosen, all.length]);

  const take = (e: Entry) => { before.current = null; onClose(); e.run(); };
  const onKeyDown = (e: KeyboardEvent) => {
    const to = { ArrowDown: chosen + 1, ArrowUp: chosen - 1 }[e.key];
    if (to !== undefined && all.length) { e.preventDefault(); setPicked(all[(to + all.length) % all.length]!.id); }
    else if (e.key === "Enter" && !e.nativeEvent.isComposing && all[chosen]) { e.preventDefault(); take(all[chosen]); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onClose(); }
    else if (e.key === "Tab") e.preventDefault(); // one field: the focus has nowhere else to go
  };
  return (
    <div className="palette-over" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="palette" role="dialog" aria-modal="true" aria-label="Search" onKeyDown={onKeyDown}>
        <div className="palette-field">
          <Icon name="search" size={18} />
          <input autoFocus role="combobox" aria-expanded aria-controls="palette-list" aria-activedescendant={all[chosen] ? `palette-${all[chosen].id}` : undefined} aria-label="Search pages, chats and actions" placeholder="Search pages, chats and actions" value={words} onChange={(e) => { setWords(e.target.value); setPicked(null); }} />
          <kbd>Esc</kbd>
        </div>
        <div id="palette-list" ref={list} role="listbox" aria-label="Found" className="palette-list">
          {shown.map(([title, entries]) => <div key={title} role="group" aria-label={title}>
            <p className="menu-group" aria-hidden="true">{title}</p>
            {entries.map((e) => <div key={e.id} id={`palette-${e.id}`} role="option" aria-selected={e === all[chosen]} className="palette-row" onMouseMove={() => setPicked(e.id)} onClick={() => take(e)}>
              <Icon name={e.icon} size={17} /><span className="grow ellipsis own-direction">{e.label}</span>{e.kind && <span className="small muted">{e.kind}</span>}{e.keys && <kbd>{e.keys}</kbd>}
            </div>)}
          </div>)}
          {!all.length && <p className="muted palette-none" role="status">{chats.isFetching ? "Searching the chats…" : "Nothing found."}</p>}
        </div>
        <p className="palette-foot small muted" aria-hidden="true"><kbd>↑</kbd><kbd>↓</kbd> choose <kbd>Enter</kbd> open</p>
      </div>
    </div>
  );
}
