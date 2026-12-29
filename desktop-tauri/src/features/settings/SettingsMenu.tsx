// Settings at the bottom of the menu, and the panel it opens (ADR-079).

import { useEffect, useRef, useState, type KeyboardEvent } from "react";

import { Icon } from "../../components/icons";
import { useOutsideClick } from "../../components/ui";
import { useNav, type Section } from "../../state/nav";
import { useStandalone } from "../../state/standalone";
import "../../styles/settings.css";

interface Entry {
  id: Section;
  label: string;
  help: string;
  icon: string;
}

const OWN: Entry[] = [
  { id: "usage", label: "Usage", help: "Tokens and costs of your models", icon: "usage" },
  { id: "appearance", label: "Appearance", help: "Dark or light", icon: "palette" },
  { id: "about", label: "About", help: "Version, license and links", icon: "info" },
];
const SYSTEM: Entry[] = [
  { id: "providers", label: "Providers", help: "Model providers, plans and API keys", icon: "providers" },
  { id: "admin", label: "Admin", help: "API keys and the audit log", icon: "admin" },
  { id: "local", label: "This computer", help: "Services, network, local node and data", icon: "computer" },
];
const PAGES = [...OWN, ...SYSTEM].map((e) => e.id);

export function SettingsMenu() {
  const nav = useNav();
  const { info } = useStandalone();
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const ref = useOutsideClick<HTMLDivElement>(() => setOpen(false));
  const close = () => {
    setOpen(false);
    button.current?.focus();
  };
  return (
    <div className="nav-settings" ref={ref}>
      <button ref={button} className="nav-item" aria-haspopup="menu" aria-expanded={open} aria-current={PAGES.includes(nav.section) ? "page" : undefined} onClick={() => setOpen((v) => !v)}>
        <span className="pill">
          <Icon name="settings" size={20} />
        </span>
        Settings
      </button>
      {open && (
        <SettingsPanel
          // only where the app can run a controller itself
          system={info?.standaloneAvailable ? SYSTEM : SYSTEM.filter((e) => e.id !== "local")}
          current={nav.section}
          onOpen={(section) => {
            close();
            nav.go(section);
          }}
          onClose={close}
        />
      )}
    </div>
  );
}

function SettingsPanel({ system, current, onOpen, onClose }: { system: Entry[]; current: Section; onOpen: (s: Section) => void; onClose: () => void }) {
  const list = useRef<HTMLDivElement>(null);
  const rows = () => [...(list.current?.querySelectorAll<HTMLButtonElement>("[role=menuitem]") ?? [])];
  useEffect(() => {
    const all = rows();
    (all.find((r) => r.hasAttribute("aria-current")) ?? all[0])?.focus();
  }, []);

  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape") {
      e.stopPropagation();
      return onClose();
    }
    if (e.key === "Tab") return onClose(); // and on to the next button from there
    const all = rows();
    const at = all.indexOf(document.activeElement as HTMLButtonElement);
    const to = { ArrowDown: at + 1, ArrowUp: at < 0 ? -1 : at - 1, Home: 0, End: -1 }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    all.at(to % all.length)?.focus();
  };

  const row = (e: Entry) => (
    <button key={e.id} type="button" role="menuitem" tabIndex={-1} className="settings-row" aria-label={e.label} aria-description={e.help} aria-current={current === e.id ? "page" : undefined} onClick={() => onOpen(e.id)}>
      <Icon name={e.icon} size={20} />
      <span className="grow">
        <span className="settings-name">{e.label}</span>
        <span className="settings-help">{e.help}</span>
      </span>
      <Icon name="chevron" size={16} className="settings-arrow" />
    </button>
  );
  return (
    <div className="settings-panel" onKeyDown={onKeyDown}>
      <div className="settings-head">
        <span className="settings-tile">
          <Icon name="settings" size={20} />
        </span>
        <div>
          <h2 id="settings-title">Settings</h2>
          <p className="muted">Your usage, your providers and this app</p>
        </div>
      </div>
      <div ref={list} role="menu" aria-labelledby="settings-title">
        {OWN.map(row)}
        <div role="group" aria-labelledby="settings-system">
          <div id="settings-system" className="settings-group">
            System &amp; access
          </div>
          {system.map(row)}
        </div>
      </div>
    </div>
  );
}
