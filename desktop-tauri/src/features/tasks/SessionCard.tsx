import { sessionTokens, usesTools, type CliSession, type CliWorkspace } from "../../api/cli";
import { displayPath } from "../../api/format";
import { useNodes } from "../../api/queries";
import { Icon } from "../../components/icons";
import { LimitBar } from "../commands/Memory";
import { SideCards } from "../shell/slots";
import { AGENT_MODES } from "./AgentTimeline";
import { nodeOf, useAnswerer } from "./answerer";
import { sessionItems, type SessionDeeds } from "./SessionsPanel";

/** What the open session works with, and what can be done with it. */
export function SessionCard({ session, workspace, deeds }: { session: CliSession; workspace: CliWorkspace | undefined; deeds: SessionDeeds }) {
  const nodes = useNodes();
  const node = nodeOf(session, nodes.data);
  const { name, model, effort } = useAnswerer(session.settings);
  const { agent } = session.settings;
  const tokens = sessionTokens(session);
  const facts: [string, string][] = [
    ["Workspace", workspace?.name ?? "—"],
    ["Answers", name],
    ...(model ? [["Model", model] as [string, string]] : []),
    ...(effort ? [["Effort", effort] as [string, string]] : []),
    ["Mode", AGENT_MODES.find((m) => m.value === agent?.mode)?.label ?? "Chat"],
    ...(usesTools(session) && agent.workspace ? [["Folder", displayPath(agent.workspace)] as [string, string]] : []),
    ...(node ? [["Computer", node.name] as [string, string]] : []),
    ["Tokens", tokens === null ? "not reported" : tokens.toLocaleString("en-US")],
  ];
  return <SideCards><section className="side-card" aria-label="This session">
    <h2><Icon name="terminal" size={17} /><span className="ellipsis" title={session.name}>{session.name}</span></h2>
    <dl>{facts.map(([what, value]) => <div key={what}><dt>{what}</dt><dd title={value}><bdi className="ellipsis">{value}</bdi></dd></div>)}</dl>
    <LimitBar memory={session.memory} />
    <h3>Actions</h3>
    {sessionItems(session, deeds).map((i) => <button key={i.label} type="button" className={`side-row${i.danger ? " danger" : ""}`} disabled={i.disabled} onClick={i.run}><Icon name={i.icon} size={16} />{i.label}</button>)}
  </section></SideCards>;
}
