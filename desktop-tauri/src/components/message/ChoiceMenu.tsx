import { useEffect, useId, useImperativeHandle, useRef, useState, type KeyboardEvent, type ReactNode, type Ref, type RefObject } from "react";

import { Icon } from "../icons";
import { Spinner } from "../ui";

export interface Choice {
  key: string;
  icon: string;
  /** Of the icon, as a style with --agent. */
  look?: React.CSSProperties;
  label: string;
  hint?: string;
  pick: () => void;
}
export interface ChoiceGroup { title?: string; choices: Choice[] }

/** What a box gives to its menu. */
export interface MenuApi {
  field: RefObject<HTMLTextAreaElement | null>;
  keys: Ref<MenuKeys>;
  /** Write into the box, with the cursor there. */
  put: (text: string, cursor: number) => void;
  /** Take out what was typed for the menu; the rest of the message stays. */
  done: () => void;
  /** Open the clip's window. */
  clip: () => void;
}
/** True: the key was for the menu. */
export interface MenuKeys { onKey: (e: KeyboardEvent) => boolean }

/** The list over a box while an @ or a / is typed. The cursor stays in the box: arrows move in
 * the list, Enter or Tab takes one, and Esc is the box's. */
export function ChoiceMenu({ api, name, groups, busy, note, foot }: {
  api: MenuApi;
  name: string;
  groups: ChoiceGroup[];
  busy?: boolean;
  /** Why there is nothing to take. Enter does nothing then. */
  note?: ReactNode;
  foot?: ReactNode;
}) {
  const id = useId();
  const [at, setAt] = useState(0);
  const all = groups.flatMap((g) => g.choices);
  const chosen = Math.min(at, all.length - 1);
  const list = useRef<HTMLDivElement>(null);
  const open = all.length > 0;
  useImperativeHandle(api.keys, () => ({
    onKey: (e) => {
      const move = { ArrowDown: 1, ArrowUp: -1 }[e.key];
      if (open && move) { setAt((chosen + move + all.length) % all.length); return true; }
      if ((e.key === "Enter" || e.key === "Tab") && !e.shiftKey && open) { setAt(0); all[chosen]!.pick(); return true; }
      return e.key === "Enter" && !e.shiftKey && (!!note || !!busy);
    },
  }));
  useEffect(() => {
    const field = api.field.current;
    if (!field || !open) return;
    field.setAttribute("aria-controls", id);
    field.setAttribute("aria-expanded", "true");
    field.setAttribute("aria-activedescendant", `${id}-${chosen}`);
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView?.({ block: "nearest" });
    return () => { field.removeAttribute("aria-activedescendant"); field.setAttribute("aria-expanded", "false"); };
  }, [api.field, id, open, chosen]);
  if (!open && !note && !busy) return null;
  let n = -1;
  return <div className="choices" ref={list} onMouseDown={(e) => e.preventDefault()}>
    {open && <div role="listbox" id={id} aria-label={name}>
      {groups.filter((g) => g.choices.length).map((g, i) => <div key={g.title ?? i} role="group" aria-label={g.title}>
        {g.title && <p className="choice-head">{g.title}</p>}
        {g.choices.map((c) => {
          const here = ++n;
          return <div key={c.key} id={`${id}-${here}`} role="option" aria-selected={here === chosen} className="choice" style={c.look} onMouseEnter={() => setAt(here)} onClick={() => { setAt(0); c.pick(); }}>
            <Icon name={c.icon} size={17} /><strong className="own-direction">{c.label}</strong>{" "}{c.hint && <span className="small muted ellipsis own-direction grow">{c.hint}</span>}{here === chosen && <span className="kbd" aria-hidden="true">Enter</span>}
          </div>;
        })}
      </div>)}
    </div>}
    {busy && <p className="choice-note small muted"><Spinner small /></p>}
    {note && <p className="choice-note too" role="alert"><Icon name="warning" size={15} />{note}</p>}
    {foot && <p className="choice-note small muted">{foot}</p>}
  </div>;
}
