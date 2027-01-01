import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { Icon } from "./icons";
import { IconButton } from "./ui";

export interface MenuItem { icon: string; label: string; run: () => void; disabled?: boolean; danger?: boolean; /** The one that counts now. */ chosen?: boolean; /** Its icon upside down. */ turned?: boolean }
/** Groups stand apart, with a name when they have one. */
export type MenuGroup = MenuItem[] | { title: string; items: MenuItem[] };

const GAP = 4;

/** A button with a list under it, over everything: no panel cuts it off. Arrows, Home, End and
 * Escape work in it. */
export function MenuButton({ label, icon = "more", busy, groups, children, className, title, disabled }: {
  label: string; icon?: string; busy?: boolean; groups: MenuGroup[]; /** The button's own look; without it, an icon. */ children?: ReactNode; className?: string; title?: string; disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const place = useRef<HTMLSpanElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [at, setAt] = useState<{ left: number; top: number } | null>(null);
  useLayoutEffect(() => {
    if (!open || !place.current || !menu.current) return;
    const button = place.current.getBoundingClientRect();
    const { offsetWidth: w, offsetHeight: h } = menu.current;
    const below = button.bottom + GAP + h <= window.innerHeight - 8;
    setAt({ left: Math.max(8, Math.min(button.left, window.innerWidth - w - 8)), top: below ? button.bottom + GAP : Math.max(8, button.top - GAP - h) });
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    const outside = (e: MouseEvent) => { const to = e.target as Node; if (!menu.current?.contains(to) && !place.current?.contains(to)) close(); };
    document.addEventListener("mousedown", outside);
    window.addEventListener("resize", close);
    return () => { document.removeEventListener("mousedown", outside); window.removeEventListener("resize", close); };
  }, [open]);
  const back = () => place.current?.querySelector("button")?.focus();
  const onKey = (e: KeyboardEvent) => {
    if (e.key === "Escape" || e.key === "Tab") { e.preventDefault(); e.stopPropagation(); setOpen(false); back(); return; }
    const items = [...menu.current!.querySelectorAll<HTMLButtonElement>('[role^="menuitem"]:not(:disabled)')];
    const now = items.indexOf(document.activeElement as HTMLButtonElement);
    const to = { ArrowDown: now + 1, ArrowUp: now - 1, Home: 0, End: items.length - 1 }[e.key];
    if (to === undefined || !items.length) return;
    e.preventDefault();
    items[(to + items.length) % items.length]!.focus();
  };
  const shared = { "aria-haspopup": "menu" as const, "aria-expanded": open, title, disabled, onClick: () => { setAt(null); setOpen(!open); } };
  const first = groups.flatMap((g) => (Array.isArray(g) ? g : g.items)).find((i) => !i.disabled);
  return <span className={`menu-button ${className ?? ""}`} ref={place}>
    {children ? <button type="button" aria-label={label} {...shared}>{children}</button> : <IconButton icon={icon} label={label} busy={busy} {...shared} title={title ?? label} />}
    {open && createPortal(<div ref={menu} className="menu floating" role="menu" aria-label={label} style={at ?? { opacity: 0 }} onKeyDown={onKey}>
      {groups.map((g, n) => {
        const { title: name, items } = Array.isArray(g) ? { title: null, items: g } : g;
        return <div key={n} role="group" aria-label={name ?? undefined}>
          {name && <p className="menu-group" aria-hidden="true">{name}</p>}
          {items.map((i) => <button key={i.label} type="button" role={i.chosen === undefined ? "menuitem" : "menuitemradio"} aria-checked={i.chosen} autoFocus={i === first} disabled={i.disabled} className={i.danger ? "error-text" : undefined} onClick={() => { setOpen(false); back(); i.run(); }}>
              {i.turned ? <span className="turned"><Icon name={i.icon} size={16} /></span> : <Icon name={i.icon} size={16} />}<span className="grow ellipsis">{i.label}</span>{i.chosen && <Icon name="check" size={16} />}
            </button>)}
        </div>;
      })}
    </div>, document.body)}
  </span>;
}
