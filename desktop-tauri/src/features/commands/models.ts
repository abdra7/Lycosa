// The models that /model and the ModelPicker can choose: those of the user's accounts, and those on his computers.

import { useQueries } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { CliSettings } from "../../api/cli";
import { useLlmAccounts, useNodes } from "../../api/queries";
import { accountIsActive, chatModels, type Effort, type LlmAccount } from "../../api/types";
import { nodeModelOptions, optionOf } from "../nodes/modelOptions";

/** What a chat gets with a model. */
export interface ModelChoice {
  key: string;
  label: string;
  hint?: string;
  /** The chat has it now. */
  now: boolean;
  settings: Pick<CliSettings, "provider" | "route" | "llm_account_id" | "model" | "model_runtime" | "reasoning_effort">;
  node_id: string | null;
  /** How much it can be told to think. */
  levels: readonly Effort[];
  /** Who gets what the chat reads, when it isn't a computer of the user. */
  goes_to: string | null;
}
export interface ModelGroup { title: string; models: ModelChoice[] }

export const accountName = (a: LlmAccount) => (a.label && a.label !== a.provider_name ? `${a.provider_name} · ${a.label}` : a.provider_name);

/** What says which model it is now. */
export type NowModel = Pick<CliSettings, "route" | "llm_account_id" | "model" | "model_runtime" | "reasoning_effort">;

/** `acts`: only models of accounts that can use tools. */
export function useModelGroups(settings: NowModel, nodeId: string | null, acts = false): { groups: ModelGroup[]; busy: boolean } {
  const accounts = useLlmAccounts();
  const nodes = useNodes();
  const usable = (accounts.data ?? []).filter((a) => a.usable && accountIsActive(a));
  const online = acts ? [] : (nodes.data ?? []).filter((n) => n.status === "online");
  const ofAccounts = useQueries({ queries: usable.map((a) => ({ queryKey: ["llm", "accounts", a.id, "models"], queryFn: () => api.listLlmAccountModels(a.id), staleTime: 60_000, retry: false })) });
  const ofNodes = useQueries({ queries: online.map((n) => ({ queryKey: ["nodes", n.id, "models"], queryFn: () => api.getNodeModels(n.id), staleTime: 60_000, retry: false })) });
  const none = { provider: "ollama", route: null, model_runtime: null };
  const effort = settings.reasoning_effort ?? null;
  const groups = [
    ...usable.map((a, i) => ({ title: accountName(a), models: chatModels(ofAccounts[i]?.data ?? []).filter((m) => !acts || m.capabilities?.["tool_calling"] !== false).map((m): ModelChoice => ({
      key: `${a.id} ${m.id}`, label: m.display_name ?? m.id, hint: m.capabilities?.["vision"] ? "sees pictures" : undefined,
      now: settings.llm_account_id === a.id && settings.model === m.id,
      // how much it thinks stays when this model has that level too
      settings: { ...none, llm_account_id: a.id, model: m.id, reasoning_effort: effort && m.effort_levels?.includes(effort) ? effort : null },
      node_id: null, levels: m.effort_levels ?? [], goes_to: a.is_local ? null : a.provider_name,
    })) })),
    ...online.map((n, i) => {
      const options = ofNodes[i]?.data ? nodeModelOptions(ofNodes[i].data).filter((o) => !o.disabled) : [];
      const chosen = nodeId === n.id && !settings.route && !settings.llm_account_id ? optionOf(options, settings.model, settings.model_runtime) : undefined;
      const leaves = (name: string) => ofNodes[i]?.data?.runtimes.some((r) => r.models.some((m) => m.name === name && m.remote));
      return { title: n.name, models: options.map((o): ModelChoice => ({
        key: `${n.id} ${o.value}`, label: o.model, hint: o.label.startsWith(`${o.model} · `) ? o.label.slice(o.model.length + 3) : undefined, now: chosen?.value === o.value,
        settings: { ...none, llm_account_id: null, model: o.model, model_runtime: o.runtime, reasoning_effort: null },
        node_id: n.id, levels: [], goes_to: leaves(o.model) ? "somebody else's servers" : null,
      })) };
    }),
  ].filter((g) => g.models.length);
  return { groups, busy: accounts.isPending || nodes.isPending || [...ofAccounts, ...ofNodes].some((q) => q.isPending) };
}
