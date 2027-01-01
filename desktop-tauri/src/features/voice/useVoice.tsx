// The running talk, for the spider, the panel with its words and the settings.

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { friendly } from "../../api/errors";
import type { AgentEvent, Ask } from "../../api/types";
import { voiceApi, VOICE_EVENTS, VOICE_KEYS, type TalkState, type VoiceEvent } from "../../api/voice";
import { useListen } from "../../ipc/useListen";
import { useNav } from "../../state/nav";
import { useStandalone } from "../../state/standalone";
import { ASKS } from "../asks/useAsks";
import { KEYS, setVoice, useVoiceSettings } from "./settings";
import { useDeeds } from "./useDeeds";
import { useHere } from "./useHere";
import { useVoiceModels } from "./useModels";

export const CHAT = ["voice"];

interface Talk {
  /** "ended": nothing runs. */
  state: TalkState;
  /** Why the last talk ended, when not by the user. */
  why: string | null;
  session: string | null;
  /** What is said right now, not kept yet. */
  heard: string;
  said: string;
  /** What it does now. */
  tool: string | null;
}
const QUIET: Talk = { state: "ended", why: null, session: null, heard: "", said: "", tool: null };

interface Voice extends Talk {
  on: boolean;
  /** 0 to 1, how loud the microphone hears. Not a state: it would draw everything ten times a second. */
  level: { current: number };
  start: () => void;
  stop: () => void;
  hush: () => void;
  /** What a click on the spider does now. */
  click: () => void;
  shown: boolean;
  show: (on: boolean) => void;
  /** The account whose notice has to be read first; null: none waits. */
  notice: string | null;
  agree: () => void;
  refuse: () => void;
}
const VoiceContext = createContext<Voice | null>(null);

export function useVoice(): Voice {
  const value = useContext(VoiceContext);
  if (!value) throw new Error("useVoice outside VoiceProvider");
  return value;
}

/** The kept words of all talks, from the newest. */
export const useVoiceChat = (wanted: boolean) => useQuery({ queryKey: CHAT, queryFn: voiceApi.chat, enabled: wanted, retry: false });

const clock = () => new Date().toLocaleString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit", timeZoneName: "short" });

export function VoiceProvider({ asks, children }: { asks: Ask[]; children: ReactNode }) {
  const settings = useVoiceSettings();
  const nav = useNav();
  const queries = useQueryClient();
  const { info } = useStandalone();
  const models = useVoiceModels();
  const here = useHere();
  const { run, dialogs } = useDeeds();
  const [talk, setTalk] = useState<Talk>(QUIET);
  const [shown, show] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const level = useRef(0);
  const on = talk.state !== "ended";

  const begin = useCallback(async () => {
    const model = models.chosen;
    if (!model) return;
    show(true);
    setTalk({ ...QUIET, state: "connecting" });
    try {
      await voiceApi.start(
        { account_id: model.account.id, model: model.id, voice: settings.voice, manner: settings.manner, languages: settings.languages, asks: settings.asks, node_id: here.folder ? here.node?.id ?? null : null, workspace: here.folder ?? "", now: clock() },
        { microphone: settings.microphone, loudspeaker: settings.loudspeaker, headset: settings.headset },
      );
    } catch (e) { setTalk({ ...QUIET, why: friendly(e) }); }
  }, [models.chosen, settings, here.node, here.folder]);

  const start = useCallback(() => {
    if (on || models.loading) return;
    const model = models.chosen;
    if (!model) { nav.go("voice"); return; }
    if (!settings.read.includes(model.account.id)) { setNotice(model.account.id); return; }
    void begin();
  }, [on, models.loading, models.chosen, settings.read, begin, nav]);
  const stop = useCallback(() => void voiceApi.stop(), []);
  const hush = useCallback(() => void voiceApi.hush(), []);
  const click = () => (!on ? start() : talk.state === "speaking" ? hush() : stop());

  useListen<VoiceEvent>(VOICE_EVENTS, (e) => {
    switch (e.kind) {
      case "level": level.current = e.level; return;
      case "began":
        queries.setQueryData(CHAT, (old: object | undefined) => ({ voices: [], ...old, session_id: e.session_id }));
        setTalk((t) => ({ ...t, session: e.session_id }));
        return;
      case "words": setTalk((t) => (e.by_user ? { ...t, heard: e.text } : { ...t, said: e.text })); return;
      case "acts": setTalk((t) => ({ ...t, tool: e.tool })); return;
      case "kept":
        // the same words stand in the chat now
        void queries.invalidateQueries({ queryKey: ["agent", "events"] }).then(() => setTalk((t) => ({ ...t, heard: "", said: "" })));
        return;
      case "app":
        void run(e.name, e.arguments).then((answer) => voiceApi.answer(e.id, answer));
        return;
      case "state":
        if (e.state === "ended") level.current = 0;
        setTalk((t) => (e.state === "ended" ? { ...QUIET, session: t.session, why: e.why ?? null } : { ...t, state: e.state, why: null, tool: e.state === "working" ? t.tool : null }));
        void queries.invalidateQueries({ queryKey: ["agent", "events"] });
    }
  });

  // the keys work while another program is in front too
  useListen(VOICE_KEYS, () => (on ? stop() : start()));
  const keys = settings.keys && !!info ? KEYS : null;
  useEffect(() => {
    // the settings say it when another program has them
    void voiceApi.keys(keys).catch(() => {});
  }, [keys]);

  // a click on its question, here or on another device, is an answer too
  const asked = asks.find((a) => a.kind === "voice");
  const before = useRef<string | null>(null);
  const question = asked ? String(asked.event.payload["approval_id"]) : null;
  useEffect(() => {
    if (before.current && !question && talk.state === "asks") void voiceApi.clicked();
    before.current = question;
  }, [question, talk.state]);
  useEffect(() => { if (talk.state === "asks") void queries.invalidateQueries({ queryKey: ASKS }); }, [talk.state, queries]);

  const agree = useCallback(() => {
    if (notice) setVoice({ read: [...settings.read, notice] });
    setNotice(null);
    void begin();
  }, [notice, settings.read, begin]);
  const value: Voice = { ...talk, on, level, start, stop, hush, click, shown, show, notice, agree, refuse: () => setNotice(null) };
  return <VoiceContext.Provider value={value}>{children}{dialogs}</VoiceContext.Provider>;
}

/** Only the newest talk of the kept chat; the ones before it are in the settings. */
export function lastTalk(events: readonly AgentEvent[] | undefined): AgentEvent[] {
  const all = events ?? [];
  const from = all.findLastIndex((e) => e.kind === "talk");
  return all.slice(Math.max(0, from));
}
export const useLastTalk = (events: readonly AgentEvent[] | undefined) => useMemo(() => lastTalk(events), [events]);
