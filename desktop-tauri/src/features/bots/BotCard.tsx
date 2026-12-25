import { useRef, useState, type KeyboardEvent } from "react";

import { botState, type Bot } from "../../api/bots";
import { Icon } from "../../components/icons";
import { Button, IconButton, useOutsideClick } from "../../components/ui";
import { StateChip } from "../workflows/board/AgentCard";
import { colorStyle } from "../workflows/board/color";
import { botAbout, botIcon } from "./look";
import type { BotTab } from "./BotPage";
import type { BotActions } from "./useBots";

export function BotCard({ bot, actions, onOpen }: { bot: Bot; actions: BotActions; onOpen: (tab: BotTab) => void }) {
  const busy = actions.busy === bot.id;
  const about = botAbout(bot);
  return (
    <article className="bots-card" aria-label={bot.name} style={colorStyle(bot.color)}>
      <header>
        <span className="wf-avatar"><Icon name={botIcon(bot)} size={20} /></span>
        <StateChip state={botState(bot)} />
        <span className="spacer" />
        <Menu bot={bot} busy={busy} actions={actions} onOpen={onOpen} />
      </header>
      <h3><button type="button" className="bots-name" title={bot.name} onClick={() => onOpen("chat")}>{bot.name}</button></h3>
      <p className={`bots-about ${about ? "" : "muted"}`} title={about}>{about || "No description yet."}</p>
      <footer>
        {bot.stopped
          ? <Button variant="tonal" icon="play" busy={busy} aria-label={`Start ${bot.name}`} onClick={() => void actions.start(bot)}>Start</Button>
          : <Button variant="tonal" icon="play" aria-label={`Open ${bot.name}`} onClick={() => onOpen("chat")}>Open</Button>}
        <IconButton icon="settings" label={`Settings of ${bot.name}`} title="Settings" onClick={() => onOpen("settings")} />
        <IconButton icon="copy" label={`Duplicate ${bot.name}`} title="Duplicate" disabled={busy} onClick={() => void actions.duplicate(bot)} />
      </footer>
    </article>
  );
}

function Menu({ bot, busy, actions, onOpen }: { bot: Bot; busy: boolean; actions: BotActions; onOpen: (tab: BotTab) => void }) {
  const [open, setOpen] = useState(false);
  const ref = useOutsideClick<HTMLDivElement>(() => setOpen(false));
  const button = useRef<HTMLSpanElement>(null);
  const items = [
    { icon: "chat", label: "Open", act: () => onOpen("chat") },
    { icon: "info", label: "Overview", act: () => onOpen("overview") },
    bot.stopped ? { icon: "play", label: "Start", act: () => void actions.start(bot) } : { icon: "stop", label: "Stop", act: () => void actions.stop(bot) },
    { icon: "settings", label: "Settings", act: () => onOpen("settings") },
    { icon: "copy", label: "Duplicate", act: () => void actions.duplicate(bot) },
    { icon: "delete", label: "Delete…", act: () => void actions.remove(bot) },
  ];
  const onKey = (e: KeyboardEvent) => {
    if (!open) return;
    if (e.key === "Escape" || e.key === "Tab") {
      setOpen(false);
      if (e.key === "Escape") button.current?.querySelector("button")?.focus();
    }
    const move = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (!move) return;
    e.preventDefault();
    const all = [...ref.current!.querySelectorAll<HTMLElement>('[role="menuitem"]')];
    const now = all.indexOf(document.activeElement as HTMLElement);
    all[(now + move + all.length) % all.length]?.focus();
  };
  return (
    <div className="bots-menu" ref={ref} onKeyDown={onKey}>
      <span ref={button}><IconButton icon="more" label={`Actions for ${bot.name}`} title="More" aria-haspopup="menu" aria-expanded={open} busy={busy} onClick={() => setOpen(!open)} /></span>
      {open && (
        <div className="menu" role="menu" aria-label={`Actions for ${bot.name}`}>
          {items.map((i, n) => <button key={i.label} type="button" role="menuitem" autoFocus={n === 0} className={i.icon === "delete" ? "error-text" : undefined} onClick={() => { setOpen(false); i.act(); }}><Icon name={i.icon} size={16} />{i.label}</button>)}
        </div>
      )}
    </div>
  );
}
