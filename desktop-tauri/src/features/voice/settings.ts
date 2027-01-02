// What the user chose for the voice assistant, kept on this computer.

import { useSyncExternalStore } from "react";

import type { Effort } from "../../api/types";
import type { Asks } from "../../api/voice";

/** One model for everything, or an ear, a model and a voice on their own (ADR-099). */
/** Its two names, as the owner gave them. */
export const PRINCE = "Prince · الأمير";

export type Way = "live" | "parts";

export interface VoiceSettings {
  /** Null: the first account with a voice model, and its best one. */
  account: string | null;
  model: string | null;
  voice: string;
  /** Null: one model, when there is one. */
  way: Way | null;
  ear: { account: string; model: string } | null;
  brain: { account: string; model: string; effort: Effort | null } | null;
  /** No account: a voice of this computer, and without its id the one that fits the words. */
  reads: { account: string | null; model: string; voice: string | null } | null;
  /** How it speaks, in the user's own words. Empty until he writes something. */
  manner: string;
  languages: string[];
  asks: Asks;
  /** Null: the first folder that is allowed on this computer. */
  folder: string | null;
  microphone: string | null;
  loudspeaker: string | null;
  headset: boolean;
  keys: boolean;
  /** "Hey Prince" starts a talk. */
  wake: boolean;
  /** Accounts for which the user read what their provider does with a talk. */
  read: string[];
}

export const KEYS = "Ctrl+Shift+Space";
const KEY = "lycosa_voice";
/** The languages that this computer is set to. */
const own = () => {
  const all = [...new Set((navigator.languages ?? []).filter((l) => /^[a-zA-Z]{2,3}(-[a-zA-Z0-9]{2,8}){0,2}$/.test(l)))];
  // "en" says nothing that "en-US" doesn't
  return all.filter((l) => l.includes("-") || !all.some((x) => x.startsWith(`${l}-`))).slice(0, 4);
};
const START = (): VoiceSettings => ({ account: null, model: null, voice: "Kore", way: null, ear: null, brain: null, reads: null, manner: "", languages: own(), asks: "risky", folder: null, microphone: null, loudspeaker: null, headset: false, keys: true, wake: false, read: [] });

let now: VoiceSettings | null = null;
const watching = new Set<() => void>();

function load(): VoiceSettings {
  try { return { ...START(), ...(JSON.parse(localStorage.getItem(KEY) ?? "{}") as Partial<VoiceSettings>) }; } catch { return START(); }
}
const settings = () => (now ??= load());

export function setVoice(changes: Partial<VoiceSettings>) {
  now = { ...settings(), ...changes };
  try { localStorage.setItem(KEY, JSON.stringify(now)); } catch { /* only the memory of it is lost */ }
  watching.forEach((tell) => tell());
}
/** For tests: as after a start of the app. */
export const forgetVoice = () => { now = null; };

export function useVoiceSettings(): VoiceSettings {
  return useSyncExternalStore((tell) => { watching.add(tell); return () => watching.delete(tell); }, settings);
}

/** "Arabic (Saudi Arabia)" for ar-SA, in English as the whole app. */
export function languageName(tag: string): string {
  try { return new Intl.DisplayNames(["en"], { type: "language" }).of(tag) ?? tag; } catch { return tag; }
}
