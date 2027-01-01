import type { WorkflowAgent } from "../../../api/agentWorkflows";
import { sessionIsRunning } from "../../../api/cli";
import { Icon } from "../../../components/icons";
import { ColorPicker } from "./color";

/** What can be done with one card. `at`: on the board's own frame. */
export function CardMenu({ agent, at, running, onOpen, onSettings, onRun, onAdd, onColor, onDelete }: {
  agent: WorkflowAgent; at: { left: number; top: number }; /** The whole workflow runs. */ running: boolean;
  onOpen: () => void; onSettings: () => void; onRun: () => void; onAdd: () => void; onColor: (color: string | null) => void; onDelete: () => void;
}) {
  return <div className="menu wf-card-menu" role="menu" aria-label={`Actions for ${agent.name}`} data-over data-card-menu style={at}>
    <button role="menuitem" onClick={onOpen}><Icon name={agent.block ? "settings" : "chat"} size={16} />{agent.block ? "Open" : "Open chat"}</button>
    <button role="menuitem" disabled={running} onClick={onRun}><Icon name="play" size={16} />Run from here</button>
    <button role="menuitem" onClick={onAdd}><Icon name="add" size={16} />{agent.block ? "Add the next card" : "Add sub-agent"}</button>
    {!agent.block && <button role="menuitem" onClick={onSettings}><Icon name="settings" size={16} />Settings</button>}
    <hr />
    <ColorPicker value={agent.color} onChange={onColor} />
    <hr />
    <button role="menuitem" className="error-text" disabled={sessionIsRunning(agent)} onClick={onDelete}><Icon name="delete" size={16} />{agent.block ? "Delete card" : "Delete agent"}</button>
  </div>;
}
