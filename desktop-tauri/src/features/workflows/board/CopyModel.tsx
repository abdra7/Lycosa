import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { agentWorkflowApi, modelLabel, type ModelForAll, type WorkflowAgent } from "../../../api/agentWorkflows";
import { pictureReaders } from "../../../api/attachments";
import { usesTools } from "../../../api/cli";
import { friendly } from "../../../api/errors";
import { displayPath } from "../../../api/format";
import { Icon } from "../../../components/icons";
import { Button, Dialog, Spinner } from "../../../components/ui";
import { inWords } from "../../commands/Memory";
import { AGENT_MODES } from "../../tasks/AgentTimeline";

/** One question for all: this model and mode for every agent, and where what they read goes
 * (ADR-092). Then what became of each. */
export function CopyModelDialog({ flow, source, agents, onDone, onSetUp, onClose }: {
  flow: string; source: WorkflowAgent; agents: WorkflowAgent[];
  onDone: () => unknown; onSetUp: (id: string) => void; onClose: () => void;
}) {
  const others = agents.filter((a) => a.id !== source.id && !a.block);
  const mode = AGENT_MODES.find((m) => m.value === source.settings.agent.mode)!;
  const tools = usesTools(source);
  const reader = useQuery({ queryKey: ["picture-readers", source.id], queryFn: () => pictureReaders(source.id), enabled: tools });
  const to = reader.data?.[0]?.goes_to ?? null;
  const [agreed, setAgreed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<ModelForAll | null>(null);
  const copy = async () => {
    setBusy(true); setError(null);
    try { setDone(await agentWorkflowApi.useModelForAll(flow, source.id, !!to && agreed)); } catch (e) { setError(friendly(e)); } finally { setBusy(false); void onDone(); }
  };
  const nameOf = (id: string) => agents.find((a) => a.id === id)?.name ?? "An agent";

  if (done) return <Dialog title="Model and mode copied" width={520} onClose={onClose} actions={<Button onClick={onClose} autoFocus>Close</Button>}>
    <div className="stack-8 copied">
      {done.changed.length > 0 && <p className="row"><span className="success-text"><Icon name="check" size={17} /></span><b>{inWords(done.changed.map(nameOf))}</b><span className="muted">changed</span></p>}
      {done.queued.map((id) => <p key={id} className="row"><span className="link-text"><Icon name="clock" size={17} /></span><b>{nameOf(id)}</b><span className="muted">works now, and changes with its next turn</span></p>)}
      {done.needs_setup.map(({ id, why }) => <p key={id} className="row"><span className="warning-text"><Icon name="warning" size={17} /></span><b>{nameOf(id)}</b><span className="muted grow">{why}</span><Button variant="outlined" onClick={() => onSetUp(id)}>Set up</Button></p>)}
    </div>
  </Dialog>;
  return <Dialog title={`Give all agents the model and mode of ${source.name}?`} width={520} onClose={onClose} dismissable={!busy} actions={<>
    <Button variant="text" disabled={busy} onClick={onClose}>Cancel</Button>
    <Button busy={busy} disabled={(tools && reader.isPending) || (!!to && !agreed)} onClick={() => void copy()}>Copy to {others.length} agent{others.length === 1 ? "" : "s"}</Button>
  </>}>
    <div className="stack-12">
      <p className="row wrap"><Icon name="memory" size={17} /><b>{modelLabel(source.settings)}</b> · Mode <b>{mode.label}</b></p>
      <p className="small muted">{mode.help}</p>
      <p className="muted">Each agent keeps its own computer, folder and copy of the project.</p>
      {tools && reader.isPending && <Spinner small />}
      {to && <label className="row top" data-asks><input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} /><span>What these agents read, and pictures of web pages they open, may go to <b>{to}</b>:
        {others.map((a) => <span key={a.id} className="small muted block">{a.name}: {a.settings.agent.workspace ? displayPath(a.settings.agent.workspace) : "no folder yet"}</span>)}</span></label>}
      {error && <p className="error-text" role="alert">{error}</p>}
    </div>
  </Dialog>;
}
