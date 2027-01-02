// The rows of a page of Settings (mockup 04): what it is at the left, the choice at the right.

import { useId, type ReactNode } from "react";

import { Icon } from "./icons";

/** Rows that belong together, in one card below their name. */
export function SettingsGroup({ title, children }: { title: string; children: ReactNode }) {
  return <section className="set-group"><h2>{title}</h2><div className="set-card">{children}</div></section>;
}

/** `wide`: what is chosen needs the whole width, and stands below. */
export function SettingsRow({ title, help, children, wide }: { title: string; help?: ReactNode; children?: ReactNode; wide?: boolean }) {
  return <div className={`set-row${wide ? " wide" : ""}`}>
    <div className="set-what"><p className="set-name">{title}</p>{help && <p className="small muted">{help}</p>}</div>
    {children && <div className="set-choice">{children}</div>}
  </div>;
}

/** A row with a switch: the whole name can be clicked. */
export function SettingsSwitch({ title, help, on, disabled, onChange }: { title: string; help?: ReactNode; on: boolean; disabled?: boolean; onChange: (on: boolean) => void }) {
  const id = useId();
  return <div className="set-row">
    <div className="set-what"><label className="set-name" htmlFor={id}>{title}</label>{help && <p className="small muted" id={`${id}-help`}>{help}</p>}</div>
    <div className="set-choice"><input id={id} type="checkbox" role="switch" className="switch" checked={on} disabled={disabled} aria-describedby={help ? `${id}-help` : undefined} onChange={(e) => onChange(e.target.checked)} /></div>
  </div>;
}

/** A list to choose from, in a row. */
export function SettingsChoice({ label, value, options, disabled, onChange }: { label: string; value: string; options: { value: string; label: string }[]; disabled?: boolean; onChange: (value: string) => void }) {
  return <select className="select set-select" aria-label={label} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>{options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select>;
}

/** A whole row that leads somewhere. */
export const SettingsLink = ({ title, help, onClick }: { title: string; help?: string; onClick: () => void }) =>
  <button type="button" className="set-row set-link" onClick={onClick}><span className="set-what"><span className="set-name">{title}</span>{help && <span className="small muted">{help}</span>}</span><Icon name="arrow" size={16} /></button>;
