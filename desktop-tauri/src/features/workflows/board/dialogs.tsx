import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";

import { agentWorkflowApi, type AgentRun, type StepStatus, type WorkflowAgent } from "../../../api/agentWorkflows";
import { friendly } from "../../../api/errors";
import { heartbeatAge, localTime } from "../../../api/format";
import { Button, Dialog, SelectField, Spinner, TextField } from "../../../components/ui";
import { ColorPicker } from "./color";

function FormDialog({ title, action, ready, onClose, onSubmit, children, width = 480 }: { title: string; action: string; ready: boolean; onClose: () => void; onSubmit: () => Promise<unknown>; children: React.ReactNode; width?: number }) {
  const save = useMutation({ mutationFn: onSubmit });
  const go = () => { if (ready && !save.isPending) save.mutate(); };
  return (
    <Dialog title={title} width={width} onClose={onClose} dismissable={!save.isPending} actions={<><Button variant="text" disabled={save.isPending} onClick={onClose}>Cancel</Button><Button busy={save.isPending} disabled={!ready} onClick={go}>{action}</Button></>}>
      <form className="stack-12" onSubmit={(e) => { e.preventDefault(); go(); }}>
        {children}
        {save.isError && <p className="error-text" role="alert">{friendly(save.error)}</p>}
        <button type="submit" hidden aria-hidden="true" tabIndex={-1} />{/* Enter saves, with more than one field too */}
      </form>
    </Dialog>
  );
}

export function WorkflowNameDialog({ name: old = "", onClose, onSave }: { name?: string; onClose: () => void; onSave: (name: string) => Promise<void> }) {
  const [name, setName] = useState(old);
  return (
    <FormDialog title={old ? "Rename workflow" : "New workflow"} action={old ? "Rename" : "Create"} ready={!!name.trim() && name.trim() !== old} width={430} onClose={onClose} onSubmit={() => onSave(name.trim())}>
      <TextField label="Workflow name" value={name} onChange={setName} maxLength={60} autoFocus placeholder="e.g. Online shop" />
    </FormDialog>
  );
}

export interface NewAgent { name: string; purpose: string | null; color: string | null; after: string | null }

export function AgentDialog({ agents, after: first, onClose, onSave }: { agents: WorkflowAgent[]; after: string | null; onClose: () => void; onSave: (agent: NewAgent) => Promise<void> }) {
  const [name, setName] = useState("");
  const [purpose, setPurpose] = useState("");
  const [after, setAfter] = useState(first ?? "");
  const [color, setColor] = useState<string | null>(null);
  return (
    <FormDialog title={first ? "New sub-agent" : "New agent"} action="Create agent" ready={!!name.trim()} onClose={onClose} onSubmit={() => onSave({ name: name.trim(), purpose: purpose.trim() || null, color, after: after || null })}>
      <TextField label="Name" value={name} onChange={setName} maxLength={60} autoFocus placeholder="e.g. Backend Agent" />
      <TextField label="Job" value={purpose} onChange={setPurpose} multiline rows={3} maxLength={500} placeholder="e.g. Implement backend services and APIs." />
      {agents.length > 0 && <SelectField label="Works after" value={after} onChange={setAfter} options={[{ value: "", label: "Nobody: it starts right away" }, ...agents.map((a) => ({ value: a.id, label: a.name }))]} />}
      <div className="field"><label>Card color</label><ColorPicker value={color} onChange={setColor} /></div>
    </FormDialog>
  );
}

export function RunDialog({ count, from, onClose, onRun }: { count: number; from: string | null; onClose: () => void; onRun: (input: string) => Promise<void> }) {
  const [input, setInput] = useState("");
  return (
    <FormDialog title={from ? `Run from ${from}` : "Run workflow"} action="Run" ready={!!input.trim()} onClose={onClose} onSubmit={() => onRun(input.trim())}>
      <TextField label="What should they do?" value={input} onChange={setInput} multiline rows={4} maxLength={10000} autoFocus placeholder="e.g. Plan a small online shop for handmade bags." />
      <p className="small muted">{count === 1 ? "One agent gets" : `${count} agents get`} this text, their own job, and the answers of the agents before them.</p>
    </FormDialog>
  );
}

const RUN_LABEL: Record<AgentRun["status"], string> = { running: "Running", succeeded: "Finished", failed: "Failed", stopped: "Stopped" };
export const runLabel = (run: AgentRun) => RUN_LABEL[run.status];
const STEP_LABEL: Record<StepStatus, string> = { waiting: "Waiting", running: "Running", succeeded: "Done", failed: "Failed", skipped: "Skipped", stopped: "Stopped" };
/** In the order they worked; the ones that never started come last. */
const inOrder = (run: AgentRun) => Object.entries(run.steps).sort(([, a], [, b]) => (a.started_at ?? "~").localeCompare(b.started_at ?? "~"));

export function RunsDialog({ queryKey, workflowId, onClose, onOpen }: { queryKey: unknown[]; workflowId: string; onClose: () => void; onOpen: (agentId: string) => void }) {
  const found = useQuery({ queryKey, queryFn: () => agentWorkflowApi.runs(workflowId) });
  const runs = found.data ?? [];
  return (
    <Dialog title="Runs" width={620} onClose={onClose} actions={<Button variant="text" onClick={onClose}>Close</Button>}>
      {found.isPending ? <Spinner /> : found.isError ? <p className="error-text">{friendly(found.error)}</p> : !runs.length && <p className="muted">This workflow has not run yet.</p>}
      <div className="stack-8">
        {runs.map((r) => {
          const steps = inOrder(r);
          return (
            <details key={r.id} className="expander">
              <summary><span className={`wf-state ${r.status === "succeeded" ? "done" : r.status}`}><i aria-hidden="true" />{runLabel(r)}</span><span className="grow ellipsis">{r.input}</span><span className="small muted" title={localTime(r.started_at)}>{steps.filter(([, s]) => s.status === "succeeded").length}/{steps.length} · {heartbeatAge(r.started_at)}</span></summary>
              <div className="expander-body">
                {r.error && <p className="error-text small">{r.error}</p>}
                {steps.map(([id, s]) => <p key={id} className="wf-step"><span className={`wf-state ${s.status === "succeeded" ? "done" : s.status}`}><i aria-hidden="true" />{STEP_LABEL[s.status]}</span><button type="button" className="link-button" onClick={() => onOpen(id)}>{s.name}</button>{s.error && <span className="small muted">{s.error}</span>}</p>)}
              </div>
            </details>
          );
        })}
      </div>
    </Dialog>
  );
}
