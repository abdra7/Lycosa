// What a new agent thinks with. The board and the voice assistant make one in the same way.

import type { WorkflowAgent } from "../../../api/agentWorkflows";
import { DEFAULT_CLI_SETTINGS, type CliSettings } from "../../../api/cli";
import { routeFor } from "../../../api/types";

/** The agent whose model a card after this one gets. A block has no model: then it is the one
 * that comes before the block. */
export function agentBefore(cards: ReadonlyMap<string, WorkflowAgent>, id: string | null): WorkflowAgent | null {
  let after = id ? cards.get(id) ?? null : null;
  while (after?.block) after = cards.get(after.depends_on[0] ?? "") ?? null;
  return after;
}

/** The model of the agent before it, or the usual one. */
export async function thinksLike(after: WorkflowAgent | null, routing: () => Promise<Parameters<typeof routeFor>[0]>): Promise<{ settings: CliSettings; node_id: string | null }> {
  if (after) {
    const { provider, route, llm_account_id, model, model_runtime, reasoning_effort } = after.settings;
    return { settings: { ...DEFAULT_CLI_SETTINGS, provider, route, llm_account_id, model, model_runtime: model_runtime ?? null, reasoning_effort: reasoning_effort ?? null }, node_id: after.node_id };
  }
  const current = await routing();
  const set = [routeFor(current, "default", "personal"), routeFor(current, "default", "deployment")].some((r) => r && r.chain.length > 0);
  return { settings: { ...DEFAULT_CLI_SETTINGS, route: set ? "default" : null }, node_id: null };
}
