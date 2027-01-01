import { useQueries } from "@tanstack/react-query";

import { api } from "../../api/client";
import { useLlmAccounts } from "../../api/queries";
import type { LlmAccount } from "../../api/types";
import { useVoiceSettings } from "./settings";

/** The one that the owner tried and liked first. */
const FIRST = "gemini-4-live";
/** Who has models that hear and speak themselves. */
const WITH_A_LINE = ["gemini"];

export interface VoiceModel { account: LlmAccount; id: string; name: string }

const newest = (a: VoiceModel, b: VoiceModel) => Number(b.id === FIRST) - Number(a.id === FIRST) || b.id.localeCompare(a.id, "en", { numeric: true });

/** The voice models of the connected accounts, and the one that a talk uses. */
export function useVoiceModels() {
  const settings = useVoiceSettings();
  const accounts = useLlmAccounts();
  const able = (accounts.data ?? []).filter((a) => WITH_A_LINE.includes(a.provider) && a.status === "active");
  const lists = useQueries({ queries: able.map((a) => ({ queryKey: ["llm", "accounts", a.id, "models"], queryFn: () => api.listLlmAccountModels(a.id), staleTime: 10 * 60_000, retry: false })) });
  const models = able.flatMap((account, i) => (lists[i]?.data ?? []).filter((m) => m.capabilities?.["live"]).map((m) => ({ account, id: m.id, name: m.display_name ?? m.id })).sort(newest));
  const mine = models.filter((m) => !settings.account || m.account.id === settings.account);
  return {
    models,
    chosen: mine.find((m) => m.id === settings.model) ?? mine[0] ?? models[0] ?? null,
    loading: accounts.isPending || lists.some((l) => l.isPending),
    /** An account is there, and its list of models can't be read. */
    failed: able.length > 0 && !models.length && lists.some((l) => l.isError),
    connected: able.length > 0,
  };
}
