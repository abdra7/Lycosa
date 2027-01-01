import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import { useNodes } from "../../api/queries";
import { useVoiceSettings } from "./settings";

/** The computer that the assistant works on, and what it may do there. Only the one that runs
 * the controller lets agents work (ADR-067). */
export function useHere() {
  const { folder } = useVoiceSettings();
  const nodes = useNodes();
  const node = (nodes.data ?? []).find((n) => n.status === "online" && !n.tools_refused) ?? null;
  const offer = useQuery({ queryKey: ["agent", "workspaces", node?.id ?? null], queryFn: () => api.agentNodeWorkspaces(node!.id), enabled: !!node, retry: false });
  const folders = offer.data?.workspaces ?? [];
  const has = (tool: string) => !!offer.data?.tools.some((t) => t.id === tool);
  return {
    node, folders,
    folder: folders.find((f) => f === folder) ?? folders[0] ?? null,
    computer: has("open_program"), commands: has("run_command"), browser: !!offer.data?.browser?.available,
    loading: nodes.isPending || (!!node && offer.isPending),
  };
}
