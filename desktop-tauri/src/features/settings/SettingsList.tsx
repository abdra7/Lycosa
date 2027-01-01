import { useState } from "react";

import { Icon } from "../../components/icons";
import { PanelGroup, PanelRow, PanelSearch } from "../../components/panel";
import { useNav } from "../../state/nav";
import { useStandalone } from "../../state/standalone";
import { fitsWords, settingsFor } from "./pages";

/** The pages of Settings, beside the left bar. */
export function SettingsList({ onLeave }: { onLeave: () => void }) {
  const nav = useNav();
  const { info } = useStandalone();
  const [words, setWords] = useState("");
  const groups = settingsFor(!!info?.standaloneAvailable).map((g) => ({ ...g, pages: g.pages.filter((p) => fitsWords(words, p.label, p.help)) })).filter((g) => g.pages.length);
  return <>
    <button type="button" className="panel-back" onClick={onLeave}><Icon name="back" size={16} />Back</button>
    <PanelSearch label="Search settings" value={words} onChange={setWords} onEnter={() => { const first = groups[0]?.pages[0]; if (first) { nav.go(first.id); setWords(""); } }} />
    <nav aria-label="Settings" className="panel-list">
      {groups.map((g) => <PanelGroup key={g.group} title={g.group}>
        {g.pages.map((p) => <PanelRow key={p.id} label={p.label} icon={p.icon} current={nav.section === p.id} description={p.help} onClick={() => nav.go(p.id)} />)}
      </PanelGroup>)}
      {!groups.length && <p className="small muted panel-none" role="status">Nothing in Settings has this name.</p>}
    </nav>
  </>;
}
