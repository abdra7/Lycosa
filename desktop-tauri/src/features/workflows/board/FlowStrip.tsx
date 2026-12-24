import { agentState, type AgentRun, type WorkflowAgent } from "../../../api/agentWorkflows";
import { colorStyle } from "./color";
import { flowLayout, sideOf, sideways } from "./layout";

/** The whole workflow from left to right: who gives an answer to whom. */
export function FlowStrip({ agents, run, selected, onSelect }: { agents: WorkflowAgent[]; run: AgentRun | null; selected: string | null; onSelect: (id: string) => void }) {
  const { boxes, w, h } = flowLayout(agents);
  return (
    <div className="wf-flow">
      <div style={{ width: w, height: h }}>
        <svg width={w} height={h} aria-hidden="true">
          {agents.flatMap((a) => a.depends_on.map((d) => {
            const [from, to] = [boxes.get(d), boxes.get(a.id)];
            const step = run?.steps[d];
            const passed = step?.status === "succeeded" && (!step.took || step.took === sideOf(agents.find((x) => x.id === d), a));
            return from && to ? <path key={`${d}>${a.id}`} className={`wf-line ${passed ? "" : "waiting"}`} style={colorStyle(a.color)} d={sideways(from, to)} /> : null;
          }))}
        </svg>
        {agents.map((a) => {
          const box = boxes.get(a.id)!;
          const state = agentState(a, run);
          return <button key={a.id} type="button" className={`wf-pill is-${state.key} ${selected === a.id ? "selected" : ""}`} style={{ ...colorStyle(a.color), left: box.x, top: box.y, width: box.w, height: box.h }} title={`${a.name}: ${state.label}`} aria-label={`${a.name}: ${state.label}`} onClick={() => onSelect(a.id)}><i aria-hidden="true" /><span className="ellipsis">{a.name}</span></button>;
        })}
      </div>
    </div>
  );
}
