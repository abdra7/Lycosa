import { useEffect, useState, type ComponentProps, type ReactNode } from "react";

import { attachmentsOf, EMPTY, type Message } from "../../api/attachments";
import { botApi, type Bot, type BotChat } from "../../api/bots";
import { agentIsBusy, cliApi, sessionIsRunning, stopOf, usesTools, waitsFor, type CliSession } from "../../api/cli";
import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { heartbeatAge, localTime } from "../../api/format";
import { taskPrompt, type TaskInfo } from "../../api/types";
import { Icon } from "../../components/icons";
import { BoxHint } from "../../components/message/BoxHint";
import { unless } from "../../components/message/draft";
import { MessageBox } from "../../components/message/MessageBox";
import { OwnMessage, type Added } from "../../components/message/OwnMessage";
import { AttachButton, useReady } from "../../components/message/Pictures";
import { useReplace } from "../../components/message/stash";
import { useWait, WaitingList } from "../../components/message/WaitingList";
import { Button, IconButton, Spinner, useConfirm } from "../../components/ui";
import { useEnd } from "../../components/useEnd";
import { useToast } from "../../state/toast";
import { clearedRows } from "../commands/Memory";
import { useCommands } from "../commands/useCommands";
import { TaskList, useAnswers } from "../tasks/AgentAsks";
import { AgentAnswer, AgentEventRow, BackgroundCommands, useAgentEvents, useBackgroundCommands, useDecidedApprovals, useTurn, useUndoneCheckpoints, withThoughts } from "../tasks/AgentTimeline";
import { RunHere } from "../tasks/RunHere";
import { TaskAnswer } from "../tasks/TaskAnswer";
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
  const answers = useAnswers(events.data);
  const background = useBackgroundCommands(session, events.data);
  const [acting, setActing] = useState(false);
  const agentId = chat?.agent?.session_id;
  const waiting = chat?.agent?.status === "awaiting_approval";
  useTurn(session, events.data, refresh);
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
    ...withThoughts(agentId ? events.data : undefined).map((e) => ({ at: Date.parse(e.created_at), key: `e:${e.seq}`, node: e.kind === "user" ? <You key={`e:${e.seq}`} text={String(e.payload["text"])} pasted={attachmentsOf(e.payload)} at={e.created_at} /> : e.kind === "assistant" ? <Said key={`e:${e.seq}`} bot={bot}><AgentAnswer className="wf-text" event={e} /></Said> : (
      <AgentEventRow key={`e:${e.seq}`} event={e} session={agentId!} name={bot.name} decided={decided.has(String(e.payload["approval_id"]))} waiting={waiting} answers={answers} undone={undone.has(String(e.payload["checkpoint_id"]))} disabled={acting}
        onDecide={(approval, decision, extra) => void act(() => api.decideAgentApproval(agentId!, approval, decision, extra))}
        onAnswer={(question, text) => void act(() => api.answerAgentQuestion(agentId!, question, text))}
        onUndo={agentIsBusy(session) ? undefined : (checkpoint) => void act(() => api.rollbackAgentChange(agentId!, checkpoint))} />
    ) })),
    ...clearedRows(session),
  ].sort((a, b) => (a.at || 0) - (b.at || 0));
  const sent = sending.sent[open] ?? null;
  const last = session.tasks[session.tasks.length - 1];
  const saved = !!last && !last.finished_at && taskPrompt(last) === sent?.text; // it is in the list already
  const busy = sent !== null || sessionIsRunning(session);
  const stop = chat && stopOf(chat, sent !== null);
  const { log, end } = useEnd();
  useEffect(end, [end, open, sent]);
  const draft = sending.drafts[open] ?? EMPTY;
  const edit = useReplace(draft, (message) => sending.draft(open, message));
  const wait = useWait({ session_id: session.id }, refresh, (message) => sending.draft(open, unless(draft, message)));
  const submit = (message: Message, now: boolean) => {
    if (!busy) return void sending.send(bot, open, message);
    sending.draft(open, EMPTY);
    void wait(message, now);
  };
  const commands = useCommands({ session, save: (changes) => botApi.update(bot.id, changes), refresh, ofBot: true, place: { onNew: () => onOpen(NEW), clear: !!chat } });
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
        <TaskList key={open} events={agentId ? events.data : undefined} />
        <div className="wf-log" ref={log} role="log" aria-label={`Chat with ${bot.name}`} aria-live="polite">
          {loading && !sent ? <Spinner /> : !talk.length && !sent && (
            <div className="bots-hello">
              <span className="wf-avatar big"><Icon name={botIcon(bot)} size={24} /></span>
              <p><strong>{bot.name}</strong></p>
              <p className="muted">{bot.description || "Write your first message below."}</p>
            </div>
          )}
          <RunHere session={session} act={act}>{talk.map((t) => t.node)}</RunHere>
          {sent && !saved && <><You text={sent.text} pasted={sent.pasted} /><p className="wf-working"><Spinner small /> Working…</p></>}
          {!sent && chat?.agent?.status === "running" && <p className="wf-working"><Spinner small /> Working…</p>}
          {agentId && background.data && <BackgroundCommands commands={background.data} disabled={acting} onStop={(task) => void act(async () => { await api.stopAgentBackgroundCommand(agentId, task); await background.refetch(); })} />}
          <WaitingList list={chat?.waiting} who="the bot" refresh={refresh} onEdit={edit} className="wf-you" />
          {events.isError && <p className="error-text small">Could not load what the bot did: {friendly(events.error)}</p>}
        </div>
        {bot.stopped ? (
          <div className="bots-off" role="status"><p className="grow">This bot is off. It takes no messages until you start it.</p><Button icon="play" busy={starting} onClick={onStart}>Start</Button></div>
        ) : <Composer key={open} menu={commands.menu} place={chat?.id ?? bot.id} name={bot.name} value={draft} onChange={(message) => sending.draft(open, message)} busy={busy} locked={busy && !chat} steers={usesTools(session)} hint={waiting ? waitsFor(session) : busy ? "Write the next message…" : `Write to ${bot.name}…`} onSend={submit} />}
      </section>
      {element}
      {commands.windows}
    </div>
  );
}

/** `locked`: a new chat is being made, and nothing can wait for it yet. */
function Composer({ menu, place, name, value, onChange, busy, locked, steers, hint, onSend }: { menu: ComponentProps<typeof MessageBox>["menu"]; place?: string; name: string; value: Message; onChange: (message: Message) => void; busy: boolean; locked: boolean; steers: boolean; hint: string; onSend: (message: Message, now: boolean) => void }) {
  const message = useReady(place, value);
  const submit = (now: boolean) => { if (message && !locked) onSend(message, now); };
  return (
    <form className="wf-composer" onSubmit={(e) => { e.preventDefault(); submit(false); }}>
      <MessageBox place={place} menu={menu} aria-label={`Message to ${name}`} rows={2} value={value} disabled={locked} placeholder={hint} autoFocus onChange={onChange} onSend={submit} />
      <div className="row">
        <AttachButton value={value} onChange={onChange} disabled={locked} />
        <BoxHint busy={busy} steers={steers} />
        <button type="submit" className="wf-send" aria-label="Send" title="Send" disabled={locked || !message}>{busy && !message ? <Spinner small /> : <Icon name="send" size={18} />}</button>
      </div>
    </form>
  );
}

const You = ({ text, pasted, at }: { text: string; pasted: readonly Added[]; at?: string }) => <OwnMessage className="wf-you" text={text} pasted={pasted} title={at && localTime(at)} />;

const Said = ({ bot, children }: { bot: Bot; children: ReactNode }) => (
  <div className="wf-answer">
    <span className="wf-avatar"><Icon name={botIcon(bot)} size={16} /></span>
    <div className="grow">{children}</div>
  </div>
);

/** One question and its answer. */
const Turn = ({ bot, task }: { bot: Bot; task: TaskInfo }) => (
  <div className="wf-turn">
    <You text={taskPrompt(task)} pasted={attachmentsOf(task.payload)} at={task.queued_at} />
    <Said bot={bot}>
      {!["succeeded", "failed"].includes(task.status) && <p className="wf-working"><Spinner small /> Working…</p>}
      <TaskAnswer task={task} className="wf-text" />
    </Said>
  </div>
);
