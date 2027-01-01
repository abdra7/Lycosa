import { useState } from "react";

import { useNav } from "../../state/nav";
import { Board } from "./board/Board";
import { rememberedView, rememberView, useWorkflowScope, type WorkflowView } from "./opened";
import "../../styles/cli.css";
import "../../styles/workflows.css";

export function WorkflowsScreen() {
  const scope = useWorkflowScope();
  const [view, setView] = useState<WorkflowView>(rememberedView);
  const { wanted } = useNav();
  const show = (next: WorkflowView) => { setView(next); rememberView(next); };
  if (wanted?.kind === "agent" && view !== "canvas") show("canvas"); // the board shows it
  return <div className="wf-screen"><Board key={scope} scope={scope} view={view} onView={show} /></div>;
}
