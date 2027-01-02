import { useState, type ReactNode } from "react";

import type { Rhythm } from "../../../api/agentWorkflows";
import { groupApi, type GroupPlan } from "../../../api/botGroups";
import { displayPath } from "../../../api/format";
import { Icon } from "../../../components/icons";
import { Button, Dialog } from "../../../components/ui";
import { useNav } from "../../../state/nav";
import { MUST_RUN, RhythmFields } from "../../workflows/board/BlockForm";
import { rhythmProblem } from "../../workflows/board/blocks";
import { openNext, useWorkflowScope } from "../../workflows/opened";
import { lastPart, planLine } from "./words";

const STATES = {
  waiting: { key: "approval", label: "Waiting for your yes" },
  approved: { key: "done", label: "Created and started" },
  discarded: { key: "stopped", label: "Discarded" },
};
const MAY = {
  none: "Only writes: no files, no tools.",
  read: "May read the folder. It changes nothing.",
  change: "May read and change files in the folder. It asks before each change.",
};
const NINE: Rhythm = { every_minutes: null, at: "09:00", days: [0, 1, 2, 3, 4, 5, 6] };

/** A workflow that a bot proposes. What this card shows is what the yes creates: a changed
 * schedule stands here before it counts. */
export function PlanCard({ group, plan, disabled, act }: { group: string; plan: GroupPlan; disabled: boolean; act: (what: () => Promise<unknown>) => Promise<boolean> }) {
  const nav = useNav();
  const scope = useWorkflowScope();
  const [changed, setChanged] = useState<{ schedule: Rhythm | null } | null>(null);
  const [consent, setConsent] = useState(false);
  const [open, setOpen] = useState<"schedule" | "plan" | null>(null);
  const waits = plan.state === "waiting";
  const schedule = waits && changed ? changed.schedule : plan.schedule;
  const state = STATES[plan.state];
  const asks = waits && plan.leaves_to !== null;
  return (
    <div className={`group-plan ${plan.state}`} role="group" aria-label={`Plan: ${plan.name}`}>
      <div className="group-plan-head">
        <Icon name="workflows" size={20} />
        <div className="grow">
          <strong className="own-direction">{plan.name}</strong>
          <span className="muted">{planLine(plan, schedule)}</span>
        </div>
        <span className={`wf-state ${state.key}`}>{state.label}</span>
      </div>
      {asks && (
        <label className="checkbox" data-asks>
          <input type="checkbox" checked={consent} disabled={disabled} onChange={(e) => setConsent(e.target.checked)} />
          What its steps read in the folder may go to {plan.leaves_to}
        </label>
      )}
      <div className="row wrap">
        {waits && <Button icon="play" disabled={disabled || (asks && !consent)} title={asks && !consent ? "Tick the line above first" : undefined} onClick={() => void act(() => groupApi.approve(group, plan.id, schedule, consent))}>Run Workflow</Button>}
        {waits && <Button variant="outlined" icon="calendar" disabled={disabled} onClick={() => setOpen("schedule")}>Edit Schedule</Button>}
        {plan.state === "approved" && plan.workflow_id && <Button variant="outlined" icon="workflows" onClick={() => { openNext(scope, plan.workflow_id!); nav.go("workflows"); }}>Open in Workflows</Button>}
        <Button variant="outlined" icon="view" onClick={() => setOpen("plan")}>View Automation Plan</Button>
        {waits && <Button variant="text" disabled={disabled} onClick={() => void act(() => groupApi.discard(group, plan.id))}>Discard</Button>}
      </div>
      {open === "schedule" && <ScheduleDialog value={schedule} onClose={() => setOpen(null)} onDone={(next) => { setChanged({ schedule: next }); setOpen(null); }} />}
      {open === "plan" && <PlanDialog plan={plan} schedule={schedule} onClose={() => setOpen(null)} />}
    </div>
  );
}

export function ScheduleDialog({ value, onClose, onDone }: { value: Rhythm | null; onClose: () => void; onDone: (value: Rhythm | null) => void }) {
  const [on, setOn] = useState(value !== null);
  const [when, setWhen] = useState<Rhythm>(value ?? NINE);
  const problem = on ? rhythmProblem(when) : null;
  return (
    <Dialog title="Edit Schedule" width={460} onClose={onClose} actions={<>
      <Button variant="text" onClick={onClose}>Cancel</Button>
      <Button disabled={!!problem} onClick={() => onDone(on ? when : null)}>Use these times</Button>
    </>}>
      <div className="stack-12">
        <label className="checkbox"><input type="checkbox" checked={on} onChange={(e) => setOn(e.target.checked)} />It starts by itself</label>
        {on && <RhythmFields value={when} onChange={(change) => setWhen((old) => ({ ...old, ...change }))} />}
        {problem && <p className="small error-text">{problem}</p>}
        <p className="small muted">{on ? `${MUST_RUN} ` : ""}Nothing is created before you press Run Workflow.</p>
      </div>
    </Dialog>
  );
}

function PlanDialog({ plan, schedule, onClose }: { plan: GroupPlan; schedule: Rhythm | null; onClose: () => void }) {
  return (
    <Dialog title={<span className="own-direction">{plan.name}</span>} width={600} onClose={onClose} actions={<Button variant="text" onClick={onClose}>Close</Button>}>
      <PlanDetails plan={plan} schedule={schedule}>
        {plan.model && <p className="small muted">Every step uses the model {plan.model}.</p>}
        {plan.folder && <p className="small muted">The folder {lastPart(plan.folder)} is {displayPath(plan.folder)}.{plan.leaves_to ? ` What the steps read there goes to ${plan.leaves_to}.` : ""}</p>}
        {plan.steps.some((step) => step.folder === "change") && <p className="small muted">{ALONE}</p>}
        <p className="small muted">{plan.state === "waiting" ? `Run Workflow creates it and starts it once${schedule ? ", and then it starts at these times by itself" : ""}.` : plan.state === "approved" ? "You can change or delete it on the Workflows page." : "It was discarded, so nothing was created."}</p>
      </PlanDetails>
    </Dialog>
  );
}
export const ALONE = "A run that starts by itself asks before each change too. When nobody answers, the question ends after 10 minutes and nothing is changed.";

/** What a planned workflow does, step by step. */
export function PlanDetails({ plan, schedule, children }: { plan: Pick<GroupPlan, "text" | "steps">; schedule: Rhythm | null; children?: ReactNode }) {
  return <div className="stack-12 group-plan-all">
    <p className="muted">{planLine(plan, schedule)}</p>
    <section><h3>What the steps are asked to do</h3><p className="group-text">{plan.text}</p></section>
    <section>
      <h3>Steps, one after the other</h3>
      <ol>{plan.steps.map((step, i) => <li key={i}><strong className="own-direction">{step.name}</strong><p className="group-text">{step.job}</p><p className="small muted">{MAY[step.folder]}</p></li>)}</ol>
    </section>
    {children}
  </div>;
}
