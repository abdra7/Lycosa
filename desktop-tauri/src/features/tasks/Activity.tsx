// What an agent does, in one line: what it does now and for how long, and afterwards the sum of
// it. A click opens the steps, a click on a step what it did. Every chat with an agent uses it.

import { useEffect, useMemo, useState, type ReactNode } from "react";

import { api } from "../../api/client";
import { agentIsBusy, type CliSession } from "../../api/cli";
import type { AgentEvent } from "../../api/types";
import { Icon } from "../../components/icons";
import { Button } from "../../components/ui";
import { useAnswers } from "./AgentAsks";
import { AgentEventRow, decidedIn, undoneIn, withThoughts, type Decide } from "./AgentTimeline";
import { picturesOf, SmallPictures } from "./Pictures";
import { duration, partsOf, sinceOf, stepsOf, sumOf, type Step } from "./steps";
import "../../styles/activity.css";

/** What the rows need to show an event, and to do something with it. */
interface Around {
  session: string;
  /** The agent's name, beside its mouse. */
  name: string;
  undone: ReadonlySet<string>;
  disabled: boolean;
  onUndo?: (checkpoint: string) => void;
}
const NO_ANSWERS = new Map<string, string>();
const nothing = () => {};

/** Seconds of the clock, while somebody looks at it. */
function useClock(on: boolean) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!on) return;
    const tick = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(tick);
  }, [on]);
  return now;
}

const Dots = () => <span className="steps-dots" aria-hidden="true"><i /><i /><i /></span>;
/** Not read out: a screen reader would say it every second. */
const Time = ({ seconds }: { seconds: number }) => <span className="steps-time" aria-hidden="true">{duration(seconds)}</span>;

/** The agent works, and there is nothing yet that it did. Or it waits for the user. */
export function Working({ since, label = "Working", waits }: { since?: string | null; label?: string; waits?: boolean }) {
  const now = useClock(!!since);
  return <p className="steps-line is-live" role="status">{!waits && <Dots />}<span>{label}</span>{since && <Time seconds={Math.max(0, now - Date.parse(since) / 1000)} />}</p>;
}

/** The one line. Without `onToggle` it has nothing to open. */
export function StepsHead({ text, failed = 0, live, seconds, open, onToggle, children }: { text: string; failed?: number; live?: boolean; seconds?: number | null; open: boolean; onToggle: () => void; /** At the right: small pictures. */ children?: ReactNode }) {
  return <div className={`steps-head${live ? " is-live" : ""}`}>
    <button type="button" className="steps-line" aria-expanded={open} onClick={onToggle}>
      {live && <Dots />}<span className="ellipsis">{text}</span>{failed > 0 && <span className="error-text">· {failed} failed</span>}
      {live && seconds != null && <Time seconds={seconds} />}<Icon name="chevron" size={14} className="steps-chevron" />
    </button>
    {children}
  </div>;
}

/** The steps in their box. */
export function StepList({ events, from, live = false, ...around }: { events: readonly AgentEvent[]; from: number; live?: boolean } & Around) {
  const steps = useMemo(() => stepsOf(events, from, live), [events, from, live]);
  return <ul className="steps-box">{steps.map((s) => <StepRow key={s.key} step={s} {...around} />)}</ul>;
}

/** What happened in one step, as it was written down. */
const StepEvent = ({ event, session, name, undone, disabled, onUndo }: { event: AgentEvent } & Around) => <AgentEventRow event={event} session={session} name={name} decided waiting={false} answers={NO_ANSWERS} disabled={disabled} undone={undone.has(String(event.payload["checkpoint_id"]))} onDecide={nothing} onAnswer={nothing} onUndo={onUndo} />;

function StepRow({ step, ...around }: { step: Step } & Around) {
  const { onUndo, undone } = around;
  const [open, setOpen] = useState(false);
  const running = step.state === "running";
  const call = step.events.find((e) => e.kind === "tool_call");
  const now = useClock(running);
  const seconds = running && call ? now - Date.parse(call.created_at) / 1000 : step.seconds;
  // one change is taken back in its row; of several, each one where it stands
  const one = step.checkpoint;
  const inside = <div className="steps-inside">{step.events.filter((e) => !call || e.kind !== "approval_requested").map((e) => <StepEvent key={e.seq} event={e} {...around} onUndo={one ? undefined : onUndo} />)}</div>;
  if (!step.title) return <li className="steps-note">{inside}</li>;
  return <li className={`is-${step.state}`}>
    <div className="steps-row">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}><Icon name={step.state === "failed" ? "warning" : step.icon} size={16} /><span className="ellipsis" title={step.title}>{step.title}</span><Icon name="chevron" size={14} className="steps-chevron" /></button>
      {one && (undone.has(one) ? <span className="small muted">Undone</span> : onUndo && step.state === "done" && <Button variant="text" disabled={around.disabled} onClick={() => onUndo(one)}>Undo</Button>)}
      {seconds != null && <Time seconds={Math.max(0, seconds)} />}
    </div>
    {open && inside}
  </li>;
}

function Activity({ events, from, live, ...around }: { events: readonly AgentEvent[]; from: number; live: boolean } & Around) {
  const [open, setOpen] = useState(false);
  const now = useClock(live);
  const sum = useMemo(() => sumOf(events, from), [events, from]);
  const last = useMemo(() => (live ? stepsOf(events, from, true).findLast((s) => s.state === "running") : undefined), [events, from, live]);
  if (!sum.text && !live) return <>{events.map((e) => <StepEvent key={e.seq} event={e} {...around} />)}</>; // only notes: nothing to open
  return <div className="steps">
    <StepsHead text={live ? last?.title ?? "Working" : sum.text} failed={sum.failed} live={live} seconds={live ? sinceOf(events, from, now) : null} open={open} onToggle={() => setOpen(!open)}>
      {picturesOf(events).length > 0 && <SmallPictures session={around.session} events={events} name={around.name} />}
    </StepsHead>
    {open && <StepList events={events} from={from} live={live} {...around} />}
  </div>;
}

/** One thing in a chat. */
export interface Row { at: number; key: string; who: "you" | "agent" | "note"; /** Of an agent's row: what it says about the whole turn. */ state?: "working" | "waiting" | "failed"; /** Who says it, when it isn't the model of the chat. */ name?: string; node: ReactNode }

/** A chat's agent as rows, for the page to put its plain answers between. `own` and `said` draw
 * what the user and the agent said, each page in its way. */
export function useAgentTalk({ session, name, events, disabled, act, own, said }: {
  session: Pick<CliSession, "agent">; name: string; events: AgentEvent[] | undefined; disabled: boolean;
  act: (what: () => Promise<unknown>) => unknown;
  own: (event: AgentEvent) => ReactNode;
  said: (event: AgentEvent) => ReactNode;
}): Row[] {
  const answers = useAnswers(events);
  const { parts, undone } = useMemo(() => ({ parts: partsOf(withThoughts(events), decidedIn(events)), undone: undoneIn(events) }), [events]);
  const id = session.agent?.session_id;
  if (!id) return [];
  const status = session.agent!.status;
  const busy = agentIsBusy(session);
  const around: Around = { session: id, name, undone, disabled, onUndo: busy ? undefined : (checkpoint) => void act(() => api.rollbackAgentChange(id, checkpoint)) };
  const decide: Decide = (approval, decision, extra) => void act(() => api.decideAgentApproval(id, approval, decision, extra));
  const rows = parts.map((p, i): Row => {
    if (p.kind === "steps") {
      const live = status === "running" && i === parts.length - 1;
      return { at: Date.parse(p.events[0]!.created_at), key: `s:${p.events[0]!.seq}`, who: "agent", state: live ? "working" : undefined, node: <Activity events={p.events} from={p.from} live={live} {...around} /> };
    }
    const e = p.event;
    const row = { at: Date.parse(e.created_at), key: `e:${e.seq}` };
    if (e.kind === "user") return { ...row, who: "you", node: own(e) };
    if (e.kind === "assistant") return { ...row, who: "agent", node: said(e) };
    const asks = status === "awaiting_approval" && i === parts.length - 1 && ["approval_requested", "question"].includes(e.kind);
    return { ...row, who: "agent", state: asks ? "waiting" : e.kind === "error" ? "failed" : undefined, node: <>
      <AgentEventRow event={e} session={id} name={name} decided={false} waiting={status === "awaiting_approval"} answers={answers} undone={false} disabled={disabled} onDecide={decide} onAnswer={(question, text) => void act(() => api.answerAgentQuestion(id, question, text))} />
      {asks && <Working waits label="Waits for you" since={e.created_at} />}
    </> };
  });
  // it thinks about its next step, and that isn't in the timeline yet
  const end = parts[parts.length - 1];
  if (status === "running" && end?.kind !== "steps") rows.push({ at: Infinity, key: "working", who: "agent", state: "working", node: <Working since={end?.event.created_at} /> });
  return rows;
}
