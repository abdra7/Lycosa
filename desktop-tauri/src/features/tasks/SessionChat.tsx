import { Fragment, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { useIsMutating, useMutation, useQueryClient } from "@tanstack/react-query";

import { attachmentsOf, EMPTY, type Message } from "../../api/attachments";
import { api } from "../../api/client";
import { cliApi, sessionIsRunning, stopOf, usesTools, waitsFor, type CliSession } from "../../api/cli";
import { friendly, isUnreachable } from "../../api/errors";
import { displayPath, localTime, percent, shortTime, statusColor } from "../../api/format";
import { useNodes } from "../../api/queries";
import { taskPrompt, taskStopped } from "../../api/types";
import { Icon } from "../../components/icons";
import { BoxHint } from "../../components/message/BoxHint";
import { hasContent, unless } from "../../components/message/draft";
import { MessageBox } from "../../components/message/MessageBox";
import { OwnMessage } from "../../components/message/OwnMessage";
import { AttachButton, useReady } from "../../components/message/Pictures";
import { useReplace } from "../../components/message/stash";
import { useUnsent } from "../../components/message/unsent";
import { useWait, WaitingList } from "../../components/message/WaitingList";
import { StatusDot } from "../../components/ui";
import { useEnd } from "../../components/useEnd";
import { useToast } from "../../state/toast";
import { clearedRows } from "../commands/Memory";
import { ModelPicker } from "../commands/ModelPicker";
import { UsageRing } from "../commands/Usage";
import { useCommands } from "../commands/useCommands";
import { useAgentTalk, Working, type Row } from "./Activity";
import { TaskList } from "./AgentAsks";
import { AgentAnswer, BackgroundCommands, useAgentEvents, useBackgroundCommands, useTurn } from "./AgentTimeline";
import { nodeOf, useAnswerer } from "./answerer";
import { RunHere } from "./RunHere";
import { TaskOutcome } from "./TaskTranscript";

export const sendKey = (scope: string, session: string) => ["cli", scope, "send", session];

/** The open session: what was said in the middle, the box below it. */
export function SessionChat({ session, scope, sessionsKey, onSettings, onNew, onRestore }: {
  session: CliSession; scope: string; sessionsKey: (string | undefined)[]; onSettings: () => void; onNew: () => void; onRestore: () => void;
}) {
  const queries = useQueryClient();
  const toast = useToast();
  const [draft, setDraft] = useUnsent(session.id);
  const [submitted, setSubmitted] = useState<{ prompt: Message; at: string; previousTaskIds: string[] } | null>(null);
  const mutationKey = sendKey(scope, session.id);
  const pending = useIsMutating({ mutationKey }) > 0;
  const tools = usesTools(session);
  const here = useRef(true);
  useEffect(() => { here.current = true; return () => { here.current = false; }; }, []);
  const send = useMutation({
    mutationKey,
    mutationFn: async (prompt: Message) => tools
      ? { agent: await cliApi.sendToAgent(session.id, prompt) }
      : { task: await cliApi.send(session.id, prompt) },
    onSuccess: ({ task, agent }) => {
      queries.setQueryData<CliSession[]>(sessionsKey, (old) => old?.map((s) => s.id !== session.id ? s : agent ?? { ...s, tasks: [...s.tasks.filter((t) => t.id !== task!.id), task!] }));
      if (agent?.agent) void queries.invalidateQueries({ queryKey: ["agent", "events", agent.agent.session_id] });
      setSubmitted(null);
    },
    onError: (error, prompt) => {
      // A timeout can still leave a real task running. Keep that instruction
      // visible; for rejected requests, return it to the composer for editing.
      if (!isUnreachable(error)) { setDraft((now) => unless(now, prompt)); setSubmitted(null); }
      if (!here.current) toast.show(`${session.name}: ${friendly(error)}`, "error"); // another session is open now
    },
    onSettled: () => { void queries.invalidateQueries({ queryKey: sessionsKey }); void queries.invalidateQueries({ queryKey: ["tasks"] }); },
  });
  const agentId = session.agent?.session_id;
  const events = useAgentEvents(session);
  const onTurn = useCallback(() => queries.invalidateQueries({ queryKey: ["cli", scope, "sessions", session.workspace_id] }), [queries, scope, session.workspace_id]);
  useTurn(session, events.data, onTurn);
  const background = useBackgroundCommands(session, events.data);
  const waiting = session.agent?.status === "awaiting_approval";
  const [acting, setActing] = useState(false);
  const [fault, setFault] = useState<string | null>(null);
  const act = async (what: () => Promise<unknown>) => {
    setActing(true); setFault(null);
    try { await what(); } catch (e) { setFault(friendly(e)); } finally {
      setActing(false);
      void queries.invalidateQueries({ queryKey: sessionsKey });
      if (agentId) void queries.invalidateQueries({ queryKey: ["agent", "events", agentId] });
    }
  };
  const done = useAgentTalk({ session, name: session.name, events: events.data, disabled: acting, act,
    own: (e) => <OwnMessage className="talk-own" text={String(e.payload["text"])} pasted={attachmentsOf(e.payload)} />,
    said: (e) => <AgentAnswer className="cli-output" event={e} /> });
  // chat turns (tasks) and agent events, in the order they happened
  const rows: Row[] = [
    ...session.tasks.flatMap((t): Row[] => {
      const at = Date.parse(t.queued_at);
      const over = ["succeeded", "failed"].includes(t.status);
      return [
        { at, key: `t:${t.id}`, who: "you", node: <OwnMessage className="talk-own" text={taskPrompt(t)} pasted={attachmentsOf(t.payload)} /> },
        { at, key: `a:${t.id}`, who: "agent", name: answeredBy(t.result), state: over ? (t.status === "failed" && !taskStopped(t) ? "failed" : undefined) : "working", node: <>{!over && <Working since={t.queued_at} />}<TaskOutcome task={t} /></> },
      ];
    }),
    ...done,
    ...clearedRows(session).map((c): Row => ({ ...c, who: "note" })),
  ].map((row, i) => ({ row, i })).sort((a, b) => (a.row.at || 0) - (b.row.at || 0) || a.i - b.i).map(({ row }) => row);

  const running = pending || sessionIsRunning(session);
  const stop = stopOf(session, pending);
  const answerer = useAnswerer(session.settings);
  // A timed-out POST may have completed on the controller. Reconcile only a
  // newly discovered task, never an earlier turn containing the same prompt.
  const discovered = submitted && session.tasks.find((task) => !submitted.previousTaskIds.includes(task.id) && taskPrompt(task) === submitted.prompt.text);
  const { log, end } = useEnd();
  useEffect(end, [end, submitted]);
  const edit = useReplace(draft, setDraft);
  const wait = useWait({ session_id: session.id }, onTurn, (message) => setDraft((now) => unless(now, message)));
  const commands = useCommands({ session, save: (changes) => cliApi.updateSession(session.id, changes), refresh: onTurn, place: { onNew, clear: true } });
  const prompt = useReady(session.id, draft);
  const submit = (now: boolean) => {
    if (!prompt || session.archived) return;
    setDraft(EMPTY);
    if (running) return void wait(prompt, now);
    setSubmitted({ prompt, at: new Date().toISOString(), previousTaskIds: session.tasks.map((task) => task.id) });
    send.mutate(prompt);
  };
  const model = [answerer.name, answerer.detail].filter(Boolean).join(" · ");
  return <section className="talk" aria-label={session.name}>
    <TaskList key={agentId} events={agentId ? events.data : undefined} />
    <div className="talk-log" ref={log} role="log" aria-label={`Transcript for ${session.name}`} aria-live="polite">
      <div className="talk-lines">
        {!rows.length && !submitted && <div className="talk-empty"><h1>{session.name}</h1><p className="muted">{tools ? `Tell the agent what to do in ${displayPath(session.settings.agent.workspace ?? "the folder")}.` : `${answerer.name} answers here.`}</p></div>}
        <RunHere session={session} act={act}><Turns rows={rows} name={answerer.name} /></RunHere>
        {submitted && !discovered && <>
          <Turn who="you" at={submitted.at}><OwnMessage className="talk-own" text={submitted.prompt.text} pasted={submitted.prompt.pasted} /></Turn>
          {pending && <Turn who="agent" name={answerer.name} state="working"><Working since={submitted.at} /></Turn>}
        </>}
        {agentId && background.data && <BackgroundCommands commands={background.data} disabled={acting} onStop={(task) => void act(async () => { await api.stopAgentBackgroundCommand(agentId, task); await background.refetch(); })} />}
        {events.isError && <p className="error-text">Could not load the agent's timeline: {friendly(events.error)}</p>}
        {fault && <p className="error-text" role="alert">{fault}</p>}
        <WaitingList list={session.waiting} who={tools ? "the agent" : "the answer"} refresh={onTurn} onEdit={edit} className="talk-waits" />
        {send.isError && !discovered && <p className="error-text" role="alert">{friendly(send.error)}{isUnreachable(send.error) ? " — the task may still be running. This session will refresh when the controller reconnects." : ""}</p>}
      </div>
    </div>
    <div className="talk-foot">
      {session.archived ? <div className="talk-box talk-archived"><Icon name="archive" size={16} /><span className="grow">This session is archived.</span><button type="button" className="link-button" onClick={onRestore}>Restore it</button></div> : <form className="talk-box" onSubmit={(e) => { e.preventDefault(); submit(false); }}>
        <MessageBox place={session.id} menu={commands.menu} aria-label={`Command for ${session.name}`} rows={1} autoFocus placeholder={waiting ? waitsFor(session) : running ? "Write the next message…" : tools ? "Tell the agent what to do… / for commands" : `Message ${answerer.name}… / for commands`} value={draft} onChange={setDraft} onSend={submit} />
        <div className="talk-tools">
          <AttachButton value={draft} onChange={setDraft} />
          {running && hasContent(draft) ? <BoxHint busy steers={tools} /> : <span className="grow" />}
          <UsageRing chat={session} />
          <ModelPicker place={commands.model!} label={`Model of ${session.name}: ${model}`} disabled={running} more={{ label: "Mode, folder and the rest…", run: onSettings }}>{model}</ModelPicker>
          <button type="button" className="icon-btn" aria-label={`Settings for ${session.name}`} title="Model, mode and folder of this session" disabled={running} onClick={onSettings}><Icon name="settings" size={18} /></button>
          {stop && <button type="button" className="talk-send stop" aria-label={`Stop ${session.name}`} title="Stop" disabled={acting} onClick={() => void act(stop)}><Icon name="stop" size={17} /></button>}
          {(!stop || hasContent(draft)) && <button type="submit" className="talk-send" aria-label={`Send to ${session.name}`} title="Send" disabled={!prompt}><Icon name="send" size={18} /></button>}
        </div>
      </form>}
      <StatusLine session={session} />
    </div>
    {commands.windows}
  </section>;
}

/** The model that answered, and its computer. */
const answeredBy = (result: Record<string, unknown> | null | undefined) => result?.["model"] ? `${String(result["model"])}${result["node_name"] ? ` on ${String(result["node_name"])}` : ""}` : undefined;

type TurnState = Row["state"];
const DOTS = { working: "var(--link)", waiting: "var(--warning)", failed: "var(--error)" };

/** What belongs to one turn stands under one name: the steps, the answer and its card. */
function Turns({ rows, name }: { rows: readonly Row[]; name: string }) {
  const turns: Row[][] = [];
  for (const row of rows) {
    const last = turns[turns.length - 1];
    // an answer of a task has a model of its own, so it is a turn of its own
    if (row.who === "agent" && last?.[0]!.who === "agent" && !row.name) last.push(row); else turns.push([row]);
  }
  return <>{turns.map((t) => {
    const first = t[0]!;
    if (first.who === "note") return <Fragment key={first.key}>{first.node}</Fragment>;
    const state = t.map((r) => r.state).findLast(Boolean);
    return <Turn key={first.key} who={first.who} name={first.name ?? name} at={Number.isFinite(first.at) ? new Date(first.at).toISOString() : undefined} state={state}>{t.map((r) => <Fragment key={r.key}>{r.node}</Fragment>)}</Turn>;
  })}</>;
}

function Turn({ who, name, at, state, children }: { who: "you" | "agent"; name?: string; at?: string; state?: TurnState; children: ReactNode }) {
  return <article className="turn">
    <StatusDot color={who === "you" ? "var(--violet)" : state ? DOTS[state] : "var(--success-text)"} />
    <p className="turn-who"><strong><bdi>{who === "you" ? "You" : name}</bdi></strong>{at && <time dateTime={at} title={localTime(at)}>{shortTime(at)}</time>}</p>
    {children}
  </article>;
}

/** The computer that it works on, and how busy that is. */
function StatusLine({ session }: { session: CliSession }) {
  const nodes = useNodes();
  const node = nodeOf(session, nodes.data);
  const branch = session.agent?.worktree?.branch;
  return <p className="talk-status">
    {branch && <span><Icon name="branch" size={13} />{branch}</span>}
    {node && <><span><StatusDot color={statusColor(node.status)} />{node.name}{node.status !== "online" ? ` · ${node.status}` : ""}</span>
      <span className="spacer" />{node.metrics && <><span>CPU {percent(node.metrics["cpu_percent"])}</span><span>RAM {percent(node.metrics["ram_percent"])}</span></>}</>}
  </p>;
}
