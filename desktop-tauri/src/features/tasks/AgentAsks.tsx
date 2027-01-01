// What an agent says to its user beside its work: a question, and its task list (ADR-078).
import { useMemo, useState } from "react";

import type { AgentEvent } from "../../api/types";
import { Icon } from "../../components/icons";
import { Button } from "../../components/ui";
import { useInView } from "../../state/inView";

interface Option { answer: string; detail?: string }
interface Step { text: string; status: "open" | "working" | "done" }

/** The user's answers, by question. */
export function useAnswers(events: AgentEvent[] | undefined) {
  return useMemo(() => new Map((events ?? []).filter((e) => e.kind === "answer").map((e) => [String(e.payload["question_id"]), String(e.payload["answer"])])), [events]);
}

/** One question with its answers and a field for own words. Not an approval: it has
 * no shield, no "Yes", and what needs a yes still asks. */
export function Question({ p, answer, open, disabled, onAnswer }: { p: Record<string, unknown>; answer: string | undefined; open: boolean; disabled: boolean; onAnswer: (questionId: string, text: string) => void }) {
  const [own, setOwn] = useState("");
  const id = String(p["question_id"]);
  const options = (p["options"] as Option[] | undefined) ?? [];
  const asks = open && answer === undefined;
  const here = useInView(asks ? id : null);
  const title = asks ? "The agent asks you" : "The agent asked you";
  return <div ref={here} className={`cli-ask ${asks ? "open" : ""}`} role="group" aria-label={title}>
    <p className="cli-ask-title small"><Icon name="info" size={14} /> {title}</p>
    <p className="cli-ask-question">{String(p["question"])}</p>
    {asks && <>
      <div className="cli-ask-options">
        {options.map((o, i) => <button key={i} type="button" disabled={disabled} onClick={() => onAnswer(id, o.answer)}>{o.answer}{o.detail && <span>{o.detail}</span>}</button>)}
      </div>
      <form onSubmit={(e) => { e.preventDefault(); if (own.trim()) onAnswer(id, own.trim()); }}>
        <input aria-label="Your own answer" placeholder="Or write your own answer…" dir="auto" value={own} maxLength={2000} autoComplete="off" disabled={disabled} onChange={(e) => setOwn(e.target.value)} />
        <Button type="submit" variant="outlined" disabled={disabled || !own.trim()}>Send</Button>
      </form>
      <p className="small muted">This is only an answer. What needs your yes still asks you.</p>
    </>}
    {answer !== undefined ? <p className="cli-ask-answer"><Icon name="check" size={13} /><span>Your answer: <strong>{answer}</strong></span></p> : !asks && <p className="small muted">Not answered.</p>}
  </div>;
}

const WORDS: Record<Step["status"], string> = { done: "Done", working: "Working", open: "Open" };

/** The newest list of the agent. It stands above the timeline, so it doesn't scroll away. */
export function TaskList({ events }: { events: AgentEvent[] | undefined }) {
  const steps = useMemo(() => {
    const last = (events ?? []).filter((e) => e.kind === "plan").pop();
    return Array.isArray(last?.payload["steps"]) ? last.payload["steps"] as Step[] : [];
  }, [events]);
  const [chosen, setChosen] = useState<boolean | null>(null);
  if (!steps.length) return null;
  const done = steps.filter((s) => s.status === "done").length;
  const open = chosen ?? done < steps.length;
  const now = steps.find((s) => s.status === "working");
  return <section className="cli-tasks" aria-label="Tasks of the agent">
    <button type="button" className="cli-tasks-head" aria-expanded={open} title={open ? "Fold" : "Open"} onClick={() => setChosen(!open)}>
      <Icon name="list" size={13} /><strong>Tasks</strong><span className="ellipsis">· {done} of {steps.length} done{!open && now ? ` · ${now.text}` : ""}</span>
      <Icon name="chevron" size={13} className={open ? "cli-up" : undefined} />
    </button>
    {open && <ol>{steps.map((s, i) => <li key={i} className={s.status}>
      <i aria-hidden="true">{s.status === "done" ? <Icon name="check" size={13} /> : <b />}</i><span><span className="unseen">{WORDS[s.status]}: </span>{s.text}</span>
    </li>)}</ol>}
  </section>;
}
