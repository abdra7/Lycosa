import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { agentWorkflowApi, type Rhythm } from "../../api/agentWorkflows";
import type { GroupPlan } from "../../api/botGroups";
import { friendly } from "../../api/errors";
import { displayPath } from "../../api/format";
import { useLlmRouting, useNodes } from "../../api/queries";
import { Banner, Button, Dialog } from "../../components/ui";
import { useNav } from "../../state/nav";
import { ALONE, PlanDetails, ScheduleDialog } from "../bots/groups/PlanCard";
import { modelText, usualModel } from "../bots/look";
import { useBots } from "../bots/useBots";
import { useHere } from "./useHere";

export type WorkflowPlan = Pick<GroupPlan, "name" | "text" | "steps" | "schedule">;

/** A workflow that the assistant planned. What stands here is what the button creates. */
export function PreparedWorkflow({ plan, onClose }: { plan: WorkflowPlan; onClose: () => void }) {
  const nav = useNav();
  const queries = useQueryClient();
  const bots = useBots();
  const nodes = useNodes();
  const model = usualModel(useLlmRouting().data, bots.data ?? [], nodes.data ?? []);
  const here = useHere();
  const [schedule, setSchedule] = useState<Rhythm | null>(plan.schedule);
  const [times, setTimes] = useState(false);
  const [consent, setConsent] = useState(false);
  const inFolder = plan.steps.some((s) => s.folder !== "none");
  // a computer's own model keeps what it reads there
  const leaves = inFolder && !!model && !!(model.settings.route || model.settings.llm_account_id);
  const create = useMutation({
    mutationFn: (run: boolean) => agentWorkflowApi.fromPlan({ plan: { ...plan, schedule }, settings: model!.settings, node_id: model!.node_id, folder_node_id: here.node?.id ?? null, folder: here.folder, cloud_consent: consent, run }),
    onSuccess: async (made) => { await queries.invalidateQueries({ queryKey: ["agent-workflows"] }); onClose(); nav.open({ kind: "agent", place_id: made.id, session_id: null }); },
  });
  const ready = !!model && !create.isPending && !(inFolder && !here.folder) && !(leaves && !consent);
  if (times) return <ScheduleDialog value={schedule} onClose={() => setTimes(false)} onDone={(next) => { setSchedule(next); setTimes(false); }} />;
  return (
    <Dialog title={<span className="own-direction">{plan.name}</span>} width={600} onClose={onClose} dismissable={!create.isPending} actions={<>
      <Button variant="text" disabled={create.isPending} onClick={onClose}>Cancel</Button>
      <Button variant="outlined" icon="calendar" disabled={create.isPending} onClick={() => setTimes(true)}>Times</Button>
      <Button variant="outlined" disabled={!ready} onClick={() => create.mutate(false)}>Create</Button>
      <Button icon="play" busy={create.isPending} disabled={!ready} onClick={() => create.mutate(true)}>Create and run</Button>
    </>}>
      <PlanDetails plan={plan} schedule={schedule}>
        <p className="small muted">{model ? `Every step uses the model ${modelText(model, nodes.data)}.` : "There is no model yet. Connect a provider in the settings first."}</p>
        {inFolder && <p className="small muted">{here.folder ? `The folder is ${displayPath(here.folder)}.` : "No folder is allowed on this computer, and a step needs one."}</p>}
        {plan.steps.some((s) => s.folder === "change") && <p className="small muted">{ALONE}</p>}
        {leaves && <label className="checkbox"><input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />What its steps read in the folder may go to the provider of this model</label>}
        {create.isError && <Banner kind="error">{friendly(create.error)}</Banner>}
      </PlanDetails>
    </Dialog>
  );
}
