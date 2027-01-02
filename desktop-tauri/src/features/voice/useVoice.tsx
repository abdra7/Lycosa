// The running talk, for the spider, the panel with its words and the settings.

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { friendly } from "../../api/errors";
import type { AgentEvent, Ask } from "../../api/types";
import { voiceApi, VOICE_EVENTS, VOICE_KEYS, VOICE_WAKE, type TalkState, type VoiceEvent } from "../../api/voice";
import { useListen } from "../../ipc/useListen";
import { useNav } from "../../state/nav";
import { useStandalone } from "../../state/standalone";
import { useToast } from "../../state/toast";
import { ASKS } from "../asks/useAsks";
import { KEYS, setVoice, useVoiceSettings } from "./settings";
import { useDeeds } from "./useDeeds";
import { useHere } from "./useHere";
import { CHAT, useVoiceModels } from "./useModels";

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
  /** What went wrong in a talk that goes on. */
  trouble: string | null;
}
const QUIET: Talk = { state: "ended", why: null, session: null, heard: "", said: "", tool: null, trouble: null };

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

const clock = () => new Date().toLocaleString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric", hour: "2-digit", minute: "2-digit", timeZoneName: "short" });

export function VoiceProvider({ asks, children }: { asks: Ask[]; children: ReactNode }) {
  const settings = useVoiceSettings();
  const nav = useNav();
  const queries = useQueryClient();
  const { info } = useStandalone();
  const models = useVoiceModels();
  const here = useHere();
  const { run, dialogs } = useDeeds(here.computer);
  const [talk, setTalk] = useState<Talk>(QUIET);
  const [shown, show] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const level = useRef(0);
  const on = talk.state !== "ended";

  const begin = useCallback(async () => {
    const { way, ear, brain, reader } = models;
    const model = way === "live" ? models.chosen : brain;
    if (!model || !models.ready) return;
    show(true);
    setTalk({ ...QUIET, state: "connecting" });
    try {
      await voiceApi.start(
        {
          account_id: model.account.id, model: model.id, voice: settings.voice, manner: settings.manner, languages: settings.languages, asks: settings.asks, node_id: here.folder ? here.node?.id ?? null : null, workspace: here.folder ?? "", now: clock(),
          ...(way === "parts" && ear ? { parts: {
            ear: { account_id: ear.account.id, model: ear.id }, effort: settings.brain?.effort ?? null,
            reads: reader && { account_id: reader.account.id, model: reader.id, voice: models.voice },
          } } : {}),
        },
        { microphone: settings.microphone, loudspeaker: settings.loudspeaker, headset: settings.headset, reader: reader ? null : settings.reads?.voice ?? null },
      );
    } catch (e) { setTalk({ ...QUIET, why: friendly(e) }); }
  }, [models, settings, here.node, here.folder]);
  const unread = useCallback((also: string[] = []) => models.goesTo.find((a) => !settings.read.includes(a.id) && !also.includes(a.id))?.id ?? null, [models.goesTo, settings.read]);

  const start = useCallback(() => {
    if (on || models.loading) return;
    if (!models.ready) { nav.go("voice"); return; }
    const first = unread();
    if (first) { setNotice(first); return; }
    void begin();
  }, [on, models.loading, models.ready, unread, begin, nav]);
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
      case "words": setTalk((t) => (e.by_user ? { ...t, heard: e.text, trouble: null } : { ...t, said: e.text })); return;
      case "trouble": setTalk((t) => ({ ...t, trouble: e.text })); return;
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

  // while it talks it has the microphone for itself
  const wake = settings.wake && !on && info?.os === "windows";
  useListen(VOICE_WAKE, start);
  const { show: say } = useToast();
  useEffect(() => {
    void voiceApi.wake(wake).catch((e) => { if (wake) say(`It doesn't listen for "Hey Prince" now. ${friendly(e)}`, "error"); });
  }, [wake, say]);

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
    if (!notice) return;
    setVoice({ read: [...settings.read, notice] });
    const next = unread([notice]);
    setNotice(next);
    if (!next) void begin();
  }, [notice, settings.read, unread, begin]);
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
