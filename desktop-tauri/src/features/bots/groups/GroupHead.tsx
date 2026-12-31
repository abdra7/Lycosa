import { useRef, useState, type KeyboardEvent } from "react";

import type { Group } from "../../../api/botGroups";
import { Icon } from "../../../components/icons";
import { Button, useOutsideClick } from "../../../components/ui";
import { StateChip } from "../../workflows/board/AgentCard";
import { colorStyle } from "../../workflows/board/color";
import { botIcon } from "../look";
import { STATES } from "./words";

/** The group's name, which opens the list of groups, and its bots with what they do now. */
export function GroupHead({ group, groups, works, acting, side, onOpen, onNewGroup, onStop, onInvite, onSide }: {
  group: Group; groups: Group[]; works: boolean; acting: boolean; side: boolean;
  onOpen: (id: string) => void; onNewGroup: () => void; onStop: () => void; onInvite: () => void; onSide: () => void;
}) {
  const count = group.members.length;
  return (
    <header className="group-head">
      <div className="group-title">
        <Names group={group} groups={groups} onOpen={onOpen} onNewGroup={onNewGroup} />
        <span className="muted group-count">{count === 1 ? "1 bot" : `${count} bots`} in this chat</span>
        <span className="spacer" />
        {works && <Button variant="outlined" icon="stop" disabled={acting} title="No other bot answers, and the one at work ends" onClick={onStop}>Stop</Button>}
        <Button variant="outlined" icon="list" className="group-side-button" aria-expanded={side} aria-controls="group-side" onClick={onSide}>Bots and activity</Button>
      </div>
      <ul className="group-pills" aria-label="Bots in this chat">
        {group.members.map((m) => (
          <li key={m.bot_id} className="group-pill" style={colorStyle(m.color)}>
            <Icon name={botIcon(m)} size={16} /><span className="ellipsis own-direction" title={m.name}>{m.name}</span><StateChip state={STATES[m.state]} />
          </li>
        ))}
        <li><Button variant="outlined" icon="add" onClick={onInvite}>Invite Bot</Button></li>
      </ul>
    </header>
  );
}

function Names({ group, groups, onOpen, onNewGroup }: { group: Group; groups: Group[]; onOpen: (id: string) => void; onNewGroup: () => void }) {
  const [open, setOpen] = useState(false);
  const ref = useOutsideClick<HTMLDivElement>(() => setOpen(false));
  const button = useRef<HTMLButtonElement>(null);
  const onKey = (e: KeyboardEvent) => {
    if (!open) return;
    if (e.key === "Escape" || e.key === "Tab") {
      setOpen(false);
      if (e.key === "Escape") button.current?.focus();
    }
    const move = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (!move) return;
    e.preventDefault();
    const all = [...ref.current!.querySelectorAll<HTMLElement>('[role^="menuitem"]')];
    all[(all.indexOf(document.activeElement as HTMLElement) + move + all.length) % all.length]?.focus();
  };
  // the open group has its newest name; the list is asked less often
  const listed = groups.map((g) => (g.id === group.id ? group : g));
  return (
    <div className="group-names" ref={ref} onKeyDown={onKey}>
      <h2><button type="button" ref={button} aria-haspopup="menu" aria-expanded={open} title="Your groups" onClick={() => setOpen(!open)}><span className="ellipsis own-direction">{group.name}</span><Icon name="chevron" size={16} /></button></h2>
      {open && (
        <div className="menu" role="menu" aria-label="Your groups">
          {listed.map((g) => <button key={g.id} type="button" role="menuitemradio" aria-checked={g.id === group.id} autoFocus={g.id === group.id} onClick={() => { setOpen(false); onOpen(g.id); }}><span className="group-tick">{g.id === group.id && <Icon name="check" size={16} />}</span><span className="ellipsis own-direction">{g.name}</span></button>)}
          <button type="button" role="menuitem" className="group-menu-new" onClick={() => { setOpen(false); onNewGroup(); }}><span className="group-tick"><Icon name="add" size={16} /></span>New Group Chat</button>
        </div>
      )}
    </div>
  );
}
