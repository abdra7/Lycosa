import { useQueries, useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import { useLlmAccounts } from "../../api/queries";
import { accountIsActive, type LlmAccount, type LlmModel } from "../../api/types";
import { voiceApi } from "../../api/voice";
import { useVoiceSettings, type Way } from "./settings";

/** The one that the owner tried and liked first. */
const FIRST = "gemini-4-live";
/** Who has models that hear and speak themselves. */
const WITH_A_LINE = ["gemini"];

export interface VoiceModel { account: LlmAccount; id: string; name: string }

const newest = (a: VoiceModel, b: VoiceModel) => Number(b.id === FIRST) - Number(a.id === FIRST) || b.id.localeCompare(a.id, "en", { numeric: true });
/** Whisper first: it only writes down. Then the small ones, which answer fast. */
const ears = ["whisper-large-v3-turbo", "whisper", "transcribe", "flash-lite", ""];
const rank = (m: VoiceModel) => ears.findIndex((e) => m.id.includes(e));
const mine = (all: VoiceModel[], chosen: { account: string | null; model: string | null } | null) => all.find((m) => m.account.id === chosen?.account && m.id === chosen.model) ?? null;

export const CHAT = ["voice"];
/** The assistant's one chat, and the voices that it can have. */
export const useVoiceChat = (wanted: boolean) => useQuery({ queryKey: CHAT, queryFn: voiceApi.chat, enabled: wanted, retry: false });
export const useSoundDevices = (wanted = true) => useQuery({ queryKey: ["voice", "devices"], queryFn: voiceApi.devices, enabled: wanted, staleTime: 5_000, retry: false });

/** What a talk can use, and what it uses. */
export function useVoiceModels() {
  const settings = useVoiceSettings();
  const accounts = useLlmAccounts();
  const active = (accounts.data ?? []).filter(accountIsActive);
  const live = active.filter((a) => WITH_A_LINE.includes(a.provider));
  // the lists of all accounts are asked for only when a part can come from any of them
  const asked = settings.way === "parts" || (!settings.way && accounts.isSuccess && !live.length) ? active.filter((a) => a.usable) : live;
  const lists = useQueries({ queries: asked.map((a) => ({ queryKey: ["llm", "accounts", a.id, "models"], queryFn: () => api.listLlmAccountModels(a.id), staleTime: 10 * 60_000, retry: false })) });
  const those = (can: (m: LlmModel) => boolean) => asked.flatMap((account, i) => (lists[i]?.data ?? []).filter(can).map((m): VoiceModel => ({ account, id: m.id, name: m.display_name ?? m.id })));
  const models = those((m) => !!m.capabilities?.["live"]).sort((a, b) => live.indexOf(a.account) - live.indexOf(b.account) || newest(a, b));
  const hears = those((m) => !!m.capabilities?.["hears"]).sort((a, b) => rank(a) - rank(b));
  const reads = those((m) => !!m.capabilities?.["reads_aloud"]);
  const loading = accounts.isPending || lists.some((l) => l.isPending);

  const way: Way = settings.way ?? (!loading && !models.length && hears.length ? "parts" : "live");
  const computer = useSoundDevices(way === "parts").data?.voices ?? [];
  const ofMine = models.filter((m) => !settings.account || m.account.id === settings.account);
  const ear = mine(hears, settings.ear) ?? hears[0] ?? null;
  const brain = mine(those(() => true), settings.brain);
  const provider = settings.reads?.account ? mine(reads, settings.reads) : null;
  // a voice of this computer comes first: it costs nothing and has no quota
  const reader = provider ?? (computer.length ? null : reads[0] ?? null);
  const named = useVoiceChat(way === "parts" && !!reader).data;
  const voices = !reader ? [] : named?.readers?.[reader.id] ?? named?.voices ?? [];
  const chosen = ofMine.find((m) => m.id === settings.model) ?? ofMine[0] ?? models[0] ?? null;
  const used = way === "live" ? [chosen] : [ear, brain, reader];
  return {
    way, models, chosen, loading,
    hears, ear, brain, reads, reader, computer,
    /** Of a provider's model that reads aloud: its voices, and the one that is used. */
    voices, voice: voices.find((v) => v === settings.reads?.voice) ?? voices[0] ?? "",
    ready: way === "live" ? !!chosen : !!ear && !!brain && (!reader || !!voices.length),
    /** Who gets something of a talk, each once. */
    goesTo: [...new Map(used.flatMap((m) => (m && !m.account.is_local ? [[m.account.id, m.account] as const] : []))).values()],
    /** An account is there, and its list of models can't be read. */
    failed: live.length > 0 && !models.length && lists.some((l) => l.isError),
    connected: live.length > 0,
  };
}
