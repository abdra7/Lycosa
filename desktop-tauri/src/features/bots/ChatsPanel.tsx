import { useState } from "react";

import type { Bot, BotChat } from "../../api/bots";
import { heartbeatAge, localTime } from "../../api/format";
import { Icon } from "../../components/icons";
import { PanelGroup, PanelHead, PanelRow, PanelSearch } from "../../components/panel";
import { Button } from "../../components/ui";
import { fitsWords } from "../settings/pages";
import { SecondPanel, useChosen } from "../shell/slots";
import { NEW } from "./text";

/** The chats of the open bot, and the way back to all bots. */
export function ChatsPanel({ bot, chats, open, onOpen, onBack }: { bot: Bot; chats: readonly BotChat[]; /** null: another part of the bot is open. */ open: string | null; onOpen: (chat: string) => void; onBack: () => void }) {
  const [words, setWords] = useState("");
  const chosen = useChosen();
  const go = (id: string) => { onOpen(id); chosen(); };
  const found = chats.filter((c) => fitsWords(words, c.name));
  const groups = [["Needs you", found.filter((c) => c.waiting)], ["Chats", found.filter((c) => !c.waiting)]] as const;
  return <SecondPanel label="Chats">
    <button type="button" className="panel-back" onClick={onBack}><Icon name="back" size={16} />All bots</button>
    <PanelHead title={bot.name} about={chats.length === 1 ? "1 chat" : `${chats.length} chats`} />
    {chats.length > 5 && <PanelSearch label="Search chats" value={words} onChange={setWords} onEnter={() => { if (found[0]) { go(found[0].id); setWords(""); } }} />}
    <Button icon="add" className="panel-new" onClick={() => go(NEW)}>New chat</Button>
    <nav className="panel-list" aria-label="Chats">
      {groups.filter(([, list]) => list.length).map(([title, list]) => <PanelGroup key={title} title={title}>
        {list.map((c) => <PanelRow key={c.id} label={c.name} dot={c.waiting ? "var(--warning)" : c.working ? "var(--link)" : "var(--text-2)"} description={c.waiting ? "Waiting for you" : c.working ? "Working" : undefined} end={c.waiting ? "waits" : c.working ? "working" : heartbeatAge(c.used_at).replace(/ ago$/, "")} current={c.id === open} title={`${c.name} · ${localTime(c.used_at)}`} onClick={() => go(c.id)} />)}
      </PanelGroup>)}
      {words.trim() && !found.length && <p className="small muted panel-none" role="status">No chat has this name.</p>}
    </nav>
  </SecondPanel>;
}
