import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { api } from "../../../api/client";
import { usesTools } from "../../../api/cli";
import type { AgentFields, WorkflowAgent } from "../../../api/agentWorkflows";

/** Whether an agent of a workflow has the browser of its computer (ADR-075). Off
 * at first, also after the switch of the computer is on: a workflow can start alone. */
export function BrowserSetting({ agent, computer, working, onUpdate }: { agent: WorkflowAgent; computer: string | null; working: boolean; onUpdate: (changes: Partial<AgentFields>) => Promise<boolean> }) {
  const [saving, setSaving] = useState(false);
  const settings = agent.settings.agent;
  const id = settings.node_id;
  const offer = useQuery({ queryKey: ["agent", "workspaces", id], queryFn: () => api.agentNodeWorkspaces(id!), enabled: !!id && usesTools(agent), retry: false });
  if (!usesTools(agent)) return null;
  const on = settings.browser === true;
  const here = offer.data?.browser;
  const change = async (browser: boolean) => {
    setSaving(true);
    await onUpdate({ settings: { ...agent.settings, agent: { ...settings, browser } } });
    setSaving(false);
  };
  return (
    <section className="stack-8">
      <h3>Browser</h3>
      <label className="row small"><input type="checkbox" checked={on} disabled={working || saving} onChange={(e) => void change(e.target.checked)} />Let it use a browser</label>
      {on && offer.isSuccess && !here?.available && <p className="small error-text">{here?.reason ?? `The agent on ${computer ?? "this computer"} is too old for a browser. Update Lycosa there.`}</p>}
      <p className="small muted">{settings.mode === "plan"
        ? "In the mode Plan it only opens and reads the websites on the list of its computer."
        : "It opens the websites on the list of its computer without a question. Every other website, every click, every text and every download asks you, also when a schedule or a webhook starts the workflow: the agent then waits for your answer."}</p>
    </section>
  );
}
