import { useState } from "react";

import { friendly } from "../../api/errors";
import { Button, SelectField, TextField } from "../../components/ui";
import { transport } from "../../ipc/transport";
import type { StandaloneStatus } from "../../state/standalone";
import { useToast } from "../../state/toast";

const PUBLIC = "exa,parallel";
const OWN = "searxng";
const ENGINES: { value: string; label: string; where: string }[] = [
  { value: PUBLIC, label: "Exa, then Parallel", where: "The search words go to Exa. When Exa can't answer, they go to Parallel. Both are free and offer this officially." },
  { value: "parallel,exa", label: "Parallel, then Exa", where: "The search words go to Parallel. When Parallel can't answer, they go to Exa. Both are free and offer this officially." },
  { value: "exa,parallel,duckduckgo", label: "Exa, Parallel, then DuckDuckGo (not official)", where: "The search words go to Exa, then to Parallel, then to DuckDuckGo, until one answers. DuckDuckGo offers no official way for programs: it can stop working or be blocked at any time." },
  { value: "duckduckgo", label: "Only DuckDuckGo (not official)", where: "The search words go to DuckDuckGo. It offers no official way for programs: it can stop working or be blocked at any time." },
  { value: OWN, label: "Your own SearXNG", where: "The search words go only to the SearXNG at this address. It must give JSON (search.formats in its settings.yml)." },
];

/** Web search for bots and agents on this computer (ADR-071). Off by default. */
export function WebSearch({ status }: { status: StandaloneStatus }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const saved = status.webSearch ?? null;
  // a SearXNG counts once its address is saved
  const [chosen, setChosen] = useState<string | null>(null);
  const [address, setAddress] = useState(saved?.searxngUrl ?? "");
  const engines = chosen ?? saved?.engines ?? PUBLIC;
  const set = async (web: { engines: string; searxngUrl: string | null } | null) => {
    setBusy(true);
    try {
      await transport().invoke("standalone_set_web_search", { web });
      setChosen(null);
    } catch (e) {
      toast.show(friendly(e), "error");
    } finally {
      setBusy(false);
    }
  };
  const choose = (value: string) => (value === OWN ? setChosen(OWN) : void set({ engines: value, searxngUrl: null }));
  return (
    <div className="stack-8">
      <strong className="small">Web search</strong>
      <label className="row small">
        <input type="checkbox" checked={!!saved} disabled={busy} onChange={(e) => void set(e.target.checked ? { engines: PUBLIC, searxngUrl: null } : null)} />
        Let bots and agents search the web from this computer
      </label>
      {saved && <SelectField label="Search engine" value={engines} onChange={choose} disabled={busy} options={ENGINES.map(({ value, label }) => ({ value, label }))} help={ENGINES.find((e) => e.value === engines)?.where} />}
      {saved && engines === OWN && (
        <div className="stack-8">
          <TextField label="Address of your SearXNG" value={address} onChange={setAddress} placeholder="http://127.0.0.1:8888" maxLength={300} />
          <Button variant="outlined" busy={busy} disabled={!address.trim() || (saved.engines === OWN && address.trim() === saved.searxngUrl)} onClick={() => void set({ engines: OWN, searxngUrl: address.trim() })}>Save address</Button>
        </div>
      )}
      <p className="small muted">
        Every search and every page asks you first and shows the exact words or address. A website that is read sees this
        computer's internet address, as with a browser. It works in the modes Agent and Autonomous, with a folder allowed above.
      </p>
    </div>
  );
}
