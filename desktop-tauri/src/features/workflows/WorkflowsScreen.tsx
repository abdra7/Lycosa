import { useState } from "react";

import { Segmented } from "../../components/ui";
import { activeProfile, usePrincipal, useSession } from "../../state/session";
import { Board } from "./board/Board";
import { StepWorkflows } from "./StepWorkflows";
import "../../styles/cli.css";
import "../../styles/workflows.css";

type Tab = "agents" | "steps";
const TAB_KEY = "lycosa-workflows-tab";

export function WorkflowsScreen() {
  const auth = useSession();
  const principal = usePrincipal();
  const scope = `${activeProfile(auth.status)?.id}:${principal.type}:${principal.id}`;
  const [tab, setTab] = useState<Tab>(() => { try { return localStorage.getItem(TAB_KEY) === "steps" ? "steps" : "agents"; } catch { return "agents"; } });
  const choose = (next: Tab) => {
    setTab(next);
    try { localStorage.setItem(TAB_KEY, next); } catch { /* only a convenience */ }
  };
  const tabs = <Segmented value={tab} onChange={choose} options={[{ value: "agents", label: "Agents", icon: "agents" }, { value: "steps", label: "Steps", icon: "list" }]} />;
  return (
    <div className="wf-screen">
      {tab === "agents" ? <Board key={scope} scope={scope} tabs={tabs} /> : <><div className="wf-top"><h1>Workflows</h1>{tabs}</div><div className="wf-steps"><StepWorkflows /></div></>}
    </div>
  );
}
