import { useEffect, useRef, useState, type ReactNode } from "react";

import type { Bot, BotChat } from "../../api/bots";
import { agentIsBusy, cliApi, sessionIsRunning, stopOf, type CliSession } from "../../api/cli";
import { api } from "../../api/client";
import { credentialProblem, friendly } from "../../api/errors";
import { heartbeatAge, localTime } from "../../api/format";
import { taskOutput, taskPrompt, taskStopped, type TaskInfo } from "../../api/types";
import { Answer } from "../../components/Answer";
import { Icon } from "../../components/icons";
import { Button, IconButton, Spinner, useConfirm } from "../../components/ui";
import { useToast } from "../../state/toast";
import { CredentialAction } from "../llm/UpdateKey";
import { AgentEventRow, BackgroundCommands, useAgentEvents, useBackgroundCommands, useDecidedApprovals, useUndoneCheckpoints } from "../tasks/AgentTimeline";
import { asSession, botIcon } from "./look";
import { NEW } from "./text";
import type { Sending } from "./useSending";

/** The conversation, and the earlier ones beside it. */
export function BotChatTab({ bot, chats, chat, open, loading, sending, starting, onStart, onOpen, refresh }: {
  bot: Bot; chats: BotChat[]; chat: CliSession | null; open: string; loading: boolean; sending: Sending; starting: boolean;
  onStart: () => void; onOpen: (chat: string) => void; refresh: () => Promise<void>;
}) {
  const toast = useToast();
  const { confirm, element } = useConfirm();
  const session = chat ?? asSession(bot);
  const events = useAgentEvents(session);
  const decided = useDecidedApprovals(events.data);
  const undone = useUndoneCheckpoints(events.data);
  const background = useBackgroundCommands(session, events.data);
  const [acting, setActing] = useState(false);
  const agentId = chat?.agent?.session_id;
  const waiting = chat?.agent?.status === "awaiting_approval";
  // the timeline is asked every second and the page less often: when it shows an
  // end or a question, the page's state follows at once
  const latest = events.data?.[events.data.length - 1];
  const turned = !!latest && ["finish", "stopped", "error", "approval_requested"].includes(latest.kind) && chat?.agent?.status === "running" ? latest.seq : null;
  useEffect(() => { if (turned !== null) void refresh(); }, [turned, refresh]);
  const act = async (what: () => Promise<unknown>) => {
    setActing(true);
    try { await what(); } catch (e) { toast.show(friendly(e), "error"); } finally {
      setActing(false);
      void refresh();
      if (agentId) void events.refetch();
    }
  };
  // plain answers and what the bot did with tools, in the order it happened
  const talk = [
    ...session.tasks.map((t) => ({ at: Date.parse(t.queued_at), key: `t:${t.id}`, node: <Turn key={`t:${t.id}`} bot={bot} task={t} /> })),
    ...(agentId ? events.data ?? [] : []).map((e) => ({ at: Date.parse(e.created_at), key: `e:${e.seq}`, node: e.kind === "user" ? <You key={`e:${e.seq}`} text={String(e.payload["text"])} at={e.created_at} /> : e.kind === "assistant" ? <Said key={`e:${e.seq}`} bot={bot}><Answer className="wf-text" text={String(e.payload["text"])} /></Said> : (
      <AgentEventRow key={`e:${e.seq}`} event={e} decided={decided.has(String(e.payload["approval_id"]))} waiting={waiting} undone={undone.has(String(e.payload["checkpoint_id"]))} disabled={acting}
        onDecide={(approval, decision, extra) => void act(() => api.decideAgentApproval(agentId!, approval, decision, extra))}
        onUndo={agentIsBusy(session) ? undefined : (checkpoint) => void act(() => api.rollbackAgentChange(agentId!, checkpoint))} />
    ) })),
  ].sort((a, b) => (a.at || 0) - (b.at || 0));
  const sent = sending.sent[open] ?? null;
  const last = session.tasks[session.tasks.length - 1];
  const saved = !!last && !last.finished_at && taskPrompt(last) === sent; // it is in the list already
  const busy = sent !== null || sessionIsRunning(session);
  const stop = chat && stopOf(chat, sent !== null);
  const log = useRef<HTMLDivElement>(null);
  useEffect(() => { if (log.current) log.current.scrollTop = log.current.scrollHeight; }, [open, talk.length, last?.status, sent, chat?.agent?.status]);
  const remove = async () => {
    const sure = await confirm({ title: "Delete this chat?", message: `“${session.name}” and all that was said in it goes. This can't be undone.`, confirmLabel: "Delete chat", danger: true });
    if (sure) await act(async () => { await cliApi.deleteSession(session.id); onOpen(chats.find((c) => c.id !== session.id)?.id ?? NEW); });
  };

  return (
    <div className="bots-chat">
      <nav className="bots-chats" aria-label="Chats">
        <Button variant="outlined" icon="add" onClick={() => onOpen(NEW)}>New chat</Button>
        <ul>
          {chats.map((c) => (
            <li key={c.id}><button type="button" aria-current={c.id === open ? "true" : undefined} title={`${c.name} · ${localTime(c.used_at)}`} onClick={() => onOpen(c.id)}>
              <span className="ellipsis own-direction">{c.name}</span>
              <span className="small muted">{c.waiting ? "Waiting for you" : c.working ? "Working" : heartbeatAge(c.used_at)}</span>
            </button></li>
          ))}
        </ul>
      </nav>
      <section className="bots-talk" aria-label={open === NEW ? "New chat" : session.name}>
        <header>
          <h2 className="grow ellipsis own-direction" title={open === NEW ? undefined : session.name}>{open === NEW ? "New chat" : session.name}</h2>
          {stop && <Button variant="outlined" icon="stop" disabled={acting} aria-label="Stop this chat" onClick={() => void act(stop)}>Stop</Button>}
          {chat && <IconButton icon="delete" label="Delete this chat" disabled={busy || acting} onClick={() => void remove()} />}
        </header>
        <div className="wf-log" ref={log} role="log" aria-label={`Chat with ${bot.name}`} aria-live="polite">
          {loading && !sent ? <Spinner /> : !talk.length && !sent && (
            <div className="bots-hello">
              <span className="wf-avatar big"><Icon name={botIcon(bot)} size={24} /></span>
              <p><strong>{bot.name}</strong></p>
              <p className="muted">{bot.description || "Write your first message below."}</p>
            </div>
          )}
          {talk.map((t) => t.node)}
          {sent && !saved && <><You text={sent} /><p className="wf-working"><Spinner small /> Working…</p></>}
          {!sent && chat?.agent?.status === "running" && <p className="wf-working"><Spinner small /> Working…</p>}
          {agentId && background.data && <BackgroundCommands commands={background.data} disabled={acting} onStop={(task) => void act(async () => { await api.stopAgentBackgroundCommand(agentId, task); await background.refetch(); })} />}
          {events.isError && <p className="error-text small">Could not load what the bot did: {friendly(events.error)}</p>}
        </div>
        {bot.stopped ? (
          <div className="bots-off" role="status"><p className="grow">This bot is off. It takes no messages until you start it.</p><Button icon="play" busy={starting} onClick={onStart}>Start</Button></div>
        ) : <Composer key={open} name={bot.name} value={sending.drafts[open] ?? ""} onChange={(text) => sending.draft(open, text)} busy={busy} hint={waiting ? "Waiting for your approval…" : busy ? "Working…" : `Write to ${bot.name}…`} onSend={(text) => void sending.send(bot, open, text)} />}
      </section>
      {element}
    </div>
  );
}

function Composer({ name, value, onChange, busy, hint, onSend }: { name: string; value: string; onChange: (text: string) => void; busy: boolean; hint: string; onSend: (text: string) => void }) {
  const submit = () => { if (value.trim() && !busy) onSend(value.trim()); };
  return (
    <form className="wf-composer" onSubmit={(e) => { e.preventDefault(); submit(); }}>
      <textarea aria-label={`Message to ${name}`} rows={2} maxLength={10000} dir="auto" value={value} disabled={busy} placeholder={hint} autoFocus
        onChange={(e) => onChange(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); } }} />
      <div className="row">
        <span className="small muted grow">Shift + Enter for a new line.</span>
        <button type="submit" className="wf-send" aria-label="Send" title="Send" disabled={busy || !value.trim()}>{busy ? <Spinner small /> : <Icon name="send" size={18} />}</button>
      </div>
    </form>
  );
}

const You = ({ text, at }: { text: string; at?: string }) => <p className="wf-you" title={at && localTime(at)}>{text}</p>;

const Said = ({ bot, children }: { bot: Bot; children: ReactNode }) => (
  <div className="wf-answer">
    <span className="wf-avatar"><Icon name={botIcon(bot)} size={16} /></span>
    <div className="grow">{children}</div>
  </div>
);

/** One question and its answer. */
function Turn({ bot, task }: { bot: Bot; task: TaskInfo }) {
  const output = taskOutput(task);
  const problem = task.status === "failed" ? credentialProblem(task.result?.["account_id"], task.result?.["fix"]) : null;
  const model = task.result?.["model"];
  const node = task.result?.["node_name"];
  return (
    <div className="wf-turn">
      <You text={taskPrompt(task)} at={task.queued_at} />
      <Said bot={bot}>
        {!["succeeded", "failed"].includes(task.status) && <p className="wf-working"><Spinner small /> Working…</p>}
        {output !== null && <Answer className="wf-text" text={output} />}
        {task.error && <p className={taskStopped(task) ? "small muted" : "error-text wf-text"}>{task.error}</p>}
        {problem && <CredentialAction problem={problem} />}
        {!!model && <p className="small muted">{String(model)}{node ? ` on ${String(node)}` : ""}</p>}
      </Said>
    </div>
  );
}
