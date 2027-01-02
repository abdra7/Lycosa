// What is said in a talk, beside the spider: the words, what the assistant does, and its
// questions in full.

import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import type { AgentEvent } from "../../api/types";
import type { TalkState } from "../../api/voice";
import { Button, IconButton } from "../../components/ui";
import { useEnd } from "../../components/useEnd";
import type { useBar } from "../../state/bar";
import { useNav } from "../../state/nav";
import { useToast } from "../../state/toast";
import { useAgentTalk } from "../tasks/Activity";
import { doingNow } from "../tasks/steps";
import { useVoiceChat } from "./useModels";
import { useLastTalk, useVoice } from "./useVoice";
import { PRINCE } from "./settings";
import "../../styles/voice.css";

const SAYS: Record<TalkState, string> = {
  connecting: "Connecting", listening: "Listening", thinking: "Thinking", speaking: "Speaking", working: "Working", asks: "Waits for your yes", ended: "No talk now",
};

/** The events of the assistant's chat. */
export function useVoiceEvents(session: string | null) {
  const queries = useQueryClient();
  return useQuery({ queryKey: ["agent", "events", session], queryFn: () => api.agentEvents(session!, queries.getQueryData<AgentEvent[]>(["agent", "events", session])), enabled: !!session });
}

/** How loud the microphone hears, ten times a second and without drawing the panel again. */
export function Level({ level, on }: { level: { current: number }; on: boolean }) {
  const bar = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!on) return;
    const tick = setInterval(() => { if (bar.current) bar.current.style.transform = `scaleX(${Math.min(1, level.current * 1.6).toFixed(2)})`; }, 100);
    return () => clearInterval(tick);
  }, [on, level]);
  return <span className={`voice-level${on ? "" : " off"}`} aria-hidden="true"><i ref={bar} /></span>;
}

/** Beside the left bar at the bottom; with a hidden bar beside the spider that looks in. */
export function WordsPanel({ bar }: { bar: ReturnType<typeof useBar> }) {
  const voice = useVoice();
  if (!voice.shown) return null;
  const left = bar.state === "hidden" ? 44 : bar.state === "open" ? bar.width + 26 : 84;
  return <Panel left={left} />;
}

function Panel({ left }: { left: number }) {
  const voice = useVoice();
  const nav = useNav();
  const toast = useToast();
  const chat = useVoiceChat(!voice.session);
  const session = voice.session ?? chat.data?.session_id ?? null;
  const events = useVoiceEvents(session);
  const { refetch } = events;
  const talk = useLastTalk(events.data);
  const [acting, setActing] = useState(false);
  const act = async (what: () => Promise<unknown>) => {
    setActing(true);
    try { await what(); } catch (e) { toast.show(friendly(e), "error"); } finally { setActing(false); void refetch(); }
  };
  const status = voice.state === "asks" ? "awaiting_approval" : voice.state === "working" ? "running" : "idle";
  const rows = useAgentTalk({
    session: { agent: session ? { session_id: session, status } as never : null }, name: PRINCE, events: talk, disabled: acting, act,
    own: (e) => <p className="own-direction">{String(e.payload["text"])}</p>, said: (e) => <p className="own-direction">{String(e.payload["text"])}</p>,
  });
  const { log, end } = useEnd();
  useEffect(end, [end, rows.length, voice.heard, voice.said]);
  const now = voice.state === "working" && voice.tool ? doingNow(voice.tool) : SAYS[voice.state];
  return (
    <section className="voice-panel" style={{ left }} aria-label="Talk with Prince" data-talk={voice.state} onKeyDown={(e) => { if (e.key === "Escape") voice.show(false); }}>
      <header>
        <i className="voice-dot" aria-hidden="true" />
        <strong className="grow" role="status">{now}</strong>
        <Level level={voice.level} on={voice.state === "listening"} />
        <IconButton icon="settings" label="Settings of the voice assistant" onClick={() => nav.go("voice")} />
        <IconButton icon="close" label="Hide the words" onClick={() => voice.show(false)} />
      </header>
      <div className="voice-log" ref={log}>
        {rows.map((r) => <div key={r.key} className={`voice-line ${r.who}`}>{r.node}</div>)}
        {voice.heard && <div className="voice-line you"><p className="own-direction">{voice.heard}</p></div>}
        {voice.said && <div className="voice-line agent"><p className="own-direction">{voice.said}</p></div>}
        {(voice.why ?? voice.trouble) && <p className="voice-why" role="alert">{voice.why ?? voice.trouble}</p>}
        {!rows.length && !voice.heard && !voice.said && !voice.why && <p className="muted small">{voice.on ? "Say what you need, in your own words." : "Click the spider and say what you need."}</p>}
      </div>
      <footer>
        {voice.on ? <>
          {voice.state === "speaking" && <Button variant="outlined" onClick={voice.hush}>Interrupt</Button>}
          <Button variant="outlined" icon="stop" onClick={voice.stop}>End the talk</Button>
        </> : <Button icon="microphone" onClick={voice.start}>Talk</Button>}
      </footer>
    </section>
  );
}
