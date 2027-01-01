import { useState } from "react";

import { principalName } from "../../api/types";
import { Icon } from "../../components/icons";
import { IconButton, useConfirm, useOutsideClick } from "../../components/ui";
import type { BarState } from "../../state/bar";
import { useNav } from "../../state/nav";
import { activeProfile, usePrincipal, useSession } from "../../state/session";
import { useTheme } from "../../state/theme";
import { AddControllerDialog } from "../setup/ConnectionForm";

/** One button for the three states of the left bar, and what each click brings. */
const NEXT_BAR: Record<BarState, { to: BarState; icon: string; label: string }> = {
  icons: { to: "open", icon: "expand", label: "Show the names in the left bar" },
  open: { to: "hidden", icon: "collapse", label: "Hide the left bar" },
  hidden: { to: "icons", icon: "view", label: "Show the left bar" },
};

/** The only header. Between its buttons the window can be held (components/WindowFrame).
 * `waiting`: how many agents wait for the user. A click brings their cards back. */
export function TopBar({ bar, onBar, panel, onPanel, title, cards, onCards, onSearch, connected, waiting, onWaiting }: {
  bar: BarState; onBar: (state: BarState) => void; /** Null: the page has no list. */ panel: boolean | null; onPanel: () => void; /** Where the page says what is open. */ title: (place: HTMLElement | null) => void; cards: boolean; onCards: () => void; onSearch: () => void; connected: boolean; waiting: number; onWaiting: () => void;
}) {
  const nav = useNav();
  const session = useSession();
  const keychain = session.status.phase === "ready" ? session.status.session.keychainPersistent : true;
  return (
    <header className="top-bar" aria-label="Application header">
      <IconButton icon={NEXT_BAR[bar].icon} label={NEXT_BAR[bar].label} onClick={() => onBar(NEXT_BAR[bar].to)} />
      {panel !== null && <IconButton icon="list" label={panel ? "Hide the list" : "Show the list"} aria-pressed={panel} onClick={onPanel} />}
      <IconButton icon="back" label="Go back" disabled={!nav.before} onClick={() => nav.before?.()} />
      <IconButton icon="next" label="Go forward" disabled={!nav.after} onClick={() => nav.after?.()} />
      <span className="spacer" />
      <div className="top-title" ref={title} />
      <span className="spacer" />
      {!connected && <span className="chip small late-chip" title="Lycosa tries again by itself">connecting…</span>}
      {waiting > 0 && <button type="button" className="chip waiting-chip" title="Show their cards again" onClick={onWaiting}><Icon name="bell" size={16} />{waiting} wait{waiting === 1 ? "s" : ""} for you</button>}
      {!keychain && (
        <span className="chip small" title="No OS keychain is available, so sign-ins last until the app closes.">
          <Icon name="lock" size={14} /> sign-in not saved
        </span>
      )}
      <button type="button" className="find-button" onClick={onSearch}><Icon name="search" size={15} />Search<kbd>Ctrl K</kbd></button>
      <IconButton icon="grid" label={cards ? "Hide the cards at the right (Ctrl + J)" : "Show the cards at the right (Ctrl + J)"} aria-pressed={cards} onClick={onCards} />
      <Account />
    </header>
  );
}

/** Who is signed in, the controllers, dark or light, and the way out. */
function Account() {
  const session = useSession();
  const principal = usePrincipal();
  const theme = useTheme();
  const profile = activeProfile(session.status);
  const profiles = session.status.phase === "ready" ? session.status.session.profiles : [];
  const [open, setOpen] = useState(false);
  const [adding, setAdding] = useState(false);
  const ref = useOutsideClick<HTMLDivElement>(() => setOpen(false));
  const { confirm, element } = useConfirm();
  const then = (what: () => void) => () => { setOpen(false); what(); };
  const remove = async () => {
    if (!profile) return;
    const ok = await confirm({
      title: `Remove ${profile.name}?`,
      message: "The saved connection and its sign-in are removed from this app. The controller and its data are not touched.",
      confirmLabel: "Remove",
      danger: true,
    });
    if (ok) await session.removeProfile(profile.id);
  };
  const dark = theme.mode === "dark";
  return (
    <div className="account" ref={ref} onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}>
      <IconButton icon="person" label="Account and controllers" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((v) => !v)} />
      {open && (
        <div className="menu" role="menu" aria-label="Account and controllers">
          <p className="menu-who"><strong className="ellipsis">{principalName(principal)}</strong><span className="small muted">{principal.role}</span></p>
          <div role="group" aria-label="Controllers">
            <p className="menu-group">Controllers</p>
            {profiles.map((p) => <button key={p.id} role="menuitemradio" aria-checked={p.id === profile?.id} title={p.baseUrl} onClick={then(() => { if (p.id !== profile?.id) void session.switchProfile(p.id); })}>
              <Icon name={p.kind === "local" ? "computer" : "hub"} size={16} /><span className="grow ellipsis">{p.name}</span>{p.id === profile?.id && <Icon name="check" size={16} />}
            </button>)}
            <button role="menuitem" onClick={then(() => setAdding(true))}><Icon name="link" size={16} /> Add controller…</button>
            {profile && <button role="menuitem" onClick={then(() => void remove())}><Icon name="delete" size={16} /><span className="ellipsis">Remove “{profile.name}”…</span></button>}
          </div>
          <div className="menu-rest" role="group" aria-label="This app">
            <button role="menuitem" onClick={then(theme.toggle)}><Icon name={dark ? "sun" : "moon"} size={16} /> {dark ? "Light mode" : "Dark mode"}</button>
            <button role="menuitem" onClick={then(() => void session.logout())}><Icon name="logout" size={16} /> Sign out</button>
          </div>
        </div>
      )}
      {adding && <AddControllerDialog onClose={() => setAdding(false)} />}
      {element}
    </div>
  );
}
