import { useState } from "react";

import { agentIsBusy, sessionIsRunning, type CliSession, type CliWorkspace } from "../../api/cli";
import { localTime, shortTime } from "../../api/format";
import { Icon } from "../../components/icons";
import { MenuButton } from "../../components/menu";
import { PanelGroup, PanelHead, PanelRow, PanelSearch } from "../../components/panel";
import { Button } from "../../components/ui";
import { SecondPanel, useChosen } from "../shell/slots";
import { fitsWords } from "../settings/pages";
import { useAnswerer } from "./answerer";

const usedAt = (s: CliSession) => s.used_at ?? s.created_at;
export const newestFirst = (sessions: readonly CliSession[]) => [...sessions].sort((a, b) => Date.parse(usedAt(b)) - Date.parse(usedAt(a)));
const waits = (s: CliSession) => s.agent?.status === "awaiting_approval";
const isToday = (iso: string) => localTime(iso).slice(0, 10) === localTime(new Date().toISOString()).slice(0, 10);

/** What can be done with one session, in the list and on its card. */
export interface SessionDeeds {
  onSettings: (s: CliSession) => void;
  onArchive: (s: CliSession) => void;
  onDelete: (s: CliSession) => void;
  /** A prompt is on its way, and the session doesn't know it yet. */
  sending: (s: CliSession) => boolean;
}

/** The sessions of a workspace: first those that wait for the user, then by their last use. */
export function SessionsPanel({ workspace, sessions, open, onOpen, onNew, deeds, more }: {
  workspace: CliWorkspace | undefined; sessions: readonly CliSession[]; open: CliSession | undefined; onOpen: (id: string) => void; onNew: () => void; deeds: SessionDeeds;
  /** For the menu of the whole list. */
  more: { onWorkspace: () => void; onArchiveMany: () => void; onRestoreMany: () => void; onHistory: () => void; onPhantom: () => void };
}) {
  const [words, setWords] = useState("");
  const [old, setOld] = useState(false);
  const chosen = useChosen();
  const all = newestFirst(sessions).filter((s) => fitsWords(words, s.name, s.settings.model ?? ""));
  const here = all.filter((s) => !s.archived);
  const archived = all.filter((s) => s.archived);
  const groups = [
    ["Needs you", here.filter(waits)],
    ["Today", here.filter((s) => !waits(s) && isToday(usedAt(s)))],
    ["Earlier", here.filter((s) => !waits(s) && !isToday(usedAt(s)))],
  ] as const;
  const row = (s: CliSession) => <SessionRow key={s.id} session={s} current={s.id === open?.id} deeds={deeds} onOpen={() => { onOpen(s.id); chosen(); }} />;
  const showOld = old || !!words.trim() || !!open?.archived;
  return <SecondPanel label="CLI sessions">
    <div className="panel-top">
      <PanelHead title="CLI sessions" about={workspace?.name} />
      <MenuButton label="Workspace and session actions" title="More" groups={[
        [{ icon: "folder", label: "Add workspace…", run: more.onWorkspace }],
        [{ icon: "archive", label: "Archive sessions…", run: more.onArchiveMany, disabled: !sessions.some((s) => !s.archived) }, { icon: "archive", label: "Restore sessions…", run: more.onRestoreMany, disabled: !sessions.some((s) => s.archived) }],
        [{ icon: "list", label: "Task history", run: more.onHistory }, { icon: "privacy", label: "Phantom task (no history)", run: more.onPhantom }],
      ]} />
    </div>
    <PanelSearch label="Search sessions" value={words} onChange={setWords} onEnter={() => { if (all[0]) { onOpen(all[0].id); setWords(""); chosen(); } }} />
    <Button icon="add" className="panel-new" disabled={!workspace} title="New session (Ctrl + N)" onClick={onNew}>New session</Button>
    <nav className="panel-list" aria-label="Sessions">
      {groups.filter(([, list]) => list.length).map(([title, list]) => <PanelGroup key={title} title={title}>{list.map(row)}</PanelGroup>)}
      {archived.length > 0 && <section aria-label="Archived">
        <h3><button type="button" className="panel-group panel-fold" aria-expanded={showOld} onClick={() => setOld(!old)}>Archived ({archived.length})<Icon name="chevron" size={13} /></button></h3>
        {showOld && archived.map(row)}
      </section>}
      {!all.length && !!words.trim() && <p className="small muted panel-none" role="status">No session has this name.</p>}
    </nav>
  </SecondPanel>;
}

function SessionRow({ session: s, current, deeds, onOpen }: { session: CliSession; current: boolean; deeds: SessionDeeds; onOpen: () => void }) {
  const { name } = useAnswerer(s.settings);
  const works = sessionIsRunning(s) || deeds.sending(s);
  const [dot, says] = waits(s) ? ["var(--warning)", "Waits for you"] : works ? ["var(--link)", "Working"] : s.agent?.status === "failed" ? ["var(--error)", "Failed"] : ["var(--text-2)", undefined];
  const at = usedAt(s);
  return <PanelRow label={s.name} about={name} dot={dot} description={says} current={current} title={`${s.name} · ${name} · ${localTime(at)}`} end={isToday(at) ? shortTime(at) : localTime(at).slice(5, 10)} onClick={onOpen}
    menu={<MenuButton className="panel-more" label={`Actions for ${s.name}`} title="More" groups={[sessionItems(s, deeds)]} />} />;
}

export const sessionItems = (s: CliSession, { onSettings, onArchive, onDelete, sending }: SessionDeeds) => {
  const works = sessionIsRunning(s) || sending(s);
  return [
    { icon: "settings", label: "Settings…", run: () => onSettings(s), disabled: works || s.archived },
    { icon: "archive", label: s.archived ? "Restore" : "Archive", run: () => onArchive(s), disabled: works || agentIsBusy(s) },
    { icon: "delete", label: "Delete…", run: () => onDelete(s), disabled: works, danger: true },
  ];
};
