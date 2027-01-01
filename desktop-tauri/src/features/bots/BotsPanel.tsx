import { botState, type Bot } from "../../api/bots";
import { groupWorks, type Group } from "../../api/botGroups";
import { shortTime } from "../../api/format";
import { PanelGroup, PanelHead, PanelRow, PanelSearch } from "../../components/panel";
import { Button } from "../../components/ui";
import { SecondPanel, useChosen } from "../shell/slots";
import { fitsWords } from "../settings/pages";

const DOT: Record<string, string> = { done: "var(--success)", running: "var(--link)", approval: "var(--warning)", failed: "var(--error)" };
export const botDot = (bot: Bot) => DOT[botState(bot).key] ?? "var(--text-2)";
/** When it was used last, or why it needs a look. */
const note = (bot: Bot) => (bot.stopped ? "off" : botState(bot).key === "approval" ? "needs you" : bot.last_chat ? shortTime(bot.last_chat.used_at ?? bot.last_chat.created_at) : undefined);
export const fitsBot = (words: string) => (bot: Bot) => fitsWords(words, bot.name, bot.description);

/** Bots, group chats and templates in one list. */
export function BotsPanel({ bots, groups, words, onWords, group, templates, onBot, onGroup, onNew, onNewGroup, onTemplates }: {
  bots: readonly Bot[]; groups: readonly Group[]; words: string; onWords: (words: string) => void;
  /** The open group. */ group: string | null; /** The templates are open. */ templates: boolean;
  onBot: (id: string) => void; onGroup: (id: string) => void; onNew: () => void; onNewGroup: () => void; onTemplates: () => void;
}) {
  const chosen = useChosen();
  const go = (what: () => void) => () => { what(); chosen(); };
  const mine = bots.filter(fitsBot(words));
  const rooms = groups.filter((g) => fitsWords(words, g.name));
  return <SecondPanel label="Bots and group chats">
    <PanelHead title="Bots" about="Helpers that keep their job" />
    <PanelSearch label="Search bots" value={words} onChange={onWords} onEnter={() => { if (mine[0]) go(() => onBot(mine[0]!.id))(); else if (rooms[0]) go(() => onGroup(rooms[0]!.id))(); }} />
    <Button icon="add" className="panel-new" onClick={go(onNew)}>New Bot</Button>
    <nav className="panel-list" aria-label="Your bots">
      {mine.length > 0 && <PanelGroup title="My bots">{mine.map((b) => <PanelRow key={b.id} label={b.name} dot={botDot(b)} description={botState(b).label} end={note(b)} onClick={go(() => onBot(b.id))} />)}</PanelGroup>}
      <PanelGroup title="Group chats">
        {rooms.map((g) => <PanelRow key={g.id} label={g.name} icon="chat" current={g.id === group} description={groupWorks(g) ? "Working" : undefined} end={groupWorks(g) ? "working" : g.members.length} onClick={go(() => onGroup(g.id))} />)}
        {!words.trim() && <PanelRow label="New group chat…" icon="add" onClick={go(onNewGroup)} />}
      </PanelGroup>
      {!words.trim() && <PanelGroup title="Templates"><PanelRow label="Browse templates" icon="copy" current={templates} onClick={go(onTemplates)} /></PanelGroup>}
    </nav>
  </SecondPanel>;
}
