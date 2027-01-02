import type { CliSession, CliSettings } from "../../api/cli";
import type { NodeInfo } from "../../api/types";
import { useLlmAccounts } from "../../api/queries";
import { EFFORT_LABELS } from "./SessionSettings";

/** Who answers in a chat: the name of its account, route or computer's model, and the model with
 * how much it thinks. */
export function useAnswerer(settings: CliSettings): { name: string; /** Null: the name says it already, or its owner chooses. */ model: string | null; effort: string | null; detail: string } {
  const accounts = useLlmAccounts();
  const account = accounts.data?.find((a) => a.id === settings.llm_account_id);
  const effort = settings.reasoning_effort ? EFFORT_LABELS[settings.reasoning_effort] : null;
  const model = settings.model && settings.model !== "default" ? settings.model : null;
  const name = account ? account.provider_name : settings.route ? `Route: ${settings.route}` : model ?? (settings.provider === "ollama" ? "Auto model" : settings.provider);
  const other = name === model ? null : model;
  return { name, model: other, effort, detail: [other, effort].filter(Boolean).join(" · ") };
}

/** The computer that a session works on: its tools', else its model's. */
export const nodeOf = (session: CliSession, nodes: readonly NodeInfo[] | undefined) =>
  nodes?.find((n) => n.id === (session.settings.agent?.mode !== "chat" ? session.settings.agent?.node_id : null)) ?? nodes?.find((n) => n.id === session.node_id);
