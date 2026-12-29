import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import { useNodes } from "../../api/queries";
import { useNav } from "../../state/nav";
import { useStandalone } from "../../state/standalone";

/** The tool of web search, as the computer's agent offers it (ADR-071). */
const TOOL = "mcp__lycosa_web__web_search";

/** Whether web search is on for a computer, asked from its agent. Without one:
 * the computer that the settings window would choose first. */
export function useWebSearch(computer: string | null) {
  const nav = useNav();
  const { info } = useStandalone();
  const nodes = useNodes();
  const online = (nodes.data ?? []).filter((n) => n.status === "online");
  const id = computer ?? online.find((n) => !n.tools_refused)?.id ?? null;
  const offer = useQuery({ queryKey: ["agent", "workspaces", id], queryFn: () => api.agentNodeWorkspaces(id!), enabled: !!id, retry: false });
  return {
    on: !!offer.data?.tools.some((t) => t.id === TOOL),
    /** Whether its browser is on too (ADR-075). */
    browser: !!offer.data?.browser?.available,
    loading: nodes.isPending || (!!id && offer.isPending),
    /** Opens the page with the switch; missing where the app has no such page. */
    turnOn: info?.standaloneAvailable ? () => nav.go("local") : null,
  };
}
export type WebSearchState = ReturnType<typeof useWebSearch>;

export const BROWSER_WHERE = "Settings → This computer → Local node → Browser";
export const WHERE = "Settings → This computer → Local node → Web search";
