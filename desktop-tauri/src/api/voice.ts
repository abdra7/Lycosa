// The voice assistant (ADR-095). The line to the model, the microphone and the loudspeaker are
// in Rust (src-tauri/src/voice); the page starts and ends a talk and shows it.

import { transport } from "../ipc/transport";
import { send } from "./send";

export const VOICE_EVENTS = "lycosa://voice";
export const VOICE_KEYS = "lycosa://voice-shortcut";

export type TalkState = "connecting" | "listening" | "thinking" | "speaking" | "working" | "asks" | "ended";
export type VoiceEvent =
  | { kind: "state"; state: TalkState; why?: string }
  | { kind: "began"; session_id: string }
  | { kind: "words"; by_user: boolean; text: string }
  | { kind: "kept" }
  | { kind: "level"; level: number }
  | { kind: "acts"; tool: string }
  | { kind: "app"; id: number; name: string; arguments: Record<string, unknown> };

/** When it asks before it does something. */
export type Asks = "every" | "risky" | "never";
export interface Wanted {
  account_id: string; model: string; voice: string; manner: string; languages: string[]; asks: Asks;
  node_id: string | null; workspace: string; now: string;
}
export interface SoundDevice { id: string; name: string }

const invoke = <T,>(command: string, args?: Record<string, unknown>) => transport().invoke<T>(command, args);

export const voiceApi = {
  chat: () => send<{ session_id: string | null; voices: string[] }>({ method: "GET", path: "/api/v1/voice" }),
  forget: () => send<null>({ method: "DELETE", path: "/api/v1/voice" }),
  start: (wanted: Wanted, sound: { microphone: string | null; loudspeaker: string | null; headset: boolean }) => invoke<void>("voice_start", { start: { wanted, ...sound } }),
  stop: () => invoke<void>("voice_stop"),
  hush: () => invoke<void>("voice_hush"),
  clicked: () => invoke<void>("voice_clicked"),
  answer: (id: number, answer: unknown) => invoke<void>("voice_answer", { id, answer }),
  devices: () => invoke<{ inputs: SoundDevice[]; outputs: SoundDevice[] }>("voice_devices"),
  /** Listens for 8 seconds; what it hears comes as `level`. Returns the loudest. */
  tryMicrophone: (microphone: string | null) => invoke<number>("voice_try", { microphone }),
  keys: (keys: string | null) => invoke<void>("voice_shortcut", { keys }),
  useComputer: (on: boolean) => invoke<void>("standalone_set_computer_control", { on }),
};
