import { useEffect, useRef, useState } from "react";

import { Icon } from "../../components/icons";
import { useNav } from "../../state/nav";
import { useStandalone } from "../../state/standalone";
import { fitsWords, settingsFor } from "./pages";

/** The pages of Settings, beside the left bar. `/` goes to the search, unless one writes. */
export function SettingsList({ onLeave }: { onLeave: () => void }) {
  const nav = useNav();
  const { info } = useStandalone();
  const [words, setWords] = useState("");
  const search = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const at = e.target as HTMLElement | null;
      if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || at?.closest?.("input, textarea, select, [contenteditable], [role=dialog]")) return;
      e.preventDefault();
      search.current?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const groups = settingsFor(!!info?.standaloneAvailable).map((g) => ({ ...g, pages: g.pages.filter((p) => fitsWords(words, p.label, p.help)) })).filter((g) => g.pages.length);
  return <>
    <button type="button" className="panel-back" onClick={onLeave}><Icon name="back" size={16} />Back</button>
    <label className="panel-search">
      <Icon name="search" size={15} />
      <input ref={search} type="search" aria-label="Search settings" placeholder="Search settings" value={words} onChange={(e) => setWords(e.target.value)}
        onKeyDown={(e) => {
          const first = groups[0]?.pages[0];
          if (e.key === "Enter" && first) { nav.go(first.id); setWords(""); }
          if (e.key === "Escape") { setWords(""); e.currentTarget.blur(); }
        }} />
      <kbd>/</kbd>
    </label>
    <nav aria-label="Settings" className="panel-list">
      {groups.map((g) => <section key={g.group} aria-label={g.group}>
        <h2 className="panel-group">{g.group}</h2>
        {g.pages.map((p) => <button key={p.id} type="button" className="panel-row" aria-current={nav.section === p.id ? "page" : undefined} aria-description={p.help} onClick={() => nav.go(p.id)}><Icon name={p.icon} size={17} /><span className="ellipsis">{p.label}</span></button>)}
      </section>)}
      {!groups.length && <p className="small muted panel-none" role="status">Nothing in Settings has this name.</p>}
    </nav>
  </>;
}
