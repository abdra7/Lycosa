import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { useNodes } from "../../api/queries";
import { Banner, Button, TextField } from "../../components/ui";
import { transport } from "../../ipc/transport";
import type { StandaloneStatus } from "../../state/standalone";
import { useToast } from "../../state/toast";

type Wanted = { sites: string; visible: boolean } | null;

/** A browser for bots and agents on this computer (ADR-075). Off by default. */
export function BrowserSwitch({ status }: { status: StandaloneStatus }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const saved = status.browser ?? null;
  const [typed, setTyped] = useState<string | null>(null);
  const sites = typed ?? saved?.sites ?? "";
  const missing = useMissing(!!saved && !busy, status.localNodeName ?? null);
  const set = async (browser: Wanted) => {
    setBusy(true);
    try {
      await transport().invoke("standalone_set_browser", { browser });
      setTyped(null);
    } catch (e) {
      toast.show(friendly(e), "error");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="stack-8">
      <strong className="small">Browser</strong>
      <label className="row small">
        <input type="checkbox" checked={!!saved} disabled={busy} onChange={(e) => void set(e.target.checked ? { sites: "", visible: true } : null)} />
        Let bots and agents use a browser on this computer
      </label>
      {missing && <Banner kind="warning">{missing}</Banner>}
      {saved && (
        <div className="stack-8">
          <TextField label="Websites to open and read without a question" value={sites} onChange={setTyped} multiline rows={4} maxLength={10_000} placeholder={"github.com\n*.example.com"} help="One per line. *.example.com means every website that ends in .example.com. Every other website asks you first." />
          <Button variant="outlined" busy={busy} disabled={typed === null || typed.trim() === saved.sites} onClick={() => void set({ sites, visible: saved.visible })}>Save websites</Button>
          <label className="row small">
            <input type="checkbox" checked={saved.visible} disabled={busy} onChange={(e) => void set({ sites: saved.sites, visible: e.target.checked })} />
            Show its window, so you can see what the agent does
          </label>
        </div>
      )}
      <p className="small muted">
        It uses the Microsoft Edge or Google Chrome of this computer, in a new window without your sign-ins. Every click, every
        text and every download asks you first and names the website and the button. It never types a password, and a website
        never reaches the devices of your home or Lycosa. It works in the modes Agent and Autonomous, with a folder allowed
        above; the mode Plan only reads the websites on your list. An agent of a workflow has it only when you turn it on in its settings.
      </p>
    </div>
  );
}

/** Why the browser can't work here although it is on: no Edge and no Chrome. */
function useMissing(on: boolean, name: string | null): string | null {
  const nodes = useNodes();
  const id = nodes.data?.find((n) => n.name === name && n.status === "online")?.id ?? null;
  const offer = useQuery({ queryKey: ["agent", "workspaces", id], queryFn: () => api.agentNodeWorkspaces(id!), enabled: on && !!id, retry: false });
  const browser = on ? offer.data?.browser : null;
  return browser && !browser.available ? browser.reason ?? "The browser can't start on this computer." : null;
}
