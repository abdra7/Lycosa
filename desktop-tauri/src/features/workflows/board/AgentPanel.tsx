import { useEffect, useRef, useState, type ReactNode } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";

import { agentProblem, agentState, modelLabel, type AgentFields, type AgentRun, type WorkflowAgent } from "../../../api/agentWorkflows";
import { agentIsBusy, sessionIsRunning, usesTools } from "../../../api/cli";
import { api } from "../../../api/client";
import { credentialProblem, friendly } from "../../../api/errors";
import { displayPath, localTime } from "../../../api/format";
import { useCollections } from "../../../api/queries";
import { taskOutput, taskPrompt, type AgentEvent, type TaskInfo } from "../../../api/types";
import { Answer } from "../../../components/Answer";
import { Icon } from "../../../components/icons";
import { Button, IconButton, SelectField, Spinner, TextField } from "../../../components/ui";
import { useToast } from "../../../state/toast";
import { CredentialAction } from "../../llm/UpdateKey";
import { AGENT_MODES, AgentEventRow, BackgroundCommands, useAgentEvents, useBackgroundCommands, useDecidedApprovals, useUndoneCheckpoints } from "../../tasks/AgentTimeline";
import { agentIcon, StateChip } from "./AgentCard";
import { CopyFiles, CopySetting } from "./AgentCopy";
import { ColorPicker, colorStyle } from "./color";
import { following } from "./layout";
import { useAsk } from "./useBoard";

export type PanelTab = "chat" | "context" | "files" | "settings";
const TABS: { value: PanelTab; label: string }[] = [
  { value: "chat", label: "Chat" },
  { value: "context", label: "Context" },
  { value: "files", label: "Files" },
  { value: "settings", label: "Settings" },
];

const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

/** Everything about one agent, beside the board. */
export function AgentPanel({ agent, agents, run, computer, tab, onTab, onClose, onSelect, onAddNext, onAgain, onConnect, onDisconnect, onUpdate, onModel, onSameModel, onCopyForAll, onDelete, refresh }: {
  agent: WorkflowAgent;
  agents: WorkflowAgent[];
  run: AgentRun | null;
  computer: string | null;
  tab: PanelTab;
  onTab: (tab: PanelTab) => void;
  onClose: () => void;
  onSelect: (id: string) => void;
  onAddNext: () => void;
  onAgain: () => void;
  onConnect: (from: string, to: string) => void;
  onDisconnect: (from: string, to: string) => void;
  onUpdate: (changes: Partial<AgentFields>) => Promise<boolean>;
  onModel: () => void;
  onSameModel: () => void;
  onCopyForAll: () => void;
  onDelete: () => void;
  refresh: () => Promise<void>;
}) {
  const working = sessionIsRunning(agent);
  const events = useAgentEvents(agent);
  const [acting, setActing] = useState(false);
  const toast = useToast();
  const act = async (fn: () => Promise<unknown>) => {
    setActing(true);
    try { await fn(); } catch (e) { toast.show(friendly(e), "error"); } finally {
      setActing(false);
      void refresh();
      void events.refetch();
    }
  };
  const agentId = agent.agent?.session_id;
  return (
    <aside className="wf-panel" aria-label={`Agent: ${agent.name}`} style={colorStyle(agent.color)}>
      <header>
        <span className="wf-avatar big"><Icon name={agentIcon(agent)} size={22} /></span>
        <div className="grow">
          <div className="row"><h2 className="ellipsis">{agent.name}</h2><StateChip state={agentState(agent, run)} /></div>
          <p className="small muted wf-two-lines">{agent.purpose ?? "No job yet"}</p>
        </div>
        {agentIsBusy(agent) && agentId && <IconButton icon="stop" label={`Stop ${agent.name}`} disabled={acting} onClick={() => void act(() => api.stopAgentSession(agentId))} />}
        <IconButton icon="close" label="Close the panel" onClick={onClose} />
      </header>
      <div className="wf-tabs" role="tablist" aria-label="Agent">
        {TABS.map((t) => <button key={t.value} type="button" role="tab" id={`wf-tab-${t.value}`} aria-selected={tab === t.value} aria-controls="wf-tab-body" onClick={() => onTab(t.value)}>{t.label}</button>)}
      </div>
      <div className="wf-tab-body" role="tabpanel" id="wf-tab-body" aria-labelledby={`wf-tab-${tab}`}>
        {tab === "chat" && <ChatTab {...{ agent, agents, run, computer, events, acting, act, onSelect, onAddNext, onAgain, onConnect, onDisconnect, onModel, refresh }} />}
        {tab === "context" && <ContextTab key={agent.id} {...{ agent, agents, working, onUpdate, onSelect }} />}
        {tab === "files" && (agent.agent?.worktree ? <CopyFiles key={agent.id} {...{ agent, agents, refresh }} /> : <FilesTab {...{ agent, events, acting, act, onModel }} />)}
        {tab === "settings" && <SettingsTab key={agent.id} {...{ agent, computer, working, onUpdate, onModel, onSameModel, onCopyForAll, onDelete, alone: agents.length < 2 }} others={agents.filter((a) => a.id !== agent.id && usesTools(a) && !a.settings.agent.worktree).length} />}
      </div>
    </aside>
  );
}

type Events = ReturnType<typeof useAgentEvents>;
type Act = (fn: () => Promise<unknown>) => Promise<void>;

function ChatTab({ agent, agents, run, computer, events, acting, act, onSelect, onAddNext, onAgain, onConnect, onDisconnect, onModel, refresh }: {
  agent: WorkflowAgent; agents: WorkflowAgent[]; run: AgentRun | null; computer: string | null; events: Events; acting: boolean; act: Act;
  onSelect: (id: string) => void; onAddNext: () => void; onAgain: () => void; onConnect: (from: string, to: string) => void; onDisconnect: (from: string, to: string) => void; onModel: () => void; refresh: () => Promise<void>;
}) {
  const [draft, setDraft] = useState("");
  const { ask, pending, sent } = useAsk(agent, refresh);
  const busy = pending || sessionIsRunning(agent);
  const decided = useDecidedApprovals(events.data);
  const undone = useUndoneCheckpoints(events.data);
  const background = useBackgroundCommands(agent, events.data);
  const agentId = agent.agent?.session_id;
  const waiting = agent.agent?.status === "awaiting_approval";
  // chat turns (tasks) and what an agent with tools did, in the order it happened
  const talk = [
    ...agent.tasks.map((t) => ({ at: Date.parse(t.queued_at), key: `t:${t.id}`, node: <Turn key={`t:${t.id}`} agent={agent} task={t} /> })),
    ...(agentId ? events.data ?? [] : []).map((e) => ({ at: Date.parse(e.created_at), key: `e:${e.seq}`, node: (
      <AgentEventRow key={`e:${e.seq}`} event={e} decided={decided.has(String(e.payload["approval_id"]))} waiting={waiting} undone={undone.has(String(e.payload["checkpoint_id"]))} disabled={acting}
        onDecide={(approval, decision, extra) => void act(() => api.decideAgentApproval(agentId!, approval, decision, extra))}
        onUndo={agentIsBusy(agent) ? undefined : (checkpoint) => void act(() => api.rollbackAgentChange(agentId!, checkpoint))} />
    ) })),
  ].sort((a, b) => (a.at || 0) - (b.at || 0));
  const log = useRef<HTMLDivElement>(null);
  const last = agent.tasks[agent.tasks.length - 1];
  useEffect(() => { if (log.current) log.current.scrollTop = log.current.scrollHeight; }, [agent.id, talk.length, last?.status, sent, agent.agent?.status]);
  const submit = () => {
    const prompt = draft.trim();
    if (!prompt || busy) return;
    setDraft("");
    ask(prompt).catch(() => setDraft((now) => now || prompt));
  };
  const problem = pending ? null : agentProblem(agent, run);
  const next = agents.filter((a) => a.depends_on.includes(agent.id));
  const before = agent.depends_on.map((id) => agents.find((a) => a.id === id)).filter((a): a is WorkflowAgent => !!a);
  return (
    <>
      <section className="wf-chat">
        <div className="wf-log" ref={log} role="log" aria-label={`Chat with ${agent.name}`} aria-live="polite">
          {!talk.length && !sent && <p className="muted small wf-empty-chat">Nothing here yet. Write to this agent below, or run the workflow.</p>}
          {talk.map((t) => t.node)}
          {sent && !(last && taskPrompt(last) === sent && !last.finished_at) && !usesTools(agent) && <p className="wf-you">{sent}</p>}
          {agent.agent?.status === "running" && <p className="wf-working"><Spinner small /> Working…</p>}
          {agentId && background.data && <BackgroundCommands commands={background.data} disabled={acting} onStop={(task) => void act(async () => { await api.stopAgentBackgroundCommand(agentId, task); await background.refetch(); })} />}
          {events.isError && <p className="error-text small">Could not load what the agent did: {friendly(events.error)}</p>}
        </div>
        {problem && <div className="wf-problem" role="status">
          <p>{problem.text}</p>
          {problem.again && <Button variant="outlined" icon="refresh" onClick={onAgain}>Run again from here</Button>}
        </div>}
        <form className="wf-composer" onSubmit={(e) => { e.preventDefault(); submit(); }}>
          <textarea aria-label={`Message to ${agent.name}`} rows={2} maxLength={10000} value={draft} disabled={busy} placeholder={waiting ? "Waiting for your approval…" : busy ? "Working…" : "Ask the agent to continue, modify, or provide more details…"}
            onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); } }} />
          <div className="row">
            <span className="small muted grow">{before.length ? `Also gets the latest answers of ${before.map((b) => b.name).join(", ")}.` : "Shift + Enter for a new line."}</span>
            <button type="submit" className="wf-send" aria-label={`Send message to ${agent.name}`} disabled={busy || !draft.trim()}>{busy ? <Spinner small /> : <Icon name="send" size={18} />}</button>
          </div>
        </form>
      </section>
      <Relations title="Sub-agents" note="They work after this agent and get its answer." empty="No sub-agents yet." agents={next} run={run} onSelect={onSelect} remove={(id) => onDisconnect(agent.id, id)}>
        <Button variant="outlined" icon="add" className="wf-wide" onClick={onAddNext}>Create sub-agent</Button>
      </Relations>
      <Relations title="Dependencies" note="They work before this agent. It gets their answers." empty="None. This agent starts right away." agents={before} run={run} onSelect={onSelect} remove={(id) => onDisconnect(id, agent.id)}>
        <Connect agent={agent} agents={agents} onConnect={(id) => onConnect(id, agent.id)} />
      </Relations>
      <section>
        <h3>Works with</h3>
        <div className="wf-place">
          <p className="row"><Icon name="memory" size={16} /><span className="grow wf-path">{modelLabel(agent.settings)}</span></p>
          <p className="row"><Icon name="computer" size={16} /><span className="grow ellipsis">{computer ?? "Lycosa chooses the computer"}</span></p>
          {usesTools(agent) && agent.settings.agent.workspace && <p className="row"><Icon name="folder" size={16} /><span className="grow wf-path">{agent.settings.agent.worktree ? "Its own copy of " : ""}{displayPath(agent.settings.agent.workspace)}</span></p>}
          <Button variant="outlined" icon="settings" disabled={sessionIsRunning(agent)} onClick={onModel}>Change</Button>
        </div>
      </section>
    </>
  );
}

/** One question and its answer. */
function Turn({ agent, task }: { agent: WorkflowAgent; task: TaskInfo }) {
  const output = taskOutput(task);
  const problem = task.status === "failed" ? credentialProblem(task.result?.["account_id"], task.result?.["fix"]) : null;
  const model = task.result?.["model"];
  const node = task.result?.["node_name"];
  const running = !["succeeded", "failed"].includes(task.status);
  return (
    <div className="wf-turn">
      <p className="wf-you" title={localTime(task.queued_at)}>{taskPrompt(task)}</p>
      <div className="wf-answer">
        <span className="wf-avatar"><Icon name={agentIcon(agent)} size={16} /></span>
        <div className="grow">
          <p><strong>{agent.name}</strong> <span className="small muted">{clock(task.finished_at ?? task.queued_at)}</span></p>
          {running && <p className="wf-working"><Spinner small /> Working…</p>}
          {output !== null && <Answer className="wf-text" text={output} />}
          {task.error && <p className="error-text wf-text">{task.error}</p>}
          {problem && <CredentialAction problem={problem} />}
          {!!model && <p className="small muted">{String(model)}{node ? ` on ${String(node)}` : ""}</p>}
        </div>
      </div>
    </div>
  );
}

function Relations({ title, note, empty, agents, run, onSelect, remove, children }: { title: string; note: string; empty: string; agents: WorkflowAgent[]; run: AgentRun | null; onSelect: (id: string) => void; remove: (id: string) => void; children: ReactNode }) {
  return (
    <section>
      <h3 title={note}>{title}</h3>
      {agents.length ? <ul className="wf-list">
        {agents.map((a) => (
          <li key={a.id} style={colorStyle(a.color)}>
            <button type="button" className="wf-row" onClick={() => onSelect(a.id)}><span className="wf-avatar small"><Icon name={agentIcon(a)} size={14} /></span><span className="grow ellipsis">{a.name}</span><StateChip state={agentState(a, run)} /></button>
            <IconButton icon="close" label={`Disconnect ${a.name}`} onClick={() => remove(a.id)} />
          </li>
        ))}
      </ul> : <p className="small muted">{empty}</p>}
      {children}
    </section>
  );
}

/** The way to connect without drawing a line. */
function Connect({ agent, agents, onConnect }: { agent: WorkflowAgent; agents: WorkflowAgent[]; onConnect: (id: string) => void }) {
  const after = following(agents, agent.id); // these would make a circle
  const possible = agents.filter((a) => !after.has(a.id) && !agent.depends_on.includes(a.id));
  if (!possible.length) return null;
  return <select className="select" aria-label="Add a dependency" value="" onChange={(e) => onConnect(e.target.value)}><option value="" disabled>Add a dependency…</option>{possible.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select>;
}

function ContextTab({ agent, agents, working, onUpdate, onSelect }: { agent: WorkflowAgent; agents: WorkflowAgent[]; working: boolean; onUpdate: (changes: Partial<AgentFields>) => Promise<boolean>; onSelect: (id: string) => void }) {
  const [purpose, setPurpose] = useState(agent.purpose ?? "");
  const collections = useCollections();
  const saved = agent.settings.knowledge_collection;
  const before = agents.filter((a) => agent.depends_on.includes(a.id));
  return (
    <>
      <section className="stack-8">
        <TextField label="Job" value={purpose} onChange={setPurpose} multiline rows={4} maxLength={500} placeholder="What this agent does, for example: Design the database tables." help="Its model reads this with every prompt." />
        <Button disabled={purpose.trim() === (agent.purpose ?? "")} onClick={() => void onUpdate({ purpose: purpose.trim() || null })}>Save job</Button>
      </section>
      <section>
        <SelectField label="Knowledge" value={saved ?? ""} disabled={working} onChange={(value) => void onUpdate({ settings: { ...agent.settings, knowledge_collection: value || null } })}
          options={[{ value: "", label: "None" }, ...(collections.data ?? []).map((c) => ({ value: c.name, label: `Collection: ${c.name}` })), ...(saved && !(collections.data ?? []).some((c) => c.name === saved) ? [{ value: saved, label: saved }] : [])]}
          help="Lycosa searches it with each prompt." />
      </section>
      <section>
        <h3>Answers it gets</h3>
        {!before.length && <p className="small muted">None. Connect another agent into this one, and its latest answer goes with each prompt.</p>}
        {before.map((a) => {
          const answer = [...a.tasks].reverse().map((t) => t.status === "succeeded" ? taskOutput(t) : null).find(Boolean);
          return <details key={a.id} className="wf-received"><summary>{a.name}</summary>{answer ? <Answer className="wf-text small" text={answer} /> : <p className="wf-text small">{usesTools(a) ? "Its answer is in its own chat." : "No answer yet."}</p>}<Button variant="text" onClick={() => onSelect(a.id)}>Open {a.name}</Button></details>;
        })}
      </section>
    </>
  );
}

interface Edit { removed: string; added: string }
interface FileChange { path: string; change: string; checkpoint: string | null; at: string; edits: Edit[] }
/** What a call put into its file, from what the agent was asked to run. */
function editOf(call: AgentEvent | undefined): Edit | null {
  const a = (call?.payload["arguments"] ?? {}) as Record<string, unknown>;
  if (call?.payload["tool"] === "edit_file") return { removed: String(a["old_text"] ?? ""), added: String(a["new_text"] ?? "") };
  if (call?.payload["tool"] === "create_file") return { removed: "", added: String(a["content"] ?? "") };
  return null;
}
/** The latest change of each file, newest first, with all edits still in it. */
export function changedFiles(events: AgentEvent[]): FileChange[] {
  const calls = new Map(events.filter((e) => e.kind === "tool_call").map((e) => [e.payload["call_id"], e]));
  const undone = new Set(events.filter((e) => e.kind === "rollback").map((e) => String(e.payload["checkpoint_id"])));
  const files = new Map<string, FileChange>();
  for (const e of events) {
    if (e.kind !== "tool_result" || e.payload["status"] !== "succeeded") continue;
    const checkpoint = typeof e.payload["checkpoint_id"] === "string" ? e.payload["checkpoint_id"] : null;
    if (checkpoint && undone.has(checkpoint)) continue;
    for (const p of (e.payload["affected_paths"] as { path: string; change: string }[] | undefined) ?? []) {
      const edit = editOf(calls.get(e.payload["call_id"]));
      // a new or replaced file starts over; an edit adds to what was there
      const before = calls.get(e.payload["call_id"])?.payload["tool"] === "edit_file" ? files.get(p.path)?.edits ?? [] : [];
      files.delete(p.path);
      files.set(p.path, { ...p, checkpoint, at: e.created_at, edits: edit ? [...before, edit] : before });
    }
  }
  return [...files.values()].reverse();
}

const MAX_LINES = 200;
/** The lines that went and the lines that came. */
function Diff({ edits, path }: { edits: Edit[]; path: string }) {
  const lines = edits.flatMap((e, i) => [
    ...(i ? [{ sign: "…", text: "" }] : []),
    ...(e.removed ? e.removed.replace(/\n$/, "").split("\n").map((text) => ({ sign: "-", text })) : []),
    ...(e.added ? e.added.replace(/\n$/, "").split("\n").map((text) => ({ sign: "+", text })) : []),
  ]);
  const count = (sign: string) => lines.filter((l) => l.sign === sign).length;
  return (
    <details className="wf-diff">
      <summary aria-label={`What changed in ${path}`}>What changed <span className="wf-added">+{count("+")}</span> <span className="wf-removed">-{count("-")}</span></summary>
      <pre>{lines.slice(0, MAX_LINES).map((l, i) => <span key={i} className={l.sign === "+" ? "wf-added" : l.sign === "-" ? "wf-removed" : "muted"}>{l.sign} {l.text}{"\n"}</span>)}{lines.length > MAX_LINES && <span className="muted">{`… ${lines.length - MAX_LINES} more lines`}</span>}</pre>
    </details>
  );
}

function FilesTab({ agent, events, acting, act, onModel }: { agent: WorkflowAgent; events: Events; acting: boolean; act: Act; onModel: () => void }) {
  if (!agent.agent && !usesTools(agent)) return <section className="stack-8"><p className="muted">This agent only chats, so it changes no files.</p><p className="small muted">To let it work in a folder, choose the mode Plan, Agent or Autonomous.</p><Button variant="outlined" icon="settings" disabled={sessionIsRunning(agent)} onClick={onModel}>Choose a mode</Button></section>;
  if (events.isPending) return <Spinner />;
  const files = changedFiles(events.data ?? []);
  return (
    <section>
      <h3>Changed files ({files.length})</h3>
      {!files.length && <p className="small muted">This agent has not changed a file.</p>}
      <ul className="wf-list">
        {files.map((f) => (
          <li key={f.path} className="wf-file">
            <span className="wf-row"><Icon name="file" size={16} /><span className="grow"><span className="wf-path">{f.path}</span><span className="small muted">{f.change} · {localTime(f.at)}</span></span></span>
            {f.checkpoint && !agentIsBusy(agent) && <Button variant="text" disabled={acting} aria-label={`Undo ${f.path}`} onClick={() => void act(() => api.rollbackAgentChange(agent.agent!.session_id, f.checkpoint!))}>Undo</Button>}
            {f.edits.length > 0 && <Diff edits={f.edits} path={f.path} />}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** What was answered with "don't ask again", and how to take it back. */
function Rules({ sessionId }: { sessionId: string }) {
  const toast = useToast();
  const rules = useQuery({ queryKey: ["agent", "rules", sessionId], queryFn: () => api.listAgentRules(sessionId) });
  const remove = useMutation({ mutationFn: (id: string) => api.removeAgentRule(sessionId, id), onError: (e) => toast.show(friendly(e), "error"), onSettled: () => rules.refetch() });
  return (
    <section>
      <h3>Doesn't ask before</h3>
      {rules.isPending ? <Spinner small /> : rules.isError ? <p className="error-text small">{friendly(rules.error)}</p> : !rules.data.length ? <p className="small muted">Nothing yet. "Yes, and don't ask again" adds a command or a tool here, for this folder.</p> : <ul className="wf-list">
        {rules.data.map((r) => (
          <li key={r.id}>
            <span className="wf-row"><Icon name={r.kind === "deny" ? "stop" : "shield"} size={16} /><code className="grow ellipsis" title={r.pattern}>{r.pattern}</code>{r.kind === "deny" && <span className="small error-text">never runs</span>}</span>
            <IconButton icon="close" label={`Ask again before ${r.pattern}`} onClick={() => { if (!remove.isPending) remove.mutate(r.id); }} />
          </li>
        ))}
      </ul>}
    </section>
  );
}

function SettingsTab({ agent, computer, working, alone, others, onUpdate, onModel, onSameModel, onCopyForAll, onDelete }: { agent: WorkflowAgent; computer: string | null; working: boolean; alone: boolean; others: number; onCopyForAll: () => void; onUpdate: (changes: Partial<AgentFields>) => Promise<boolean>; onModel: () => void; onSameModel: () => void; onDelete: () => void }) {
  const [name, setName] = useState(agent.name);
  const mode = AGENT_MODES.find((m) => m.value === agent.settings.agent.mode);
  return (
    <>
      <section className="stack-8">
        <TextField label="Name" value={name} onChange={setName} maxLength={60} disabled={working} />
        <Button disabled={working || !name.trim() || name.trim() === agent.name} onClick={() => void onUpdate({ name: name.trim() })}>Save name</Button>
      </section>
      <section>
        <h3>Card color</h3>
        <ColorPicker value={agent.color} onChange={(color) => void onUpdate({ color })} />
      </section>
      <section className="stack-8">
        <h3>Model and tools</h3>
        <dl className="wf-facts"><dt>Model</dt><dd>{modelLabel(agent.settings)}</dd><dt>Computer</dt><dd>{computer ?? "Lycosa chooses"}</dd><dt>Mode</dt><dd>{mode?.label}: {mode?.help}</dd></dl>
        <Button variant="outlined" icon="settings" className="wf-wide" disabled={working} onClick={onModel}>Change model, computer or tools</Button>
        {!alone && <Button variant="outlined" icon="copy" className="wf-wide" onClick={onSameModel}>Use this model for all agents</Button>}
        {working && <p className="small muted">You can change these when the agent has finished.</p>}
      </section>
      <CopySetting {...{ agent, others, working, onUpdate }} onForAll={onCopyForAll} />
      {agent.agent && usesTools(agent) && <Rules sessionId={agent.agent.session_id} />}
      <section><Button variant="outlined" icon="delete" className="wf-wide error-text" disabled={working} onClick={onDelete}>Delete this agent</Button></section>
    </>
  );
}
