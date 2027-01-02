import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { useNodes } from "../../api/queries";
import { SettingsChoice, SettingsGroup, SettingsRow, SettingsSwitch } from "../../components/settings";
import { Banner, Button, TextField } from "../../components/ui";
import type { StandaloneStatus } from "../../state/standalone";
import { useRun } from "./useRun";

type Wanted = { sites: string; visible: boolean; app: string } | null;
const NAMES: Record<string, string> = { edge: "Microsoft Edge", chrome: "Google Chrome", brave: "Brave" };

/** A browser for bots and agents on this computer (ADR-075). Off by default. */
export function BrowserSwitch({ status }: { status: StandaloneStatus }) {
  const { busy, run } = useRun();
  const saved = status.browser ?? null;
  const [typed, setTyped] = useState<string | null>(null);
  const sites = typed ?? saved?.sites ?? "";
  const app = saved?.app ?? "";
  const queries = useQueryClient();
  const offer = useOffer(!!saved && !busy, status.localNodeName ?? null);
  const missing = offer && !offer.available ? offer.reason ?? "The browser can't start on this computer." : null;
  const here = offer?.browsers ?? [];
  const set = async (browser: Wanted) => {
    if (!(await run("standalone_set_browser", { browser }))) return;
    setTyped(null);
    void queries.invalidateQueries({ queryKey: ["agent", "workspaces"] });
  };
  return <SettingsGroup title="Browser">
    <SettingsSwitch title="Let bots and agents use a browser on this computer" on={!!saved} disabled={busy} onChange={(on) => void set(on ? { sites: "", visible: true, app: "" } : null)}
      help="A new window of your Edge, Chrome or Brave, without your sign-ins. Every click, every text and every download asks you first and names the website and the button. It never types a password, and a website never reaches the devices of your home or Lycosa. It works in the modes Agent and Autonomous, with a folder allowed above; Plan only reads the websites on your list. An agent of a workflow has it only when its settings say so." />
    {missing && <div className="set-row wide"><Banner kind="warning">{missing}</Banner></div>}
    {saved && <>
      <SettingsRow title="Which browser" help="Only the ones that are installed here. Your own windows, sign-ins and history stay out of it.">
        <SettingsChoice label="Browser that agents use" value={app || "auto"} disabled={busy} onChange={(value) => void set({ sites: saved.sites, visible: saved.visible, app: value === "auto" ? "" : value })}
          options={[
            { value: "auto", label: here[0] ? `Automatic (${here[0].name})` : "Automatic" },
            ...here.map((b) => ({ value: b.id, label: b.name })),
            ...(app && !here.some((b) => b.id === app) ? [{ value: app, label: NAMES[app] ?? app }] : []),
          ]} />
      </SettingsRow>
      <SettingsSwitch title="Show its window" on={saved.visible} disabled={busy} onChange={(visible) => void set({ sites: saved.sites, visible, app })} help="With the agent's mouse and name, so that you can see what it does. In a talk with Prince its window always shows." />
      <div className="set-row wide"><div className="stack-8">
        <TextField label="Websites to open and read without a question" value={sites} onChange={setTyped} multiline rows={4} maxLength={10_000} placeholder={"github.com\n*.example.com"} help="One per line. *.example.com means every website that ends in .example.com. Every other website asks you first." />
        <div><Button variant="outlined" busy={busy} disabled={typed === null || typed.trim() === saved.sites} onClick={() => void set({ sites, visible: saved.visible, app })}>Save websites</Button></div>
      </div></div>
    </>}
  </SettingsGroup>;
}

/** What this computer says about its browsers. */
function useOffer(on: boolean, name: string | null) {
  const nodes = useNodes();
  const id = nodes.data?.find((n) => n.name === name && n.status === "online")?.id ?? null;
  const offer = useQuery({ queryKey: ["agent", "workspaces", id], queryFn: () => api.agentNodeWorkspaces(id!), enabled: on && !!id, retry: false });
  return on ? offer.data?.browser ?? null : null;
}
