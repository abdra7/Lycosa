import { useState } from "react";

import type { WorkflowAgent } from "../../../api/agentWorkflows";
import type { CliWorkspace } from "../../../api/cli";
import { PanelGroup, PanelHead, PanelRow, PanelSearch } from "../../../components/panel";
import { Button } from "../../../components/ui";
import { fitsWords } from "../../settings/pages";
import { SecondPanel, useChosen } from "../../shell/slots";
import type { WorkflowView } from "../opened";

export const VIEWS: { value: WorkflowView; label: string; icon: string }[] = [
  { value: "canvas", label: "Canvas", icon: "workflows" },
  { value: "agents", label: "Agents", icon: "agents" },
  { value: "steps", label: "Steps", icon: "list" },
];

/** The workflows, and the three ways to look at the page. */
export function FlowsPanel({ flows, open, dot, agents, view, onOpen, onView, onNew }: {
  flows: readonly CliWorkspace[]; open: string | undefined; /** The state of the open one, as a color. */ dot: string; agents: readonly WorkflowAgent[]; view: WorkflowView;
  onOpen: (id: string) => void; onView: (view: WorkflowView) => void; onNew: () => void;
}) {
  const [words, setWords] = useState("");
  const chosen = useChosen();
  const all = flows.filter((f) => fitsWords(words, f.name));
  const show = (id: string) => { onOpen(id); if (view === "steps") onView("canvas"); chosen(); };
  return <SecondPanel label="Workflows">
    <PanelHead title="Workflows" about="Agents that work together" />
    <PanelSearch label="Search workflows" value={words} onChange={setWords} onEnter={() => { if (all[0]) { show(all[0].id); setWords(""); } }} />
    <Button icon="add" className="panel-new" onClick={() => { onNew(); chosen(); }}>New workflow</Button>
    <nav className="panel-list" aria-label="Workflows">
      {all.length > 0 && <PanelGroup title="Boards">{all.map((f) => <PanelRow key={f.id} label={f.name} dot={f.id === open ? dot : "var(--text-2)"} current={f.id === open && view !== "steps"} onClick={() => show(f.id)} />)}</PanelGroup>}
      {flows.length > 0 && !all.length && <p className="small muted panel-none" role="status">No workflow has this name.</p>}
      <PanelGroup title="Views">{VIEWS.map((v) => <PanelRow key={v.value} label={v.label} icon={v.icon} current={view === v.value} end={v.value === "agents" && agents.length ? agents.length : undefined} onClick={() => { onView(v.value); chosen(); }} />)}</PanelGroup>
    </nav>
  </SecondPanel>;
}
