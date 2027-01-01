import { useState } from "react";

import { agentState, modelLabel, type AgentRun, type AgentState, type WorkflowAgent } from "../../../api/agentWorkflows";
import { CardGrid, Chip, NewCard, PickCard } from "../../../components/cards";
import { PageHeader, Tabs } from "../../../components/page";
import { Button } from "../../../components/ui";
import { AGENT_MODES } from "../../tasks/AgentTimeline";
import { agentIcon, StateChip } from "./AgentCard";
import { colorStyle } from "./color";

const AT_WORK: AgentState["key"][] = ["running", "retry"];
const FILTERS = [{ value: "all", label: "All" }, { value: "running", label: "Running" }, { value: "approval", label: "Needs you" }, { value: "failed", label: "Failed" }, { value: "idle", label: "Idle" }] as const;
type Filter = (typeof FILTERS)[number]["value"];
const fits = (filter: Filter, key: AgentState["key"]) =>
  filter === "all" || (filter === "running" ? AT_WORK.includes(key) : filter === "idle" ? ![...AT_WORK, "approval", "failed"].includes(key) : key === filter);

/** Every agent of the open workflow as a card: its job, model and state (mockup 03). */
export function AgentsView({ name, agents, run, selected, onSelect, onNew }: { name: string; agents: WorkflowAgent[]; run: AgentRun | null; selected: string | null; onSelect: (id: string) => void; onNew: () => void }) {
  const [filter, setFilter] = useState<Filter>("all");
  const shown = agents.map((agent) => ({ agent, state: agentState(agent, run) })).filter((a) => fits(filter, a.state.key));
  return <div className="wf-agents"><div className="page-middle wide">
    <PageHeader title="Agents" about={`Every agent of ${name}: its job, model, mode and state in one place.`}><Button variant="outlined" icon="add" onClick={onNew}>New agent</Button></PageHeader>
    <Tabs label="Show" tabs={[...FILTERS]} value={filter} onChange={setFilter}>
      <CardGrid>
        {shown.map(({ agent, state }) => <PickCard key={agent.id} name={agent.name} icon={agentIcon(agent)} about={agent.purpose ?? "No job yet"} style={colorStyle(agent.color)} chosen={selected === agent.id} onOpen={() => onSelect(agent.id)}
          chips={<><Chip>{modelLabel(agent.settings)}</Chip><Chip>{AGENT_MODES.find((m) => m.value === agent.settings.agent.mode)?.label ?? "Chat"}</Chip>{agent.settings.knowledge_collection && <Chip title="Knowledge">{agent.settings.knowledge_collection}</Chip>}<StateChip state={state} /></>} />)}
        {filter === "all" && <NewCard label="Add an agent" onClick={onNew} />}
      </CardGrid>
      {!shown.length && filter !== "all" && <p className="muted" role="status">No agent is in this state now.</p>}
    </Tabs>
  </div></div>;
}
