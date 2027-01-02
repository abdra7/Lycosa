import { useCallback, useRef } from "react";
import { useIsMutating, useMutation, useMutationState, useQuery, useQueryClient } from "@tanstack/react-query";

import { agentWorkflowApi, type AgentFields, type BoardState, type Point, type WorkflowAgent } from "../../../api/agentWorkflows";
import type { Message } from "../../../api/attachments";
import { usesTools } from "../../../api/cli";
import { friendly, isUnreachable } from "../../../api/errors";
import { useToast } from "../../../state/toast";

export const root = "agent-workflows";
export const keys = {
  list: (scope: string) => [root, scope],
  board: (scope: string, id: string | undefined) => [root, scope, id, "board"],
  runs: (scope: string, id: string | undefined) => [root, scope, id, "runs"],
};

/** One workflow's agents and its latest run, and the changes to them.
 * `slow`: another part of the page asks a lot, so this asks less. */
export function useBoard(scope: string, workflowId: string | undefined, slow: (agents: WorkflowAgent[]) => boolean) {
  const queries = useQueryClient();
  const toast = useToast();
  const boardKey = keys.board(scope, workflowId);
  const board = useQuery({
    queryKey: boardKey,
    queryFn: () => agentWorkflowApi.board(workflowId!),
    enabled: !!workflowId,
    refetchInterval: (query) => (query.state.data && slow(query.state.data.agents) ? 4_000 : 2_000),
  });
  const refresh = useCallback(async () => {
    await queries.invalidateQueries({ queryKey: [root, scope, workflowId] });
  }, [queries, scope, workflowId]);

  // changes on their way: a poll that started earlier must not undo them
  const writing = useRef(0);
  /** Shown at once, then saved; false when the controller refused it. */
  const change = async (edit: (agent: WorkflowAgent) => WorkflowAgent, save: () => Promise<unknown>): Promise<boolean> => {
    writing.current++;
    await queries.cancelQueries({ queryKey: boardKey });
    queries.setQueryData<BoardState>(boardKey, (old) => old && { ...old, agents: old.agents.map(edit) });
    try {
      await save();
      return true;
    } catch (e) {
      toast.show(friendly(e), "error");
      return false;
    } finally {
      if (--writing.current === 0) void refresh();
    }
  };
  const update = (id: string, changes: Partial<AgentFields>) =>
    change((a) => (a.id === id ? { ...a, ...changes, block: changes.block && a.block ? { ...a.block, config: changes.block } : a.block } : a), () => agentWorkflowApi.updateAgent(id, changes));
  const place = (positions: Record<string, Point | null>) =>
    change((a) => (a.id in positions ? { ...a, position: positions[a.id]! } : a), () => agentWorkflowApi.setPositions(workflowId!, positions));
  return { board, run: board.data?.run ?? null, update, place, refresh };
}

/** Prompt one agent. The card and the side panel share what is on its way. */
export function useAsk(agent: WorkflowAgent, refresh: () => Promise<void>) {
  const queries = useQueryClient();
  const toast = useToast();
  const mutationKey = [root, "ask", agent.id];
  const pending = useIsMutating({ mutationKey }) > 0;
  const sent = useMutationState({ filters: { mutationKey, status: "pending" }, select: (m) => m.state.variables as Message }).at(-1) ?? null;
  const ask = useMutation({
    mutationKey,
    mutationFn: async (prompt: Message) => {
      if (!usesTools(agent)) return void (await agentWorkflowApi.ask(agent.id, prompt));
      await agentWorkflowApi.askWithTools(agent.id, prompt);
      await queries.invalidateQueries({ queryKey: ["agent", "events", agent.agent?.session_id] });
    },
    onError: (e) => toast.show(`${agent.name}: ${friendly(e)}${isUnreachable(e) ? " It may still be working." : ""}`, "error"),
    onSettled: () => { void refresh(); void queries.invalidateQueries({ queryKey: ["tasks"] }); },
  });
  return { ask: ask.mutateAsync, pending, sent };
}
