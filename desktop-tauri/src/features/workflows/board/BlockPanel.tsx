import { useState } from "react";

import { agentProblem, agentState, agentWorkflowApi, isTrigger, type AgentFields, type AgentRun, type BlockConfig, type Side, type WorkflowAgent } from "../../../api/agentWorkflows";
import { friendly } from "../../../api/errors";
import { localTime } from "../../../api/format";
import { Icon } from "../../../components/icons";
import { Banner, Button, IconButton, TextField, useConfirm, useCopy } from "../../../components/ui";
import { useToast } from "../../../state/toast";
import { useControllerAddress } from "../../nodes/useControllerAddress";
import { agentIcon, StateChip } from "./AgentCard";
import { BlockForm } from "./BlockForm";
import { blockProblem, BLOCKS } from "./blocks";
import { ColorPicker, colorStyle } from "./color";
import { After, Before } from "./Connections";
import { following } from "./layout";

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

/** Everything about one block, beside the board. */
export function BlockPanel({ agent, agents, run, onClose, onSelect, onAddNext, onAgain, onConnect, onDisconnect, onUpdate, onDelete, refresh }: {
  agent: WorkflowAgent;
  agents: WorkflowAgent[];
  run: AgentRun | null;
  onClose: () => void;
  onSelect: (id: string) => void;
  onAddNext: () => void;
  onAgain: () => void;
  onConnect: (from: string, to: string, side?: Side) => void;
  onDisconnect: (from: string, to: string) => void;
  onUpdate: (changes: Partial<AgentFields>) => Promise<boolean>;
  onDelete: () => void;
  refresh: () => Promise<void>;
}) {
  const block = agent.block!;
  const [edited, setDraft] = useState<BlockConfig>(block.config);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState(agent.name);
  const wrong = blockProblem(edited);
  const changed = !same(edited, block.config);
  const problem = agentProblem(agent, run);
  const save = async () => {
    setSaving(true);
    const draft = "url" in edited ? { ...edited, url: edited.url.trim() } : edited;
    // a value that was entered is saved now, and never shown again
    const saved: BlockConfig = draft.type === "http" ? { ...draft, headers: draft.headers.map((h) => ({ name: h.name, value: null })) } : draft;
    if (await onUpdate({ block: draft })) setDraft(saved);
    setSaving(false);
  };
  return (
    <aside className="wf-panel" aria-label={`Block: ${agent.name}`} style={colorStyle(agent.color)}>
      <header>
        <span className="wf-avatar big"><Icon name={agentIcon(agent)} size={22} /></span>
        <div className="grow">
          <div className="row"><h2 className="ellipsis">{agent.name}</h2><StateChip state={agentState(agent, run)} /></div>
          <p className="small muted">{BLOCKS[block.type].help}</p>
        </div>
        <IconButton icon="close" label="Close the panel" onClick={onClose} />
      </header>
      <div className="wf-tab-body wf-block-body">
        {problem && <div className="wf-problem" role="status"><p>{problem.text}</p>{problem.again && <Button variant="outlined" icon="refresh" onClick={onAgain}>Run again from here</Button>}</div>}
        <form className="stack-12" onSubmit={(e) => { e.preventDefault(); if (changed && !wrong && !saving) void save(); }}>
          <BlockForm value={edited} onChange={setDraft} />
          {changed && wrong && <p className="small muted" role="status">{wrong}</p>}
          <Button type="submit" busy={saving} disabled={!changed || !!wrong}>Save</Button>
        </form>
        {block.type === "webhook" && <Address agent={agent} agents={agents} refresh={refresh} />}
        <LastResult agent={agent} />
        <After {...{ agent, agents, run, onSelect, onConnect, onDisconnect, onAddNext }} />
        {!isTrigger(agent) && <Before {...{ agent, agents, run, onSelect, onConnect, onDisconnect }} />}
        <section className="stack-8">
          <TextField label="Name" value={name} onChange={setName} maxLength={60} />
          <Button variant="outlined" disabled={!name.trim() || name.trim() === agent.name} onClick={() => void onUpdate({ name: name.trim() })}>Save name</Button>
        </section>
        <section><h3>Card color</h3><ColorPicker value={agent.color} onChange={(color) => void onUpdate({ color })} /></section>
        <section><Button variant="outlined" icon="delete" className="wf-wide error-text" onClick={onDelete}>Delete this card</Button></section>
      </div>
    </aside>
  );
}

function LastResult({ agent }: { agent: WorkflowAgent }) {
  const { type, result, next_run_at: next } = agent.block!;
  const said = result?.output;
  return (
    <section>
      <h3>{type === "webhook" ? "What came in last" : type === "http" ? "Last answer" : "Last time"}</h3>
      {!result ? <p className="small muted">Nothing yet.</p> : <>
        <p className="small muted">{localTime(result.at)}</p>
        {result.error && <p className={`small ${result.status === "failed" ? "error-text" : ""}`}>{result.status === "skipped" ? "Skipped. " : ""}{result.error}</p>}
        {type === "if" ? <p>{said === "yes" ? "Yes" : "No"}</p> : said ? <pre className="wf-result">{said}</pre> : type === "schedule" ? !result.error && <p className="small">It started the workflow.</p> : !result.error && <p className="small muted">It was empty.</p>}
      </>}
      {next && <p className="small">Next time: {localTime(next)}</p>}
    </section>
  );
}

/** Where another app calls a webhook. The address is its key, so it is hidden
 * until the user wants to see it. */
function Address({ agent, agents, refresh }: { agent: WorkflowAgent; agents: WorkflowAgent[]; refresh: () => Promise<void> }) {
  const { baseUrl, configured, loopback, isLocal, localExposed } = useControllerAddress();
  const [shown, setShown] = useState(false);
  const copy = useCopy();
  const toast = useToast();
  const { confirm, element } = useConfirm();
  const onlyHere = loopback && isLocal && !localExposed;
  const { token } = agent.block!;
  const after = following(agents, agent.id);
  const alone = agents.filter((a) => after.has(a.id) && a.settings.agent.mode === "autonomous");
  const start = `${onlyHere ? configured : baseUrl}/api/v1/hooks/`;
  const renew = async () => {
    if (!(await confirm({ title: "Make a new address?", message: "The address you have now stops working at once. Every app that calls it needs the new one.", confirmLabel: "New address" }))) return;
    try { await agentWorkflowApi.newWebhookAddress(agent.id); } catch (e) { toast.show(friendly(e), "error"); }
    await refresh();
  };
  return (
    <section className="stack-8">
      <h3>Its address</h3>
      {token ? <p className="wf-address mono" aria-label="Address">{start}{shown ? token : "••••••••"}</p> : <p className="small muted">The saved address can't be read any more. Make a new one.</p>}
      <div className="row wrap">
        {token && <><Button variant="outlined" icon="copy" onClick={() => void copy(start + token)}>Copy</Button><Button variant="text" onClick={() => setShown(!shown)}>{shown ? "Hide" : "Show"}</Button></>}
        <Button variant="text" icon="refresh" onClick={() => void renew()}>New address</Button>
      </div>
      <p className="small muted">Another app starts the workflow with a POST request to it. Whoever has the address can do that, so keep it like a password.</p>
      <p className="small muted">{onlyHere ? "Only apps on this computer can reach it. For other devices, turn on Settings → This computer → Network." : "Every device that can reach the controller can call it."}</p>
      {alone.length > 0 && <Banner kind="warning">{alone.map((a) => a.name).join(", ")} {alone.length === 1 ? "works" : "work"} in the mode Autonomous and changes files without asking, also because of what another app sends. The mode Agent asks first.</Banner>}
      {element}
    </section>
  );
}
