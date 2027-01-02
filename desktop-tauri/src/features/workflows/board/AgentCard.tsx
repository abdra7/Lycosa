import type { ReactNode } from "react";

import { agentProblem, agentWorkflowApi, modelLabel, type AgentRun, type AgentState, type Side, type WorkflowAgent } from "../../../api/agentWorkflows";
import { EMPTY } from "../../../api/attachments";
import { sessionIsRunning, usesTools } from "../../../api/cli";
import { tokenCount, tokenDetails } from "../../../components/tokens";
import { Icon } from "../../../components/icons";
import { unless } from "../../../components/message/draft";
import { MessageBox } from "../../../components/message/MessageBox";
import { AttachButton, useReady } from "../../../components/message/Pictures";
import { LimitBar } from "../../commands/Memory";
import { useCommands } from "../../commands/useCommands";
import { useUnsent } from "../../../components/message/unsent";
import { useWait } from "../../../components/message/WaitingList";
import { Spinner } from "../../../components/ui";
import { blockNews, BLOCKS, blockSummary } from "./blocks";
import { colorStyle } from "./color";
import { CARD_W, type Box } from "./layout";
import { useAsk } from "./useBoard";

/** Says what the card is, not only by its color: a chat, a reader, a worker, a block. */
export const agentIcon = (agent: WorkflowAgent) => agent.block ? BLOCKS[agent.block.type].icon : ({ chat: "chat", plan: "view", agent: "terminal", autonomous: "sparkle" })[agent.settings.agent?.mode ?? "chat"];

export function StateChip({ state }: { state: AgentState }) {
  return <span className={`wf-state ${state.key}`}><i aria-hidden="true" />{state.label}</span>;
}

/** What every card has: its color, name, state and buttons. */
export interface CardProps {
  agent: WorkflowAgent;
  box: Box;
  state: AgentState;
  run: AgentRun | null;
  selected: boolean;
  folded: boolean;
  /** A line is being dragged over this card. */
  target: boolean;
  onSelect: () => void;
  onFold: () => void;
  onMenu: () => void;
  /** `side`: of an If block. */
  onAddNext: (side?: Side) => void;
  /** Run this card and the ones after it again, with the last run's text. */
  onAgain: () => void;
}

/** On a circle there is no room for words: a sign for what needs a look. */
const BADGE: Partial<Record<AgentState["key"], string>> = { done: "check", failed: "close", approval: "attention", retry: "clock", stopped: "stop" };

function CardShell({ agent, box, state, selected, folded, target, onSelect, onFold, onMenu, onAddNext, children }: CardProps & { children: ReactNode }) {
  // a mouse click on the header is handled by the board, which also drags it
  const byKeyboard = (act: () => void) => (e: React.MouseEvent) => { if (e.detail === 0) act(); };
  return (
    <article className={`wf-card ${agent.block ? "wf-block" : ""} ${folded ? "wf-circle" : ""} ${selected ? "selected" : ""} ${target ? "target" : ""} is-${state.key}`} aria-label={agent.name} data-card={agent.id} style={{ ...colorStyle(agent.color), left: box.x, top: box.y, width: box.w, height: box.h }} onContextMenu={(e) => { e.preventDefault(); onMenu(); }}>
      {folded ? <header data-drag={agent.id}>
        <button type="button" className="wf-disc" aria-expanded={false} aria-label={`Open the card of ${agent.name}`} title={`${agent.name}: ${state.label}. Click to open it`} onClick={byKeyboard(onFold)}>
          <Icon name={agentIcon(agent)} size={26} />
          {(BADGE[state.key] || state.key === "running") && <span className="wf-badge" aria-hidden="true">{BADGE[state.key] ? <Icon name={BADGE[state.key]!} size={22} /> : <i />}</span>}
        </button>
        <strong className="wf-name">{agent.name}</strong>
        <span className="wf-circle-state">{state.label}</span>
      </header> : <header data-drag={agent.id}>
        <span className="wf-avatar"><Icon name={agentIcon(agent)} size={18} /></span>
        <div className="wf-title">
          <button type="button" className="wf-name" title={agent.name} aria-pressed={selected} onClick={byKeyboard(onSelect)}>{agent.name}</button>
          <div className="wf-title-row"><StateChip state={state} />
            <span className="spacer" />
            <button type="button" className="wf-mini" data-still aria-expanded aria-label={`Fold the card of ${agent.name}`} title="Fold to a circle" onClick={onFold}><Icon name="collapse" size={15} /></button>
            <button type="button" className="wf-mini" data-still aria-haspopup="menu" aria-label={`Actions for ${agent.name}`} title="More" data-menu={agent.id} onClick={onMenu}><Icon name="more" size={16} /></button>
          </div>
        </div>
      </header>}
      {!folded && children}
      {agent.block?.type === "if"
        ? (["yes", "no"] as const).map((side) => <button key={side} type="button" className={`wf-port wf-port-${side}`} data-port={agent.id} data-side={side} title="Drag to another card to connect it. Click to add the next card." aria-label={`Add a card after ${agent.name}, when ${side === "yes" ? "Yes" : "No"}`} onClick={byKeyboard(() => onAddNext(side))}>{side === "yes" ? "Yes" : "No"}</button>)
        : <button type="button" className="wf-port" data-port={agent.id} title="Drag to another card to connect it. Click to add the next card." aria-label={`Add an agent after ${agent.name}`} onClick={byKeyboard(() => onAddNext())}><Icon name="add" size={20} /></button>}
    </article>
  );
}

const RunAgain = ({ onAgain }: { onAgain: () => void }) => <p className="wf-meta"><button type="button" className="link-button" title="This card and the ones after it, with the same text" onClick={onAgain}><Icon name="refresh" size={14} />Run again from here</button></p>;

/** A card that does something else than ask a model (ADR-062). */
export function BlockCard(props: CardProps) {
  const { agent, state, run, onAgain } = props;
  const block = agent.block!;
  const problem = agentProblem(agent, run);
  const said = problem?.text ?? blockSummary(block.config);
  return (
    <CardShell {...props}>
      <p className={`wf-purpose ${state.key === "failed" ? "error-text" : ""}`} title={said}>{said}</p>
      {problem?.again ? <RunAgain onAgain={onAgain} /> : <p className="wf-meta"><span className="wf-chip"><Icon name={block.type === "schedule" ? "clock" : "pulse"} size={13} /><span className="ellipsis">{blockNews(block)}</span></span></p>}
    </CardShell>
  );
}

export function AgentCard({ next, computer, refresh, ...props }: CardProps & {
  /** The cards after this one. */
  next: string[];
  computer: string | null;
  refresh: () => Promise<void>;
}) {
  const { agent, box, state, run, onAgain } = props;
  const [draft, setDraft] = useUnsent(agent.id);
  const { ask, pending } = useAsk(agent, refresh);
  const busy = pending || sessionIsRunning(agent);
  const tokens = agent.tokens;
  const problem = pending ? null : agentProblem(agent, run);
  const done = run ? next.filter((id) => run.steps[id]?.status === "succeeded").length : 0;
  const counted = !!run && next.some((id) => run.steps[id]);
  const wait = useWait({ session_id: agent.id }, refresh, (message) => setDraft((now) => unless(now, message)));
  const commands = useCommands({ session: agent, save: (changes) => agentWorkflowApi.updateAgent(agent.id, changes), refresh, inWorkflow: true, place: { clear: true } });
  const prompt = useReady(agent.id, draft);
  const submit = (now: boolean) => {
    if (!prompt) return;
    setDraft(EMPTY);
    if (busy) return void wait(prompt, now);
    ask(prompt).catch(() => setDraft((now) => unless(now, prompt)));
  };
  return (
    <CardShell {...props} state={pending && state.key !== "approval" ? { key: "running", label: "Running" } : state}>
      {problem ? <p className={`wf-purpose ${state.key === "failed" ? "error-text" : ""}`} title={problem.text}>{problem.text}</p> : <p className={`wf-purpose ${agent.purpose ? "" : "muted"}`} title={agent.purpose ?? undefined}>{agent.purpose ?? "No job yet. Open the agent to give it one."}</p>}
      {problem?.again ? <RunAgain onAgain={onAgain} /> : <p className="wf-meta">
        <span className="wf-chip" title={`${modelLabel(agent.settings)}${computer ? ` on ${computer}` : ""}`}><Icon name={usesTools(agent) ? "folder" : "memory"} size={13} /><span className="ellipsis">{modelLabel(agent.settings)}{computer ? ` · ${computer}` : ""}</span></span>
        {next.length > 0 && <span className="wf-chip short" title={counted ? `${done} of ${next.length} sub-agents finished in the last run` : `${next.length} agents work after this one`}><Icon name="agents" size={13} />{counted ? `${done}/${next.length}` : next.length}</span>}
        {tokens && tokens.total > 0 && !agent.memory?.limit && <span className="wf-chip short" title={tokenDetails(tokens)}>{tokenCount(tokens.total, tokens.estimated)} tok</span>}
      </p>}
      <LimitBar memory={agent.memory} />
      <form className="wf-prompt" onSubmit={(e) => { e.preventDefault(); submit(false); }}>
        <MessageBox place={agent.id} menu={commands.menu} rows={1} aria-label={`Prompt for ${agent.name}`} placeholder={state.key === "approval" ? "Waiting for your approval…" : busy ? "Next message…" : box.w > CARD_W ? "Enter prompt for this agent…" : "Enter prompt…"} value={draft} onChange={setDraft} onSend={submit} />
        <AttachButton value={draft} onChange={setDraft} size={15} />
        <button type="submit" aria-label={`Send to ${agent.name}`} disabled={!prompt}>{busy && !prompt ? <Spinner small /> : <Icon name="send" size={16} />}</button>
      </form>
      {commands.windows}
    </CardShell>
  );
}
