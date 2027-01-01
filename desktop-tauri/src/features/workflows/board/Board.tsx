import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { agentState, agentWorkflowApi, isTrigger, type AgentFields, type Point, type Side, type WorkflowAgent } from "../../../api/agentWorkflows";
import { again } from "../../../api/attachments";
import { agentIsBusy, DEFAULT_CLI_SETTINGS, sessionIsRunning, usesTools, type CliAgentSettings, type CliSettings } from "../../../api/cli";
import { api } from "../../../api/client";
import { friendly } from "../../../api/errors";
import { heartbeatAge } from "../../../api/format";
import { useLlmRouting, useNodes } from "../../../api/queries";
import { routeFor } from "../../../api/types";
import { Icon } from "../../../components/icons";
import { Button, IconButton, Spinner, useConfirm, useOutsideClick } from "../../../components/ui";
import { useArrival } from "../../../state/nav";
import { useToast } from "../../../state/toast";
import { ClearDialog } from "../../commands/Memory";
import { SessionSettings } from "../../tasks/SessionSettings";
import { openedKey, remember, remembered } from "../opened";
import { AgentCard, BlockCard } from "./AgentCard";
import { AgentPanel, type PanelTab } from "./AgentPanel";
import { triggerText } from "./blocks";
import { BlockPanel } from "./BlockPanel";
import { Canvas } from "./Canvas";
import { ColorPicker } from "./color";
import { CopyModelDialog } from "./CopyModel";
import { AgentDialog, MemoryDialog, RunDialog, runLabel, RunsDialog, WorkflowNameDialog, type NewAgent } from "./dialogs";
import { FlowStrip } from "./FlowStrip";
import { CARD_W, following, layout, sideOf } from "./layout";
import { SOFTWARE_TEAM } from "./template";
import { keys, useBoard } from "./useBoard";

type Modal =
  | { kind: "workflow" } | { kind: "rename" } | { kind: "runs" }
  | { kind: "agent"; after: string | null; at: Point | null; side?: Side }
  | { kind: "run"; from: string | null }
  | { kind: "model"; id: string }
  | { kind: "copy"; id: string } | { kind: "memory" } | { kind: "clear" }
  | null;

/** The agent workflows: pick one, see its agents on the board, run it. */
export function Board({ scope, tabs }: { scope: string; tabs: ReactNode }) {
  const queries = useQueryClient();
  const toast = useToast();
  const { confirm, element } = useConfirm();
  const flows = useQuery({ queryKey: keys.list(scope), queryFn: agentWorkflowApi.list });
  const nodes = useNodes();
  const routing = useLlmRouting();
  /** A first agent thinks with this route, when there is one. */
  const routed = [routeFor(routing.data, "default", "personal"), routeFor(routing.data, "default", "deployment")].some((r) => r && r.chain.length > 0);
  const [flowId, setFlowId] = useState(() => remembered(openedKey(scope)));
  const flow = flows.data?.find((f) => f.id === flowId) ?? flows.data?.[0];
  const [selectedId, setSelectedId] = useState<string | null>(null);
  // the panel follows an agent with tools every second
  const { board, run, update, place, refresh } = useBoard(scope, flow?.id, (all) => all.some((a) => a.id === selectedId && agentIsBusy(a)));
  const agents = useMemo(() => (board.data?.agents ?? []).filter((a) => !a.archived), [board.data]);
  const bots = agents.filter((a) => !a.block);
  const byId = useMemo(() => new Map(agents.map((a) => [a.id, a])), [agents]);
  const [tab, setTab] = useState<PanelTab>("chat");
  const [folded, setFolded] = useState<ReadonlySet<string>>(new Set());
  const [menuFor, setMenuFor] = useState<string | null>(null);
  const [menu, setMenu] = useState<"flow" | "view" | null>(null);
  const menuRef = useOutsideClick<HTMLDivElement>(() => setMenu(null));
  const [modal, setModal] = useState<Modal>(null);
  const [strip, setStrip] = useState(() => remembered("lycosa-workflow-strip") !== "off");
  const [building, setBuilding] = useState<string | null>(null);
  const selected = selectedId ? byId.get(selectedId) ?? null : null;
  const running = run?.status === "running";
  // the room for the cards, with the side panel closed
  const whole = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState({ w: 1200, h: 460 });
  const ready = !!flow && agents.length > 0;
  useLayoutEffect(() => {
    const el = whole.current;
    if (!el) return;
    const height = (part: string) => el.querySelector<HTMLElement>(part)?.offsetHeight ?? 0;
    const measure = () => { if (el.clientWidth) setRoom({ w: el.clientWidth, h: el.clientHeight - height(".wf-head") - height(".wf-below") }); };
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    measure();
    return () => observer.disconnect();
  }, [ready, strip]);
  const boxes = useMemo(() => layout(agents, folded, room), [agents, folded, room]);
  const computerOf = (a: WorkflowAgent) => {
    const id = a.settings.agent.mode !== "chat" ? a.settings.agent.node_id : a.node_id;
    return id ? nodes.data?.find((n) => n.id === id)?.name ?? "Unavailable computer" : null;
  };
  /** The computer whose own model an agent with tools uses, when it isn't an account's. */
  const modelOn = (a: WorkflowAgent) => usesTools(a) && a.node_id && !a.settings.route && !a.settings.llm_account_id ? nodes.data?.find((n) => n.id === a.node_id)?.name ?? "Unavailable computer" : null;

  const choose = (id: string) => { setFlowId(id); remember(openedKey(scope), id); setSelectedId(null); setFolded(new Set()); setMenu(null); setMenuFor(null); };
  const select = (id: string | null, to: PanelTab = "chat") => { setSelectedId(id); setTab(to); setMenuFor(null); };
  useArrival("agent", (chat) => { choose(chat.place_id); if (chat.session_id) select(chat.session_id); });
  const open = (next: Modal) => { setModal(next); setMenu(null); setMenuFor(null); };
  const attempt = async (fn: () => Promise<unknown>) => {
    try { await fn(); } catch (e) { toast.show(friendly(e), "error"); } finally { void refresh(); }
  };

  /** What a new agent thinks with: the same as the one before it. Its mode and its folder
   * are offered too, but whether what is in the folder may go to a provider is asked for
   * each agent. */
  const before = (id: string | null) => {
    // a block has no model: look at what comes before it
    let after = id ? byId.get(id) ?? null : null;
    while (after?.block) after = byId.get(after.depends_on[0] ?? "") ?? null;
    return after;
  };
  const inferenceFor = async (after: WorkflowAgent | null): Promise<{ settings: CliSettings; node_id: string | null }> => {
    if (after) return { settings: { ...DEFAULT_CLI_SETTINGS, provider: after.settings.provider, route: after.settings.route, llm_account_id: after.settings.llm_account_id, model: after.settings.model, model_runtime: after.settings.model_runtime ?? null, reasoning_effort: after.settings.reasoning_effort ?? null }, node_id: after.node_id };
    const current = routing.isSuccess ? routing.data : (await routing.refetch({ throwOnError: true })).data;
    const set = [routeFor(current, "default", "personal"), routeFor(current, "default", "deployment")].some((r) => r && r.chain.length > 0);
    return { settings: { ...DEFAULT_CLI_SETTINGS, route: set ? "default" : null }, node_id: null };
  };
  const withTools = async (after: WorkflowAgent | null, agent: CliAgentSettings) => {
    const { settings, node_id } = await inferenceFor(after);
    return { settings: { ...settings, agent }, node_id };
  };
  const addAgent = async (made: NewAgent, at: Point | null) => {
    const after = made.after ? byId.get(made.after) ?? null : null;
    const created = await agentWorkflowApi.addAgent(flow!.id, {
      name: made.name, purpose: made.purpose, color: made.color, depends_on: after ? [after.id] : [], position: at && { x: Math.round(at.x - CARD_W / 2), y: Math.round(at.y) },
      ...(after && made.side ? { branches: { [after.id]: made.side } } : {}),
      ...(made.block ? { block: made.block, settings: DEFAULT_CLI_SETTINGS } : await withTools(before(after?.id ?? null), made.agent)),
    });
    // one card with a place of its own: the others keep theirs
    if (at && agents.some((a) => !a.position)) await place(here());
    await refresh();
    setModal(null);
    select(created.id);
  };
  const buildTeam = async (id: string) => {
    const made = new Map<string, string>();
    try {
      const inference = await inferenceFor(null);
      for (const [i, t] of SOFTWARE_TEAM.entries()) {
        setBuilding(`Adding agents… ${i + 1} of ${SOFTWARE_TEAM.length}`);
        const agent = await agentWorkflowApi.addAgent(id, { name: t.name, purpose: t.purpose, depends_on: t.after ? [made.get(t.after)!] : [], ...inference });
        made.set(t.key, agent.id);
      }
    } catch (e) { toast.show(friendly(e), "error"); } finally {
      setBuilding(null);
      await refresh();
    }
  };
  /** From here on the cards stay where they are now. */
  const here = () => Object.fromEntries(agents.filter((a) => !a.position).map((a) => { const b = boxes.get(a.id)!; return [a.id, { x: Math.round(b.x), y: Math.round(b.y) }]; }));
  const move = (id: string, to: Point) => void place({ ...here(), [id]: to });
  const tidy = () => void place(Object.fromEntries(agents.filter((a) => a.position).map((a) => [a.id, null])));
  const connect = (from: string, to: string, side?: Side) => {
    const [agent, source] = [byId.get(to)!, byId.get(from)!];
    if (agent.depends_on.includes(from)) return void (side && side !== sideOf(source, agent) && update(to, { branches: { ...agent.branches, [from]: side } }));
    if (isTrigger(agent)) return toast.show(`${agent.name} starts the workflow, so nothing comes before it.`, "error");
    if (following(agents, to).has(from)) return toast.show(`${byId.get(from)!.name} already works after ${agent.name}. This connection would make a circle.`, "error");
    void update(to, { depends_on: [...agent.depends_on, from], ...(side ? { branches: { ...agent.branches, [from]: side } } : {}) }).then((ok) => { if (ok) toast.show(`${byId.get(from)!.name} → ${agent.name}: connected`); });
  };
  const disconnect = (from: string, to: string) => void update(to, { depends_on: byId.get(to)!.depends_on.filter((d) => d !== from) });
  /** The other agents with tools get their own copy of the project too. */
  const copyForAll = () => attempt(async () => {
    const others = agents.filter((a) => usesTools(a) && !a.settings.agent.worktree);
    const free = others.filter((a) => !sessionIsRunning(a));
    for (const a of free) await agentWorkflowApi.updateAgent(a.id, { settings: { ...a.settings, agent: { ...a.settings.agent, worktree: true } } });
    toast.show(`${free.length} agent${free.length === 1 ? "" : "s"} changed${others.length > free.length ? `, ${others.length - free.length} at work and not changed` : ""}.`);
  });
  const keepsBranch = (some: WorkflowAgent[]) => some.some((a) => a.agent?.worktree) ? " Work in its own copy that you haven't merged stays on its Git branch." : "";
  const remove = async (agent: WorkflowAgent) => {
    if (!(await confirm(agent.block ? { title: "Delete this card?", message: `"${agent.name}" will be deleted.${isTrigger(agent) ? "" : " The cards after it are connected to the ones before it."} This cannot be undone.`, confirmLabel: "Delete", danger: true } : { title: "Delete this agent?", message: `"${agent.name}" and its chat will be deleted. The agents after it are connected to the ones before it.${keepsBranch([agent])} This cannot be undone.`, confirmLabel: "Delete", danger: true }))) return;
    await attempt(async () => { await agentWorkflowApi.removeAgent(agent.id); setSelectedId((id) => (id === agent.id ? null : id)); });
  };
  const removeFlow = async () => {
    setMenu(null);
    if (!(await confirm({ title: "Delete this workflow?", message: `"${flow!.name}", its ${agents.length} cards and their chats will be deleted.${keepsBranch(agents)} This cannot be undone.`, confirmLabel: "Delete", danger: true }))) return;
    try {
      await agentWorkflowApi.remove(flow!.id);
      setSelectedId(null);
      queries.setQueryData(keys.list(scope), flows.data?.filter((f) => f.id !== flow!.id));
    } catch (e) { toast.show(friendly(e), "error"); }
  };
  /** The last run once more, from this agent on, with the same text. */
  const runAgain = (id: string) => attempt(async () => agentWorkflowApi.run(flow!.id, await again(run!.input, run!.attachments), id));
  const stopAll = () => attempt(async () => {
    if (running) await agentWorkflowApi.stopRun(run.id);
    await Promise.all(agents.filter(agentIsBusy).map((a) => api.stopAgentSession(a.agent!.session_id)));
  });

  useEffect(() => {
    if (!menuFor) return;
    const close = (e: Event) => { if (!(e instanceof KeyboardEvent) ? !(e.target as HTMLElement).closest?.("[data-card-menu],[data-menu]") : e.key === "Escape") setMenuFor(null); };
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", close);
    return () => { document.removeEventListener("pointerdown", close); document.removeEventListener("keydown", close); };
  }, [menuFor]);

  const top = <div className="wf-top"><h1>Workflows</h1>{tabs}</div>;
  if (flows.isPending) return <>{top}<div className="fill-center"><Spinner /></div></>;
  if (flows.isError) return <>{top}<p className="error-text page">Failed to load: {friendly(flows.error)}</p></>;
  const states = agents.map((a) => agentState(a, run).key);
  const count = (key: string) => states.filter((s) => s === key).length;
  const steps = Object.values(run?.steps ?? {});
  const finished = steps.filter((s) => s.status !== "waiting" && s.status !== "running").length;
  const actions = menuFor ? byId.get(menuFor) : undefined;
  const nextOf = (id: string) => agents.filter((a) => a.depends_on.includes(id)).map((a) => a.id);
  const atWork = bots.filter(sessionIsRunning);
  const dialogs = <>
    {modal?.kind === "workflow" && <WorkflowNameDialog onClose={() => setModal(null)} onSave={async (name) => { const f = await agentWorkflowApi.create(name); await queries.invalidateQueries({ queryKey: keys.list(scope) }); choose(f.id); setModal(null); }} />}
    {modal?.kind === "rename" && flow && <WorkflowNameDialog name={flow.name} onClose={() => setModal(null)} onSave={async (name) => { await agentWorkflowApi.rename(flow.id, name); await queries.invalidateQueries({ queryKey: keys.list(scope) }); setModal(null); }} />}
    {modal?.kind === "agent" && flow && <AgentDialog agents={agents} before={before} routed={routed} after={modal.after} side={modal.side ?? null} onClose={() => setModal(null)} onSave={(made) => addAgent(made, modal.at)} />}
    {modal?.kind === "run" && flow && <RunDialog flow={flow.id} count={(modal.from ? bots.filter((a) => following(agents, modal.from!).has(a.id)) : bots).length} from={modal.from ? byId.get(modal.from)?.name ?? null : null} text={triggerText(modal.from ? [byId.get(modal.from)] : agents)} onClose={() => setModal(null)} onRun={async (input) => { await agentWorkflowApi.run(flow.id, input, modal.from); setModal(null); await refresh(); }} />}
    {modal?.kind === "runs" && <RunsDialog queryKey={keys.runs(scope, flow!.id)} workflowId={flow!.id} onClose={() => setModal(null)} onOpen={(id) => { setModal(null); if (byId.has(id)) select(id); }} />}
    {modal?.kind === "copy" && flow && byId.get(modal.id) && <CopyModelDialog flow={flow.id} source={byId.get(modal.id)!} agents={agents} onDone={refresh} onSetUp={(id) => open({ kind: "model", id })} onClose={() => setModal(null)} />}
    {modal?.kind === "memory" && flow && <MemoryDialog flow={flow} onSave={async (limit) => { await attempt(() => agentWorkflowApi.setLimit(flow.id, limit)); await queries.invalidateQueries({ queryKey: keys.list(scope) }); }} onClear={() => open({ kind: "clear" })} onClose={() => setModal(null)} />}
    {modal?.kind === "clear" && flow && <ClearDialog title={`Clear what ${bots.length} agent${bots.length === 1 ? "" : "s"} remember${bots.length === 1 ? "s" : ""}?`} count={bots.length - atWork.length} working={atWork.map((a) => a.name)} onClose={() => setModal(null)} onClear={() => attempt(() => agentWorkflowApi.clearAll(flow.id))} />}
    {modal?.kind === "model" && byId.get(modal.id) && <SessionSettings session={byId.get(modal.id)!} onClose={() => setModal(null)} onSave={async (changes) => { await agentWorkflowApi.updateAgent(modal.id, changes as Partial<AgentFields>); await refresh(); setModal(null); }} />}
    {element}
  </>;

  if (!flow) return <>
    {top}
    <div className="wf-start"><Icon name="agents" size={40} /><h2>Let agents work together</h2><p className="muted">Put agents on a board, connect them, and run them with one button. Each agent gives its answer to the next one.</p><Button icon="add" onClick={() => open({ kind: "workflow" })}>New workflow</Button>{dialogs}</div>
  </>;
  return (
    <div ref={whole} className="wf-board">
      <header className="wf-head" ref={menuRef} onKeyDown={(e) => { if (e.key === "Escape") setMenu(null); }}>
        <span className="wf-avatar big"><Icon name="workflows" size={22} /></span>
        <div className="wf-head-title">
          <div className="row">
            <div className="wf-menu-wrap">
              <button type="button" className="wf-picker" aria-haspopup="menu" aria-expanded={menu === "flow"} aria-label={`Workflow: ${flow.name}`} onClick={() => setMenu(menu === "flow" ? null : "flow")}><h1 className="ellipsis">{flow.name}</h1><Icon name="chevron" size={16} /></button>
              {menu === "flow" && <div className="menu wf-menu-left" role="menu">
                {flows.data.map((f) => <button key={f.id} role="menuitem" className={f.id === flow.id ? "selected" : ""} onClick={() => choose(f.id)}><Icon name="workflows" size={16} /><span className="ellipsis">{f.name}</span></button>)}
                <hr />
                <button role="menuitem" onClick={() => open({ kind: "workflow" })}><Icon name="add" size={16} />New workflow</button>
                <button role="menuitem" onClick={() => open({ kind: "rename" })}><Icon name="settings" size={16} />Rename this workflow</button>
                <button role="menuitem" disabled={!bots.length} onClick={() => open({ kind: "memory" })}><Icon name="gauge" size={16} />Memory of its agents…</button>
                <button role="menuitem" className="error-text" disabled={running} onClick={() => void removeFlow()}><Icon name="delete" size={16} />Delete this workflow</button>
              </div>}
            </div>
            {run && <span className={`wf-state ${run.status === "succeeded" ? "done" : run.status}`} title={`${run.started_by ? `Started by ${run.started_by}. ` : ""}${run.error ?? run.input}`}><i aria-hidden="true" />{running ? `Running · ${finished} of ${steps.length} finished` : `Last run: ${runLabel(run).toLowerCase()} ${heartbeatAge(run.finished_at ?? run.started_at)}`}</span>}
          </div>
          <p className="wf-counts small muted"><span>{bots.length} agent{bots.length === 1 ? "" : "s"}</span>{agents.length > bots.length && <span>{agents.length - bots.length} block{agents.length - bots.length === 1 ? "" : "s"}</span>}<span>{count("running")} running</span>{count("approval") > 0 && <span className="warning-text">{count("approval")} need{count("approval") === 1 ? "s" : ""} approval</span>}{count("retry") > 0 && <span className="warning-text">{count("retry")} will try again</span>}{count("failed") > 0 && <span className="error-text">{count("failed")} failed</span>}<span>{count("done")} done</span></p>
        </div>
        <span className="spacer" />
        {tabs}
        <span className="wf-gap" />
        {running ? <Button variant="outlined" icon="stop" onClick={() => void stopAll()}>Stop</Button> : <Button icon="play" disabled={!agents.length} onClick={() => open({ kind: "run", from: null })}>Run workflow</Button>}
        {/* an empty board has this button in its middle */}
        {agents.length > 0 && <Button variant="tonal" icon="add" onClick={() => open({ kind: "agent", after: null, at: null })}>Add block</Button>}
        <IconButton icon="list" label="Runs" onClick={() => open({ kind: "runs" })} />
        <div className="wf-menu-wrap">
          <button type="button" className="btn btn-outlined" aria-haspopup="menu" aria-expanded={menu === "view"} onClick={() => setMenu(menu === "view" ? null : "view")}>View <Icon name="chevron" size={16} /></button>
          {menu === "view" && <div className="menu" role="menu">
            <button role="menuitem" onClick={() => { setFolded(new Set()); setMenu(null); }}><Icon name="expand" size={16} />Open all cards</button>
            <button role="menuitem" onClick={() => { setFolded(new Set(agents.map((a) => a.id))); setMenu(null); }}><Icon name="collapse" size={16} />Fold all cards</button>
            <button role="menuitem" onClick={() => { setStrip(!strip); remember("lycosa-workflow-strip", strip ? "off" : null); setMenu(null); }}><Icon name="route" size={16} />{strip ? "Hide the flow below" : "Show the flow below"}</button>
          </div>}
        </div>
        {running && <div className="wf-progress" role="progressbar" aria-label="Run" aria-valuemin={0} aria-valuemax={steps.length} aria-valuenow={finished}><div style={{ width: `${(finished / Math.max(1, steps.length)) * 100}%` }} /></div>}
      </header>
      <div className={`wf-main ${selected ? "with-panel" : ""}`}>
        <div className="wf-left">
          {board.isPending ? <div className="fill-center"><Spinner /></div> : board.isError ? <p className="error-text page">Failed to load the agents: {friendly(board.error)}</p> : !agents.length ? (
            <div className="wf-start">
              <Icon name="agents" size={40} /><h2>Add the first agent</h2>
              <p className="muted">Start with one agent and add others after it, or begin with a ready team and change it.</p>
              {building ? <p className="row"><Spinner small />{building}</p> : <div className="row wrap center"><Button icon="add" onClick={() => open({ kind: "agent", after: null, at: null })}>Add block</Button><Button variant="outlined" icon="agents" onClick={() => void buildTeam(flow.id)}>Start with a software team ({SOFTWARE_TEAM.length} agents)</Button></div>}
              {!building && <p className="small muted">The agents of the team only write at first. Each gets a folder and tools in its own settings.</p>}
            </div>
          ) : (
            <Canvas boardKey={flow.id} focus={selected?.id ?? null} items={agents} boxes={boxes} active={new Set(agents.filter((a) => agentState(a, run).key === "running").map((a) => a.id))} tidied={agents.every((a) => !a.position)}
              onSelect={(id) => select(id)} onMove={move} onConnect={connect} onDisconnect={disconnect} onTidy={tidy} onAddAfter={(id, at, side) => open({ kind: "agent", after: id, at, side })}
              overlay={(toScreen, size) => {
                const box = actions && boxes.get(actions.id);
                if (!box) return null;
                const at = toScreen({ x: box.x + box.w, y: box.y + 40 });
                return (
                  <div className="menu wf-card-menu" role="menu" aria-label={`Actions for ${actions.name}`} data-over data-card-menu style={{ left: Math.max(8, Math.min(at.x - 236, size.w - 244)), top: Math.max(8, Math.min(at.y, size.h - 316)) }}>
                    <button role="menuitem" onClick={() => select(actions.id)}><Icon name={actions.block ? "settings" : "chat"} size={16} />{actions.block ? "Open" : "Open chat"}</button>
                    <button role="menuitem" disabled={running} onClick={() => open({ kind: "run", from: actions.id })}><Icon name="play" size={16} />Run from here</button>
                    <button role="menuitem" onClick={() => open({ kind: "agent", after: actions.id, at: null })}><Icon name="add" size={16} />{actions.block ? "Add the next card" : "Add sub-agent"}</button>
                    {!actions.block && <button role="menuitem" onClick={() => select(actions.id, "settings")}><Icon name="settings" size={16} />Settings</button>}
                    <hr />
                    <ColorPicker value={actions.color} onChange={(color) => void update(actions.id, { color })} />
                    <hr />
                    <button role="menuitem" className="error-text" disabled={sessionIsRunning(actions)} onClick={() => { setMenuFor(null); void remove(actions); }}><Icon name="delete" size={16} />{actions.block ? "Delete card" : "Delete agent"}</button>
                  </div>
                );
              }}>
              {({ box, target }) => agents.map((a) => {
                const common = {
                  agent: a, box: box(a.id), state: agentState(a, run), run, selected: a.id === selectedId, folded: folded.has(a.id), target: target === a.id,
                  onSelect: () => select(a.id), onFold: () => setFolded((old) => { const next = new Set(old); if (!next.delete(a.id)) next.add(a.id); return next; }),
                  onMenu: () => setMenuFor((id) => (id === a.id ? null : a.id)), onAddNext: (side?: Side) => open({ kind: "agent", after: a.id, at: null, side }), onAgain: () => void runAgain(a.id),
                };
                return a.block ? <BlockCard key={a.id} {...common} /> : <AgentCard key={a.id} {...common} next={nextOf(a.id)} computer={modelOn(a) ?? computerOf(a)} refresh={refresh} />;
              })}
            </Canvas>
          )}
          {strip && agents.length > 0 && <div className="wf-below">
            <section className="wf-box grow" aria-label="Dependencies and flow"><div className="row"><Icon name="route" size={16} /><h3>Dependencies & Flow</h3><span className="spacer" /><span className="wf-legend small muted"><i className="solid" /> answer given<i className="dashed" /> waits for the answer</span></div><FlowStrip agents={agents} run={run} selected={selectedId} onSelect={(id) => select(id)} /></section>
            <section className="wf-box wf-quick" aria-label="Quick actions"><h3>Quick Actions</h3>
              <button type="button" onClick={() => open({ kind: "agent", after: selectedId, at: null })}><Icon name="add" size={16} />{selected ? "Add sub-agent" : "Add agent"}</button>
              <button type="button" disabled={running || !selected} title={selected ? undefined : "Select an agent first"} onClick={() => open({ kind: "run", from: selectedId })}><Icon name="play" size={16} />Run from selected</button>
              <button type="button" disabled={!running && !count("running") && !count("approval")} onClick={() => void stopAll()}><Icon name="stop" size={16} />Stop all</button>
              <button type="button" onClick={() => setFolded(folded.size ? new Set() : new Set(agents.map((a) => a.id)))}><Icon name={folded.size ? "expand" : "collapse"} size={16} />{folded.size ? "Open all" : "Collapse all"}</button>
              <button type="button" disabled={!bots.length} title="Their models forget, and everything else stays" onClick={() => open({ kind: "clear" })}><Icon name="broom" size={16} />Clear memories…</button>
            </section>
          </div>}
        </div>
        {selected?.block && <BlockPanel key={selected.id} agent={selected} agents={agents} run={run} onClose={() => setSelectedId(null)} onSelect={(id) => select(id)} onAddNext={() => open({ kind: "agent", after: selected.id, at: null })} onAgain={() => void runAgain(selected.id)} onConnect={connect} onDisconnect={disconnect} onUpdate={(changes) => update(selected.id, changes)} onDelete={() => void remove(selected)} refresh={refresh} />}
        {selected && !selected.block && <AgentPanel agent={selected} agents={agents} limit={flow.token_limit ?? null} run={run} computer={computerOf(selected)} modelOn={modelOn(selected)} tab={tab} onTab={setTab} onClose={() => setSelectedId(null)} onSelect={(id) => select(id)} onAddNext={() => open({ kind: "agent", after: selected.id, at: null })} onAgain={() => void runAgain(selected.id)} onConnect={connect} onDisconnect={disconnect} onUpdate={(changes) => update(selected.id, changes)} onModel={() => open({ kind: "model", id: selected.id })} onSameModel={() => open({ kind: "copy", id: selected.id })} onCopyForAll={() => void copyForAll()} onDelete={() => void remove(selected)} refresh={refresh} />}
      </div>
      {dialogs}
    </div>
  );
}
