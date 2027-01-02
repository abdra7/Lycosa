// The parts of a list beside the left bar. Every page's list is made of them.

import { useEffect, useRef, type KeyboardEvent, type ReactNode } from "react";

import { Icon } from "./icons";
import { StatusDot } from "./ui";

/** `/` goes to the search, unless one writes. `inPage`: a page has its own one beside the list's. */
export function PanelSearch({ label, value, onChange, onEnter, inPage }: { label: string; value: string; onChange: (words: string) => void; /** Take the first one that was found. */ onEnter?: () => void; inPage?: boolean }) {
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (inPage) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      const at = e.target as HTMLElement | null;
      if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || at?.closest?.("input, textarea, select, [contenteditable], [role=dialog]")) return;
      e.preventDefault();
      field.current?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [inPage]);
  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" && onEnter) onEnter();
    if (e.key === "Escape") { onChange(""); e.currentTarget.blur(); }
  };
  return <label className="panel-search">
    <Icon name="search" size={15} />
    <input ref={field} type="search" aria-label={label} placeholder={label} value={value} onChange={(e) => onChange(e.target.value)} onKeyDown={onKeyDown} />
    {!inPage && <kbd>/</kbd>}
  </label>;
}

export function PanelHead({ title, about }: { title: string; about?: string }) {
  return <header className="panel-head"><h2>{title}</h2>{about && <p className="small muted ellipsis" title={about}>{about}</p>}</header>;
}

export function PanelGroup({ title, children }: { title: string; children: ReactNode }) {
  return <section aria-label={title}><h3 className="panel-group">{title}</h3>{children}</section>;
}

/** One line of the list. `menu` stands at its end while the mouse or the keyboard is there. */
export function PanelRow({ label, about, dot, icon, end, current, title, description, onClick, menu }: {
  label: string; /** Muted, behind the name. */ about?: string; dot?: string; icon?: string; end?: ReactNode; current?: boolean; title?: string; /** What the dot says. */ description?: string; onClick: () => void; menu?: ReactNode;
}) {
  return <div className={`panel-item${menu ? " has-menu" : ""}`}>
    <button type="button" className="panel-row" aria-current={current ? "page" : undefined} aria-description={description} title={title} onClick={onClick}>
      {dot ? <StatusDot color={dot} /> : icon && <Icon name={icon} size={17} />}
      <span className="grow ellipsis"><bdi>{label}</bdi>{about && <>{" "}<span className="muted">· {about}</span></>}</span>
      {end !== undefined && <>{" "}<span className="panel-end small muted">{end}</span></>}
    </button>
    {menu}
  </div>;
}
