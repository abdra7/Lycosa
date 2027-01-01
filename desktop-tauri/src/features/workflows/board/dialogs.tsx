import { useId, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";

import { agentWorkflowApi, type AgentRun, type BlockConfig, type BlockType, type Side, type StepStatus, type WorkflowAgent } from "../../../api/agentWorkflows";
import type { Message } from "../../../api/attachments";
import { DEFAULT_CLI_SETTINGS, type CliAgentSettings, type CliWorkspace } from "../../../api/cli";
import { friendly } from "../../../api/errors";
import { heartbeatAge, localTime } from "../../../api/format";
import { useLlmAccounts } from "../../../api/queries";
import { Icon } from "../../../components/icons";
import { MessageBox } from "../../../components/message/MessageBox";
import { AttachButton, useReady } from "../../../components/message/Pictures";
import { Button, Dialog, Segmented, SelectField, Spinner, TextField } from "../../../components/ui";
import { LimitChoice } from "../../commands/Memory";
import { AGENT_MODES } from "../../tasks/AgentTimeline";
import { LOCAL_ROUTES } from "../../tasks/SessionSettings";
import { ToolPlaceFields, useToolPlace } from "../../tasks/ToolPlace";
import { BlockForm } from "./BlockForm";
import { BLOCK_TYPES, blockProblem, BLOCKS, newBlock } from "./blocks";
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

/** `side`: of the If block it works after. */
export interface NewAgent { name: string; purpose: string | null; color: string | null; after: string | null; side: Side | null; block: BlockConfig | null; agent: CliAgentSettings }

/** A new agent, or a block of one of the kinds. */
export function AgentDialog({ agents, before, routed, after: first, side: firstSide, onClose, onSave }: {
  agents: WorkflowAgent[];
  /** The agent whose model this one gets, when it works after this card. */
  before: (id: string | null) => WorkflowAgent | null;
  /** An agent without one before it has a route to think with. */
  routed: boolean;
  after: string | null; side: Side | null; onClose: () => void; onSave: (agent: NewAgent) => Promise<void> }) {
  const [type, setType] = useState<BlockType | null>(null);
  const [block, setBlock] = useState<BlockConfig | null>(null);
  const [name, setName] = useState("");
  const [purpose, setPurpose] = useState("");
  const [after, setAfter] = useState(first ? place(agents, first, firstSide) : "");
  const [color, setColor] = useState<string | null>(null);
  const choose = (next: BlockType | null) => { setType(next); setBlock(next && newBlock(next)); };
  const starts = type === "schedule" || type === "webhook";
  const [afterId, side] = after.split(" ");
  // it begins with the mode and the folder of the agent before it; the consent is asked
  const source = before((!starts && afterId) || null);
  const own = source?.settings ?? { ...DEFAULT_CLI_SETTINGS, route: routed ? "default" : null };
  const able = !!own.llm_account_id || !!own.route || (own.provider === "ollama" && !!source?.node_id);
  const offered: CliAgentSettings = { ...DEFAULT_CLI_SETTINGS.agent, mode: !able ? "chat" : source ? source.settings.agent.mode : "agent", node_id: source?.settings.agent.node_id ?? null, workspace: source?.settings.agent.workspace ?? null };
  const [edited, setEdited] = useState<CliAgentSettings | null>(null);
  const agent = edited ?? offered;
  const edit = (change: (previous: CliAgentSettings) => CliAgentSettings) => setEdited(change(agent));
  const tools = !type && agent.mode !== "chat";
  const where = useToolPlace(agent, tools);
  const accounts = useLlmAccounts();
  const account = accounts.data?.find((a) => a.id === own.llm_account_id);
  const to = account ? (account.is_local ? null : account.provider_name) : own.route && !LOCAL_ROUTES.includes(own.route) ? "the provider of its model" : null;
  const placed = !tools || (able && !!where.node && !!where.folder && (!to || agent.cloud_consent));
  const called = name.trim() || (type ? BLOCKS[type].label : "");
  const kinds = [{ type: null, label: "Agent", icon: "chat" }, ...BLOCK_TYPES.filter((t) => !first || (t !== "schedule" && t !== "webhook")).map((t) => ({ type: t, ...BLOCKS[t] }))];
  return (
    <FormDialog title={type ? "New block" : first ? "New sub-agent" : "New agent"} action={type ? "Add block" : "Create agent"} ready={!!called && placed && !(block && blockProblem(block))} onClose={onClose} onSubmit={() => onSave({ name: called, purpose: type ? null : purpose.trim() || null, color, after: (!starts && afterId) || null, side: (side as Side | undefined) ?? null, block, agent: tools ? { ...agent, node_id: where.node, workspace: where.folder } : DEFAULT_CLI_SETTINGS.agent })}>
      <div className="wf-kinds" role="group" aria-label="What to add">
        {kinds.map((k) => <button key={k.label} type="button" aria-pressed={type === k.type} onClick={() => choose(k.type)}><Icon name={k.icon} size={20} />{k.label}</button>)}
      </div>
      {type && <p className="small muted">{BLOCKS[type].help}</p>}
      <TextField label="Name" value={name} onChange={setName} maxLength={60} autoFocus={!type} placeholder={type ? BLOCKS[type].label : "e.g. Backend Agent"} />
      {block ? <BlockForm key={type} value={block} onChange={setBlock} /> : <TextField label="Job" value={purpose} onChange={setPurpose} multiline rows={3} maxLength={500} placeholder="e.g. Implement backend services and APIs." />}
      {!type && <div className="field"><label>What it may do</label>
        <Segmented label="What it may do" value={agent.mode} onChange={(mode) => edit((previous) => ({ ...previous, mode }))} options={AGENT_MODES.map(({ value, label }) => ({ value, label }))} />
        <span className="help">{AGENT_MODES.find((m) => m.value === agent.mode)!.help}</span>
        {!able && tools && <span className="help error-text">Its model can't use tools yet: create it with Chat, and choose a model in its settings.</span>}
      </div>}
      {tools && able && <ToolPlaceFields place={where} agent={agent} onChange={edit} consent={to && `What it reads in this folder, and pictures of web pages it opens, may go to ${to}. Asked for each agent.`} />}
      {agents.length > 0 && !starts && <SelectField label="Works after" value={after} onChange={(next) => { setAfter(next); setEdited((e) => e && { ...e, cloud_consent: false }); }} options={[{ value: "", label: "Nobody: it starts right away" }, ...agents.flatMap((a) => places(a))]} />}
      <div className="field"><label>Card color</label><ColorPicker value={color} onChange={setColor} /></div>
    </FormDialog>
  );
}

/** Where a card can come: after another one, or on one side of an If block. */
const places = (a: WorkflowAgent) => a.block?.type === "if" ? [{ value: `${a.id} yes`, label: `${a.name}: Yes` }, { value: `${a.id} no`, label: `${a.name}: No` }] : [{ value: a.id, label: a.name }];
const place = (agents: WorkflowAgent[], id: string, side: Side | null) => (agents.find((a) => a.id === id)?.block?.type === "if" ? `${id} ${side ?? "yes"}` : id);

/** `text`: what a schedule or webhook would ask for. */
export function RunDialog({ flow, count, from, text, title, onClose, onRun }: { flow: string; count: number; from: string | null; text: string; title?: string; onClose: () => void; onRun: (input: Message) => Promise<void> }) {
  const [input, setInput] = useState<Message>({ text, pasted: [] });
  const message = useReady(flow, input, false);
  const id = useId();
  return (
    <FormDialog title={title ?? (from ? `Run from ${from}` : "Run workflow")} action="Run" ready={!!message} onClose={onClose} onSubmit={() => onRun(message!)}>
      <div className="field"><label htmlFor={id}>What should they do?</label><MessageBox place={flow} id={id} rows={4} value={input} onChange={setInput} autoFocus /><AttachButton value={input} onChange={setInput} /></div>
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
                {r.started_by && <p className="small muted">Started by {r.started_by}</p>}
                {r.error && <p className="error-text small">{r.error}</p>}
                {steps.map(([id, s]) => <p key={id} className="wf-step"><span className={`wf-state ${s.status === "succeeded" ? "done" : s.status}`}><i aria-hidden="true" />{s.took ? (s.took === "yes" ? "Yes" : "No") : STEP_LABEL[s.status]}</span><button type="button" className="link-button" onClick={() => onOpen(id)}>{s.name}</button>{(s.error || s.off) && <span className="small muted">{s.error ?? "The run took the other side."}</span>}</p>)}
              </div>
            </details>
          );
        })}
      </div>
    </Dialog>
  );
}

/** When the agents of a workflow forget by themselves, and all of them at once (ADR-092). */
export function MemoryDialog({ flow, onSave, onClear, onClose }: { flow: CliWorkspace; onSave: (limit: number | null) => Promise<void>; onClear: () => void; onClose: () => void }) {
  return <Dialog title={`Memory of the agents of ${flow.name}`} width={560} onClose={onClose} actions={<><Button variant="outlined" icon="broom" onClick={onClear}>Clear all now…</Button><Button onClick={onClose}>Close</Button></>}>
    <LimitChoice key={flow.token_limit ?? "off"} value={flow.token_limit ?? null} onChange={(limit) => void onSave(limit)} />
    <p className="small muted">For every agent that has no limit of its own in its settings.</p>
  </Dialog>;
}
