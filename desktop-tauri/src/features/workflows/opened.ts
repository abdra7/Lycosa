// Which workflow and which view the Workflows page opens with: remembered on this computer,
// and set by a group chat that leads to a workflow it made.

import { activeProfile, usePrincipal, useSession } from "../../state/session";

export const remember = (key: string, value: string | null) => {
  try { if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value); } catch { /* only a convenience */ }
};
export const remembered = (key: string) => { try { return localStorage.getItem(key); } catch { return null; } };

/** The board, its agents as a list, or the older workflows of steps. */
export type WorkflowView = "canvas" | "agents" | "steps";
const VIEW = "lycosa-workflows-view";
export const rememberedView = (): WorkflowView => { const view = remembered(VIEW); return view === "agents" || view === "steps" ? view : "canvas"; };
export const rememberView = (view: WorkflowView) => remember(VIEW, view);

/** Whose workflows: another user or controller has others. */
export function useWorkflowScope(): string {
  const auth = useSession();
  const principal = usePrincipal();
  return `${activeProfile(auth.status)?.id}:${principal.type}:${principal.id}`;
}
export const openedKey = (scope: string) => `lycosa-workflow:${scope}`;
export function openNext(scope: string, workflowId: string) {
  rememberView("canvas");
  remember(openedKey(scope), workflowId);
}

/** The cards of a workflow that are circles now. */
const foldedKey = (workflowId: string) => `lycosa-workflow-folded:${workflowId}`;
export const rememberedFolds = (workflowId: string | undefined): ReadonlySet<string> => new Set((workflowId && remembered(foldedKey(workflowId)))?.split(" ").filter(Boolean) ?? []);
export const rememberFolds = (workflowId: string, folded: ReadonlySet<string>) => remember(foldedKey(workflowId), folded.size ? [...folded].join(" ") : null);
