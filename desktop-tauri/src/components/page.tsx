// The head of a page and its tabs: each of them exists once.

import { useId, type KeyboardEvent, type ReactNode } from "react";

/** `about`: one muted line below the name. `children`: what can be done, at the right. */
export function PageHeader({ title, about, mark, children }: { title: string; about?: ReactNode; /** Beside the name, such as a state. */ mark?: ReactNode; children?: ReactNode }) {
  return <header className="page-top">
    <div className="grow"><div className="page-name"><h1><bdi>{title}</bdi></h1>{mark}</div>{about && <p className="muted">{about}</p>}</div>
    {children && <div className="page-deeds">{children}</div>}
  </header>;
}

/** Pills over the parts of a page. The arrow keys go from one to the next. */
export function Tabs<T extends string>({ label, tabs, value, onChange, children, end }: { label: string; tabs: { value: T; label: string }[]; value: T; onChange: (tab: T) => void; children: ReactNode; /** At the right of them. */ end?: ReactNode }) {
  const id = useId();
  const onKey = (e: KeyboardEvent) => {
    const now = tabs.findIndex((t) => t.value === value);
    const to = { ArrowRight: now + 1, ArrowLeft: now - 1, Home: 0, End: tabs.length - 1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    const next = tabs[(to + tabs.length) % tabs.length]!.value;
    onChange(next);
    document.getElementById(`${id}-${next}`)?.focus();
  };
  return <>
    <div className="tabs-row">
      <div className="tabs" role="tablist" aria-label={label} onKeyDown={onKey}>
        {tabs.map((t) => <button key={t.value} type="button" role="tab" id={`${id}-${t.value}`} aria-selected={t.value === value} aria-controls={`${id}-body`} tabIndex={t.value === value ? 0 : -1} onClick={() => onChange(t.value)}>{t.label}</button>)}
      </div>
      {end}
    </div>
    <div role="tabpanel" id={`${id}-body`} aria-labelledby={`${id}-${value}`} className="tabs-body">{children}</div>
  </>;
}
