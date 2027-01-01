import { useState } from "react";

import { Segmented } from "../../components/ui";
import { useNav } from "../../state/nav";
import { Board } from "./board/Board";
import { rememberedTab, rememberTab, useWorkflowScope, type WorkflowTab } from "./opened";
import { StepWorkflows } from "./StepWorkflows";
import "../../styles/cli.css";
import "../../styles/workflows.css";

export function WorkflowsScreen() {
  const scope = useWorkflowScope();
  const [tab, setTab] = useState<WorkflowTab>(rememberedTab);
  const { wanted } = useNav();
  const choose = (next: WorkflowTab) => { setTab(next); rememberTab(next); };
  if (wanted?.kind === "agent" && tab !== "agents") choose("agents"); // the board shows it
  const tabs = <Segmented value={tab} onChange={choose} options={[{ value: "agents", label: "Agents", icon: "agents" }, { value: "steps", label: "Steps", icon: "list" }]} />;
  return (
    <div className="wf-screen">
      {tab === "agents" ? <Board key={scope} scope={scope} tabs={tabs} /> : <><div className="wf-top"><h1>Workflows</h1>{tabs}</div><div className="wf-steps"><StepWorkflows /></div></>}
    </div>
  );
}
