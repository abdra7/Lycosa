import { useEffect, useRef, useState, type KeyboardEvent } from "react";

import { isPicture, type Message } from "../../api/attachments";
import { heartbeatAge } from "../../api/format";
import { Icon } from "../icons";
import { IconButton, useOutsideClick } from "../ui";
import type { Stash } from "./stash";

/** The tab on a box, with the number of drafts; a click opens the list of them. */
export function StashTab({ stash, onTake }: { stash: Stash; onTake: (message: Message) => void }) {
  const [open, setOpen] = useState(false);
  const place = useOutsideClick<HTMLDivElement>(() => setOpen(false));
  const first = useRef<HTMLButtonElement>(null);
  useEffect(() => { if (open) first.current?.focus(); }, [open]);
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape" && open) { e.stopPropagation(); setOpen(false); return; }
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (!open || !step) return;
    e.preventDefault();
    const rows = [...e.currentTarget.querySelectorAll<HTMLButtonElement>(".stash-draft")];
    rows[(rows.indexOf(document.activeElement as HTMLButtonElement) + step + rows.length) % rows.length]?.focus();
  };
  if (!stash.list.length) return null;
  const head = <><Icon name="bookmark" size={15} />Stash <b>{stash.list.length}</b></>;
  return <div className="stash" ref={place} onKeyDown={onKey}>
    {!open ? <button type="button" className="stash-tab" aria-expanded={false} title="Drafts that you put aside with Ctrl + S" onClick={() => setOpen(true)}>{head}</button>
      : <div className="stash-list" role="group" aria-label="Stash">
        <button type="button" className="stash-head" aria-expanded onClick={() => setOpen(false)}>{head}<span className="grow" /><Icon name="chevron" size={14} /></button>
        <ul>{stash.list.map((d, i) => <li key={d.id}>
          <button type="button" ref={i ? undefined : first} className="stash-draft" onClick={() => { const draft = stash.take(d.id); setOpen(false); if (draft) onTake(draft.message); }}>
            <Icon name={d.message.pasted.some(isPicture) ? "gallery" : d.message.pasted.length ? "file" : "pen"} size={15} /><span className="grow ellipsis own-direction">{d.message.text.trim() || d.message.pasted.map((p) => p.name).join(", ")}</span><span className="small muted">{heartbeatAge(new Date(d.at).toISOString())}</span>
          </button>
          <IconButton icon="close" label="Delete this draft" onClick={() => stash.take(d.id)} />
        </li>)}</ul>
      </div>}
  </div>;
}
