// Which workflow and which tab the Workflows page opens with: remembered on this computer,
// and set by a group chat that leads to a workflow it made.

import { activeProfile, usePrincipal, useSession } from "../../state/session";

export const remember = (key: string, value: string | null) => {
  try { if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value); } catch { /* only a convenience */ }
};
export const remembered = (key: string) => { try { return localStorage.getItem(key); } catch { return null; } };

export type WorkflowTab = "agents" | "steps";
const TAB = "lycosa-workflows-tab";
export const rememberedTab = (): WorkflowTab => (remembered(TAB) === "steps" ? "steps" : "agents");
export const rememberTab = (tab: WorkflowTab) => remember(TAB, tab);

/** Whose workflows: another user or controller has others. */
export function useWorkflowScope(): string {
  const auth = useSession();
  const principal = usePrincipal();
  return `${activeProfile(auth.status)?.id}:${principal.type}:${principal.id}`;
}
export const openedKey = (scope: string) => `lycosa-workflow:${scope}`;
export function openNext(scope: string, workflowId: string) {
  rememberTab("agents");
  remember(openedKey(scope), workflowId);
}
