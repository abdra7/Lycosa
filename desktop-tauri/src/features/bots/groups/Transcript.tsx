import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import type { GroupMessage, GroupPage } from "../../../api/botGroups";
import { api } from "../../../api/client";
import { friendly } from "../../../api/errors";
import { localTime } from "../../../api/format";
import { Answer, type Person } from "../../../components/Answer";
import { Icon } from "../../../components/icons";
import { Button, Spinner } from "../../../components/ui";
import { useAnswers } from "../../tasks/AgentAsks";
import { AgentEventRow, useDecidedApprovals, useUndoneCheckpoints } from "../../tasks/AgentTimeline";
import { colorStyle } from "../../workflows/board/color";
import { botIcon } from "../look";
import { pieces } from "./mentions";
import { nameStyle } from "./nameColor";
import { PlanCard } from "./PlanCard";
import { QuestionCard } from "./QuestionCard";
import { didLine, shortTime } from "./words";

type Act = (what: () => Promise<unknown>) => Promise<boolean>;

/** The shared chat: what the user and the bots said, and the question that is open. */
export function Transcript({ page, works, acting, act, onOlder }: { page: GroupPage; works: boolean; acting: boolean; act: Act; onOlder: () => Promise<void> }) {
  const { group, messages, question, older } = page;
  const log = useRef<HTMLDivElement>(null);
  const [loading, setLoading] = useState(false);
  // stay at the end while the user is there; who reads further up isn't pulled away
  const atEnd = useRef(true);
  const last = messages[messages.length - 1];
  const working = question ? null : group.members.find((m) => m.state === "working") ?? null;
  useLayoutEffect(() => {
    if (log.current && (atEnd.current || last?.kind === "user")) log.current.scrollTop = log.current.scrollHeight;
  }, [last?.message_id, last?.kind, question?.event.seq, working?.bot_id]);
  const inside = useRef<HTMLDivElement>(null);
  useEffect(() => { // a card that grows, such as a "No" with a reason, stays in view
    if (!inside.current || typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver(() => { if (log.current && atEnd.current) log.current.scrollTop = log.current.scrollHeight; });
    watch.observe(inside.current);
    return () => watch.disconnect();
  }, []);
  const asker = question && group.members.find((m) => m.bot_id === question.bot_id);
  // the same list as long as the bots are the same, so that no answer is drawn again
  const looks = JSON.stringify(group.members.map((m) => [m.bot_id, m.name, m.color]));
  const people = useMemo<Person[]>(() => (JSON.parse(looks) as [string, string, string | null][]).map(([bot_id, name, color]) => ({ bot_id, name, style: nameStyle(color) })), [looks]);
  const more = group.members.some((m) => m.state === "next");
  const before = async () => {
    const height = log.current?.scrollHeight ?? 0;
    setLoading(true);
    await onOlder();
    setLoading(false);
    requestAnimationFrame(() => { if (log.current) log.current.scrollTop += log.current.scrollHeight - height; });
  };
  return (
    <div className="group-log" ref={log} role="log" aria-label={`Chat of ${group.name}`} aria-live="polite" tabIndex={0} onScroll={(e) => { const el = e.currentTarget; atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60; }}>
      <div className="group-lines" ref={inside}>
      {older && <Button variant="text" className="group-older" busy={loading} onClick={() => void before()}>Show earlier messages</Button>}
      {!messages.length && <p className="group-hello muted">All bots here read what you write. Name one with @ to ask only that one.</p>}
      {messages.map((m) => <Line key={m.message_id} group={group.id} message={m} people={people} works={works} act={act} acting={acting} />)}
      {asker && (
        <Row bot={asker} at={question.event.created_at}>
          <QuestionCard key={question.event.seq} question={question} name={asker.name} disabled={acting} act={act} />
          <p className="small muted">In a group a bot asks every time.{more ? " The next bot waits for your answer." : ""}</p>
        </Row>
      )}
      {working && <div className="group-line" style={colorStyle(working.color)}><span className="wf-avatar"><Icon name={botIcon(working)} size={18} /></span><p className="wf-working"><Spinner small /> <bdi>{working.name}</bdi> is working…</p></div>}
      </div>
    </div>
  );
}

function Row({ bot, at, children }: { bot: Pick<GroupMessage, "name" | "icon" | "color">; at: string; children: React.ReactNode }) {
  return (
    <div className="group-line" style={colorStyle(bot.color)}>
      <span className="wf-avatar"><Icon name={botIcon(bot)} size={18} /></span>
      <div className="grow">
        <p className="group-who"><strong style={nameStyle(bot.color)}><bdi>{bot.name}</bdi></strong> <time dateTime={at} title={localTime(at)}>{shortTime(at)}</time></p>
        {children}
      </div>
    </div>
  );
}

function Line({ group, message: m, people, works, acting, act }: { group: string; message: GroupMessage; people: Person[]; works: boolean; acting: boolean; act: Act }) {
  const [open, setOpen] = useState(false);
  if (m.kind === "note") return <p className="group-note small muted"><Icon name={m.bot_id ? "warning" : "info"} size={14} /><span className="own-direction">{m.text}</span></p>;
  if (m.kind === "user") {
    return (
      <div className="group-line">
        <span className="wf-avatar group-you"><Icon name="person" size={18} /></span>
        <div className="grow">
          <p className="group-who"><strong>You</strong> <time dateTime={m.created_at} title={localTime(m.created_at)}>{shortTime(m.created_at)}</time></p>
          <p className="group-text">{pieces(m.text, people).map((p, i) => (p.bot ? <bdi key={i} className="group-name" style={people.find((b) => b.bot_id === p.bot)!.style}>{p.text}</bdi> : p.text))}</p>
        </div>
      </div>
    );
  }
  const did = didLine(m.did);
  return (
    <Row bot={m} at={m.created_at}>
      <Answer className="group-text" text={m.text} people={people} />
      {m.plan && <PlanCard group={group} plan={m.plan} disabled={acting} act={act} />}
      {(did || (m.steps && m.did)) && <p className="group-did small muted">{did && <><Icon name={did.icon} size={16} /> {did.text}</>}{m.steps && <button type="button" className="group-show" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Hide what it did" : "Show what it did"}</button>}</p>}
      {open && m.steps && <Steps steps={m.steps} name={m.name ?? ""} works={works} acting={acting} act={act} />}
    </Row>
  );
}

/** Today's timeline of the bot's own chat, cut to this answer. It is asked for only now. */
function Steps({ steps, name, works, acting, act }: { steps: NonNullable<GroupMessage["steps"]>; name: string; works: boolean; acting: boolean; act: Act }) {
  const id = steps.session_id;
  const events = useQuery({ queryKey: ["agent", "events", id], queryFn: () => api.agentEvents(id, []), staleTime: 5_000 });
  const decided = useDecidedApprovals(events.data);
  const undone = useUndoneCheckpoints(events.data);
  const answers = useAnswers(events.data);
  if (events.isPending) return <Spinner small />;
  if (events.isError) return <p className="small muted">These steps aren't kept any more: {friendly(events.error)}</p>;
  const mine = events.data.filter((e) => e.seq > steps.after && e.seq <= steps.until && e.kind !== "user");
  const said = mine.filter((e) => e.kind === "assistant");
  return (
    <div className="group-steps" role="group" aria-label={`What ${name} did`}>
      {mine.filter((e) => e !== said[said.length - 1]).map((e) => (
        <AgentEventRow key={e.seq} event={e} session={id} name={name} decided={decided.has(String(e.payload["approval_id"]))} waiting={false} answers={answers} undone={undone.has(String(e.payload["checkpoint_id"]))} disabled={acting}
          onDecide={() => {}} onAnswer={() => {}} onUndo={works ? undefined : (checkpoint) => void act(async () => { await api.rollbackAgentChange(id, checkpoint); await events.refetch(); })} />
      ))}
    </div>
  );
}
