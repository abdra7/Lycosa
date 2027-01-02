// The cards of a page that one picks from: bots, and the agents of a workflow.

import type { CSSProperties, ReactNode } from "react";

import { Icon } from "./icons";

export const CardGrid = ({ children }: { children: ReactNode }) => <div className="pick-grid">{children}</div>;

/** The whole card opens it; `menu` stands above that. */
export function PickCard({ name, icon, about, style, chips, chosen, menu, onOpen }: { name: string; icon: string; about: string; /** Its color (colorStyle). */ style?: CSSProperties; chips: ReactNode; chosen?: boolean; menu?: ReactNode; onOpen: () => void }) {
  return <article className={`pick-card${chosen ? " chosen" : ""}`} aria-label={name} style={style}>
    <header><span className="wf-avatar"><Icon name={icon} size={21} /></span><span className="spacer" />{menu}</header>
    <h3><button type="button" aria-pressed={chosen} title={name} onClick={onOpen}><bdi>{name}</bdi></button></h3>
    <p className="own-direction" title={about}>{about}</p>
    <footer>{chips}</footer>
  </article>;
}

/** The last place of the grid: another one. */
export const NewCard = ({ label, hint, onClick }: { label: string; hint?: string; onClick: () => void }) =>
  <button type="button" className="pick-card new" onClick={onClick}><Icon name="add" size={22} />{label}{hint && <span className="small muted">{hint}</span>}</button>;

export const Chip = ({ children, title }: { children: ReactNode; title?: string }) => <span className="wf-chip" title={title}><span className="ellipsis">{children}</span></span>;
