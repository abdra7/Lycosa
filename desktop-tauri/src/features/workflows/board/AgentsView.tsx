import { useState } from "react";

import { agentState, modelLabel, type AgentRun, type AgentState, type WorkflowAgent } from "../../../api/agentWorkflows";
import { Icon } from "../../../components/icons";
import { PageHeader } from "../../../components/page";
import { Button } from "../../../components/ui";
import { AGENT_MODES } from "../../tasks/AgentTimeline";
import { agentIcon, StateChip } from "./AgentCard";
import { colorStyle } from "./color";

const FILTERS: { value: string; label: string; fits: (key: AgentState["key"]) => boolean }[] = [
  { value: "all", label: "All", fits: () => true },
  { value: "running", label: "Running", fits: (key) => key === "running" || key === "retry" },
  { value: "approval", label: "Needs you", fits: (key) => key === "approval" },
  { value: "failed", label: "Failed", fits: (key) => key === "failed" },
  { value: "idle", label: "Idle", fits: (key) => !["running", "retry", "approval", "failed"].includes(key) },
];

/** Every agent of the open workflow as a card: its job, model and state (mockup 03). */
export function AgentsView({ name, agents, run, selected, onSelect, onNew }: { name: string; agents: WorkflowAgent[]; run: AgentRun | null; selected: string | null; onSelect: (id: string) => void; onNew: () => void }) {
  const [filter, setFilter] = useState("all");
  const fits = FILTERS.find((f) => f.value === filter)!.fits;
  const shown = agents.map((agent) => ({ agent, state: agentState(agent, run) })).filter((a) => fits(a.state.key));
  return <div className="wf-agents"><div className="page-middle wide">
    <PageHeader title="Agents" about={`Every agent of ${name}: its job, model, mode and state in one place.`}><Button variant="outlined" icon="add" onClick={onNew}>New agent</Button></PageHeader>
    <div className="tabs" role="group" aria-label="Show">{FILTERS.map((f) => <button key={f.value} type="button" aria-pressed={filter === f.value} onClick={() => setFilter(f.value)}>{f.label}</button>)}</div>
    <div className="wf-agent-grid">
      {shown.map(({ agent, state }) => <button key={agent.id} type="button" className="wf-agent-card" aria-pressed={selected === agent.id} style={colorStyle(agent.color)} onClick={() => onSelect(agent.id)}>
        <span className="wf-avatar big"><Icon name={agentIcon(agent)} size={22} /></span>
        <strong className="own-direction">{agent.name}</strong>
        <span className="wf-agent-job own-direction">{agent.purpose ?? "No job yet"}</span>
        <span className="wf-agent-chips"><span className="wf-chip">{modelLabel(agent.settings)}</span><span className="wf-chip">{AGENT_MODES.find((m) => m.value === agent.settings.agent.mode)?.label ?? "Chat"}</span>{agent.settings.knowledge_collection && <span className="wf-chip">{agent.settings.knowledge_collection}</span>}<StateChip state={state} /></span>
      </button>)}
      {filter === "all" && <button type="button" className="wf-agent-card new" onClick={onNew}><Icon name="add" size={22} />New agent</button>}
      {!shown.length && filter !== "all" && <p className="muted" role="status">No agent is in this state now.</p>}
    </div>
  </div></div>;
}
