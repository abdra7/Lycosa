import type { ReactNode } from "react";

import { agentState, type AgentRun, type Side, type WorkflowAgent } from "../../../api/agentWorkflows";
import { Icon } from "../../../components/icons";
import { Button, IconButton } from "../../../components/ui";
import { agentIcon, StateChip } from "./AgentCard";
import { colorStyle } from "./color";
import { following, sideOf } from "./layout";

interface Props {
  agent: WorkflowAgent;
  agents: WorkflowAgent[];
  run: AgentRun | null;
  onSelect: (id: string) => void;
  onConnect: (from: string, to: string, side?: Side) => void;
  onDisconnect: (from: string, to: string) => void;
}
const SIDES: { value: Side; label: string }[] = [{ value: "yes", label: "Yes" }, { value: "no", label: "No" }];

function Relations({ title, note, empty, cards, run, onSelect, remove, side, children }: { title: string; note: string; empty: string; cards: WorkflowAgent[]; run: AgentRun | null; onSelect: (id: string) => void; remove: (id: string) => void; side: (card: WorkflowAgent) => ReactNode; children?: ReactNode }) {
  return (
    <section>
      <h3 title={note}>{title}</h3>
      {cards.length ? <ul className="wf-list">
        {cards.map((a) => (
          <li key={a.id} style={colorStyle(a.color)}>
            <button type="button" className="wf-row" onClick={() => onSelect(a.id)}><span className="wf-avatar small"><Icon name={agentIcon(a)} size={14} /></span><span className="grow ellipsis">{a.name}</span><StateChip state={agentState(a, run)} /></button>
            {side(a)}
            <IconButton icon="close" label={`Disconnect ${a.name}`} onClick={() => remove(a.id)} />
          </li>
        ))}
      </ul> : <p className="small muted">{empty}</p>}
      {children}
    </section>
  );
}

/** Which way out of an If block leads to a card. */
const SideOf = ({ from, to, onConnect }: { from: WorkflowAgent; to: WorkflowAgent; onConnect: Props["onConnect"] }) =>
  <select className="select wf-side" aria-label={`From ${from.name} to ${to.name}, when`} value={sideOf(from, to)} onChange={(e) => onConnect(from.id, to.id, e.target.value as Side)}>{SIDES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}</select>;

/** The cards after this one. */
export function After({ agent, agents, run, onSelect, onConnect, onDisconnect, onAddNext }: Props & { onAddNext: () => void }) {
  const isIf = agent.block?.type === "if";
  return (
    <Relations title={agent.block ? "Next cards" : "Sub-agents"} note="They work after this card and get its answer." empty={agent.block ? "Nothing comes after it yet." : "No sub-agents yet."} cards={agents.filter((a) => a.depends_on.includes(agent.id))} run={run} onSelect={onSelect} remove={(id) => onDisconnect(agent.id, id)} side={(to) => isIf && <SideOf from={agent} to={to} onConnect={onConnect} />}>
      <Button variant="outlined" icon="add" className="wf-wide" onClick={onAddNext}>{agent.block ? "Add the next card" : "Create sub-agent"}</Button>
    </Relations>
  );
}

/** The cards before this one, and the way to connect without drawing a line. */
export function Before({ agent, agents, run, onSelect, onConnect, onDisconnect }: Props) {
  const before = agent.depends_on.map((id) => agents.find((a) => a.id === id)).filter((a): a is WorkflowAgent => !!a);
  const after = following(agents, agent.id); // these would make a circle
  const possible = agents.filter((a) => !after.has(a.id) && !agent.depends_on.includes(a.id));
  const connect = (value: string) => { const [id, side] = value.split(" "); onConnect(id!, agent.id, side as Side | undefined); };
  return (
    <Relations title="Dependencies" note="They work before this card. It gets their answers." empty={agent.block ? "None. It starts right away." : "None. This agent starts right away."} cards={before} run={run} onSelect={onSelect} remove={(id) => onDisconnect(id, agent.id)} side={(from) => from.block?.type === "if" && <SideOf from={from} to={agent} onConnect={onConnect} />}>
      {possible.length > 0 && <select className="select" aria-label="Add a dependency" value="" onChange={(e) => connect(e.target.value)}><option value="" disabled>Add a dependency…</option>{possible.flatMap((a) => a.block?.type === "if" ? SIDES.map((s) => <option key={`${a.id} ${s.value}`} value={`${a.id} ${s.value}`}>{a.name}: {s.label}</option>) : [<option key={a.id} value={a.id}>{a.name}</option>])}</select>}
    </Relations>
  );
}
