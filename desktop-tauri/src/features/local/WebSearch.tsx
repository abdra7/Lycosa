import { useState } from "react";

import { SettingsChoice, SettingsGroup, SettingsRow, SettingsSwitch } from "../../components/settings";
import { Button, TextField } from "../../components/ui";
import type { StandaloneStatus } from "../../state/standalone";
import { useRun } from "./useRun";

const PUBLIC = "exa,parallel";
const OWN = "searxng";
const ENGINES: { value: string; label: string; where: string }[] = [
  { value: PUBLIC, label: "Exa, then Parallel", where: "The search words go to Exa. When Exa can't answer, they go to Parallel. Both are free and offer this officially." },
  { value: "parallel,exa", label: "Parallel, then Exa", where: "The search words go to Parallel. When Parallel can't answer, they go to Exa. Both are free and offer this officially." },
  { value: OWN, label: "Your own SearXNG", where: "The search words go only to the SearXNG at this address. It must give JSON (search.formats in its settings.yml)." },
];

/** Web search for bots and agents on this computer (ADR-071). Off by default. */
export function WebSearch({ status }: { status: StandaloneStatus }) {
  const { busy, run } = useRun();
  const saved = status.webSearch ?? null;
  // a SearXNG counts once its address is saved
  const [chosen, setChosen] = useState<string | null>(null);
  const [address, setAddress] = useState(saved?.searxngUrl ?? "");
  const engines = chosen ?? saved?.engines ?? PUBLIC;
  const set = async (web: { engines: string; searxngUrl: string | null } | null) => { if (await run("standalone_set_web_search", { web })) setChosen(null); };
  const choose = (value: string) => (value === OWN ? setChosen(OWN) : void set({ engines: value, searxngUrl: null }));
  return <SettingsGroup title="Web search">
    <SettingsSwitch title="Let bots and agents search the web from this computer" on={!!saved} disabled={busy} onChange={(on) => void set(on ? { engines: PUBLIC, searxngUrl: null } : null)}
      help="Every search and every page asks you first and shows the exact words or address. A website that is read sees this computer's internet address, as with a browser. It works in the modes Agent and Autonomous, with a folder allowed above." />
    {saved && <SettingsRow title="Search engine" help={ENGINES.find((e) => e.value === engines)?.where}><SettingsChoice label="Search engine" value={engines} disabled={busy} options={ENGINES} onChange={choose} /></SettingsRow>}
    {saved && engines === OWN && <div className="set-row wide"><div className="row wrap set-field">
      <div className="grow"><TextField label="Address of your SearXNG" value={address} onChange={setAddress} placeholder="http://127.0.0.1:8888" maxLength={300} /></div>
      <Button variant="outlined" busy={busy} disabled={!address.trim() || (saved.engines === OWN && address.trim() === saved.searxngUrl)} onClick={() => void set({ engines: OWN, searxngUrl: address.trim() })}>Save address</Button>
    </div></div>}
  </SettingsGroup>;
}
