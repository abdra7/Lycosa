// What the assistant prepared: a form that is filled in. The user looks at it, changes it and
// creates it, or closes it, and then nothing was created. In a planned workflow the assistant may
// press for him, after his yes each time (ADR-103).

import { useNav } from "../../state/nav";
import { NewBotDialog } from "../bots/NewBotDialog";
import { useBots } from "../bots/useBots";
import { PreparedWorkflow, type WorkflowPlan } from "./PreparedWorkflow";

export type Wish = { kind: "bot"; name: string; job: string } | { kind: "workflow"; plan: WorkflowPlan };

export function Prepared({ wish, onClose }: { wish: Wish; onClose: () => void }) {
  const nav = useNav();
  const bots = useBots();
  if (wish.kind === "workflow") return <div data-asks><PreparedWorkflow key={wish.plan.name} plan={wish.plan} onClose={onClose} /></div>;
  const filled = { id: "prepared", name: wish.name, description: "", icon: "bot", color: "", mode: "chat" as const, needs: [], instructions: wish.job, examples: ["", "", ""] as [string, string, string] };
  return <div data-only-user><NewBotDialog key={wish.name} template={filled} bots={bots.data ?? []} onClose={onClose} onCreated={(id) => { onClose(); nav.push({ kind: "bot", botId: id }); }} /></div>;
}
