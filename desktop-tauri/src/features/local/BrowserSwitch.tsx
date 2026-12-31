import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { useNodes } from "../../api/queries";
import { Banner, Button, SelectField, TextField } from "../../components/ui";
import { transport } from "../../ipc/transport";
import type { StandaloneStatus } from "../../state/standalone";
import { useToast } from "../../state/toast";

type Wanted = { sites: string; visible: boolean; app: string } | null;
const NAMES: Record<string, string> = { edge: "Microsoft Edge", chrome: "Google Chrome", brave: "Brave" };

/** A browser for bots and agents on this computer (ADR-075). Off by default. */
export function BrowserSwitch({ status }: { status: StandaloneStatus }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const saved = status.browser ?? null;
  const [typed, setTyped] = useState<string | null>(null);
  const sites = typed ?? saved?.sites ?? "";
  const app = saved?.app ?? "";
  const queries = useQueryClient();
  const offer = useOffer(!!saved && !busy, status.localNodeName ?? null);
  const missing = offer && !offer.available ? offer.reason ?? "The browser can't start on this computer." : null;
  const here = offer?.browsers ?? [];
  const set = async (browser: Wanted) => {
    setBusy(true);
    try {
      await transport().invoke("standalone_set_browser", { browser });
      setTyped(null);
      void queries.invalidateQueries({ queryKey: ["agent", "workspaces"] });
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
        <input type="checkbox" checked={!!saved} disabled={busy} onChange={(e) => void set(e.target.checked ? { sites: "", visible: true, app: "" } : null)} />
        Let bots and agents use a browser on this computer
      </label>
      {missing && <Banner kind="warning">{missing}</Banner>}
      {saved && (
        <div className="stack-8">
          <SelectField
            label="Browser that agents use"
            value={app || "auto"}
            disabled={busy}
            onChange={(value) => void set({ sites: saved.sites, visible: saved.visible, app: value === "auto" ? "" : value })}
            options={[
              { value: "auto", label: here[0] ? `Automatic (${here[0].name})` : "Automatic" },
              ...here.map((b) => ({ value: b.id, label: b.name })),
              ...(app && !here.some((b) => b.id === app) ? [{ value: app, label: NAMES[app] ?? app }] : []),
            ]}
            help="Only the ones that are installed here. Your own windows, sign-ins and history stay out of it."
          />
          <TextField label="Websites to open and read without a question" value={sites} onChange={setTyped} multiline rows={4} maxLength={10_000} placeholder={"github.com\n*.example.com"} help="One per line. *.example.com means every website that ends in .example.com. Every other website asks you first." />
          <Button variant="outlined" busy={busy} disabled={typed === null || typed.trim() === saved.sites} onClick={() => void set({ sites, visible: saved.visible, app })}>Save websites</Button>
          <label className="row small">
            <input type="checkbox" checked={saved.visible} disabled={busy} onChange={(e) => void set({ sites: saved.sites, visible: e.target.checked, app })} />
            Show its window, with the agent's mouse and name, so you can see what it does
          </label>
        </div>
      )}
      <p className="small muted">
        It uses the Microsoft Edge, Google Chrome or Brave of this computer, in a new window without your sign-ins. Every click, every
        text and every download asks you first and names the website and the button. It never types a password, and a website
        never reaches the devices of your home or Lycosa. It works in the modes Agent and Autonomous, with a folder allowed
        above; the mode Plan only reads the websites on your list. An agent of a workflow has it only when you turn it on in its settings.
      </p>
    </div>
  );
}

/** What this computer says about its browsers. */
function useOffer(on: boolean, name: string | null) {
  const nodes = useNodes();
  const id = nodes.data?.find((n) => n.name === name && n.status === "online")?.id ?? null;
  const offer = useQuery({ queryKey: ["agent", "workspaces", id], queryFn: () => api.agentNodeWorkspaces(id!), enabled: on && !!id, retry: false });
  return on ? offer.data?.browser ?? null : null;
}
