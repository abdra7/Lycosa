import { useId, useState, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";

import type { Effort } from "../../api/types";
import { Icon } from "../../components/icons";
import { fitting } from "../../components/message/typing";
import { Spinner } from "../../components/ui";
import { useFloating } from "../../components/useFloating";
import { EFFORT_LABELS } from "../tasks/SessionSettings";
import { useModelGroups, type ModelChoice, type NowModel } from "./models";

/** What a chat thinks with, and how to change it: from useCommands, which asks before files may go
 * to another provider. */
export interface ModelPlace { /** Only models of accounts that can use tools. */ acts?: boolean; settings: NowModel; node_id: string | null; onModel: (model: ModelChoice) => void; onEffort: (effort: Effort | null) => void }

/** The one way to choose a model, in every chat: its name on a button, and under it all models with
 * a search and how much the chosen one thinks. */
export function ModelPicker({ place, label, children, disabled, more, className }: {
  place: ModelPlace; label: string; /** The button's text. */ children: ReactNode; disabled?: boolean; /** The rest of the settings. */ more?: { label: string; run: () => void }; className?: string;
}) {
  const { open, setOpen, place: button, panel, style, toggle } = useFloating();
  const close = () => { setOpen(false); button.current?.querySelector("button")?.focus(); };
  return <span className={`menu-button ${className ?? ""}`} ref={button}>
    <button type="button" className="talk-model" aria-label={label} aria-haspopup="dialog" aria-expanded={open} title="Another model, or how much it thinks" disabled={disabled} onClick={toggle}><span className="ellipsis">{children}</span><Icon name="chevron" size={14} /></button>
    {open && createPortal(<div ref={panel} className="menu floating pick-model" role="dialog" aria-label="Choose a model" style={style} onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } }}>
      <Models place={place} more={more} onClose={close} />
    </div>, document.body)}
  </span>;
}

function Models({ place, more, onClose }: { place: ModelPlace; more?: { label: string; run: () => void }; onClose: () => void }) {
  const id = useId();
  const [words, setWords] = useState("");
  const [at, setAt] = useState(0);
  const { groups, busy } = useModelGroups(place.settings, place.node_id, place.acts);
  const found = groups.map((g) => ({ ...g, models: fitting(words, g.models, (m) => `${m.label} ${m.settings.model} ${g.title}`) })).filter((g) => g.models.length);
  const all = found.flatMap((g) => g.models);
  const now = groups.flatMap((g) => g.models).find((m) => m.now);
  const marked = Math.min(at, all.length - 1);
  const take = (model: ModelChoice) => { onClose(); if (!model.now) place.onModel(model); };
  const onKey = (e: KeyboardEvent) => {
    const move = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (move && all.length) { e.preventDefault(); setAt((marked + move + all.length) % all.length); }
    if (e.key === "Enter" && all[marked]) { e.preventDefault(); take(all[marked]); }
  };
  const level = place.settings.reasoning_effort ?? null;
  return <>
    <label className="panel-search"><Icon name="search" size={15} />
      <input type="search" autoFocus role="combobox" aria-expanded aria-controls={id} aria-activedescendant={all.length ? `${id}-${marked}` : undefined} aria-label="Search models" placeholder="Search models" value={words} onChange={(e) => { setWords(e.target.value); setAt(0); }} onKeyDown={onKey} />
    </label>
    <div className="pick-model-list" id={id} role="listbox" aria-label="Models">
      {found.map((g) => <div key={g.title} role="group" aria-label={g.title}>
        <p className="menu-group" aria-hidden="true">{g.title}</p>
        {g.models.map((m) => { const n = all.indexOf(m); return <div key={m.key} id={`${id}-${n}`} role="option" aria-selected={n === marked} className="pick-model-row" ref={n === marked ? (el) => el?.scrollIntoView?.({ block: "nearest" }) : undefined} onMouseMove={() => setAt(n)} onClick={() => take(m)}>
          <span className="grow ellipsis">{m.label}</span>{m.hint && <span className="small muted ellipsis">{m.hint}</span>}{m.now && <Icon name="check" size={16} />}
        </div>; })}
      </div>)}
      {!all.length && (busy ? <p className="pick-model-none"><Spinner small /></p> : <p className="pick-model-none small muted" role="status">{words.trim() ? "No model has this name." : "No model is connected yet. Connect one under Settings → Providers."}</p>)}
    </div>
    {!!now?.levels.length && <div className="pick-model-effort" role="group" aria-label="How much it thinks">
      <span className="small muted">Thinks</span>
      {[null, ...now.levels].map((l) => <button key={l ?? "default"} type="button" aria-pressed={l === level} onClick={() => { onClose(); if (l !== level) place.onEffort(l); }}>{l ? EFFORT_LABELS[l] : "Default"}</button>)}
    </div>}
    {more && <button type="button" className="pick-model-more" onClick={() => { onClose(); more.run(); }}><Icon name="settings" size={16} />{more.label}</button>}
  </>;
}
