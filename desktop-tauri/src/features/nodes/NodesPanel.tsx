import { useState } from "react";

import { heartbeatAge, humanize, percent, statusColor } from "../../api/format";
import type { NodeInfo } from "../../api/types";
import { Icon } from "../../components/icons";
import { PanelGroup, PanelHead, PanelRow, PanelSearch } from "../../components/panel";
import { Button, StatusDot } from "../../components/ui";
import { useNav } from "../../state/nav";
import { useStandalone } from "../../state/standalone";
import { SecondPanel, SideCards, useChosen } from "../shell/slots";
import { fitsWords } from "../settings/pages";

/** The name of the computer that runs this app, when it is a node too. */
export function useThisComputer(): string | null {
  const { status } = useStandalone();
  return status?.localNode ? status.localNodeName ?? null : null;
}

/** All computers, by whether they are there. */
export function NodesPanel({ nodes, open, onAdd, scan }: { nodes: readonly NodeInfo[]; open: string | undefined; /** Null: not for this user. */ onAdd: (() => void) | null; scan: () => void }) {
  const nav = useNav();
  const chosen = useChosen();
  const here = useThisComputer();
  const [words, setWords] = useState("");
  const all = nodes.filter((n) => fitsWords(words, n.name, n.role ?? "", n.os_name ?? ""));
  const show = (id: string) => { nav.push({ kind: "node", nodeId: id }); chosen(); };
  const groups = [["Online", all.filter((n) => n.status === "online")], ["Registered", all.filter((n) => n.status !== "online" && n.status !== "offline")], ["Offline", all.filter((n) => n.status === "offline")]] as const;
  return <SecondPanel label="Computers">
    <PanelHead title="Nodes" about="The computers that run Lycosa" />
    <PanelSearch label="Search nodes" value={words} onChange={setWords} onEnter={() => { if (all[0]) show(all[0].id); }} />
    {onAdd && <Button icon="add" className="panel-new" onClick={() => { onAdd(); chosen(); }}>Add node</Button>}
    <nav className="panel-list" aria-label="Nodes">
      {groups.filter(([, list]) => list.length).map(([title, list]) => <PanelGroup key={title} title={title}>{list.map((n) =>
        <PanelRow key={n.id} label={n.name} dot={n.unreachable ? "var(--warning)" : statusColor(n.status)} description={n.unreachable ? "Can't receive tasks" : undefined} current={n.id === open} end={n.name === here ? "this one" : n.status === "online" ? undefined : heartbeatAge(n.last_heartbeat_at)} onClick={() => show(n.id)} />)}</PanelGroup>)}
      {!all.length && !!words.trim() && <p className="small muted panel-none" role="status">No computer has this name.</p>}
      <PanelGroup title="Discovery"><PanelRow label="Find on the network" icon="radar" onClick={() => { scan(); chosen(); }} /></PanelGroup>
    </nav>
  </SecondPanel>;
}

/** One computer, at the right. */
export function NodeCard({ node, onOpen }: { node: NodeInfo; onOpen?: () => void }) {
  const here = useThisComputer();
  const running = node.metrics?.["running_tasks"];
  const facts: [string, string][] = [
    ...(node.role ?? node.recommended_role ? [["Role", humanize((node.role ?? node.recommended_role)!)] as [string, string]] : []),
    ...(node.os_name ? [["System", node.os_name] as [string, string]] : []),
    ...(node.agent_version ? [["Agent", node.agent_version] as [string, string]] : []),
    ...(typeof running === "number" ? [["Running tasks", String(running)] as [string, string]] : []),
    ...(node.metrics ? [["CPU", percent(node.metrics["cpu_percent"])] as [string, string], ["RAM", percent(node.metrics["ram_percent"])] as [string, string]] : []),
  ];
  return <SideCards><section className="side-card" aria-label="This node">
    <h2><Icon name="computer" size={17} /><span className="ellipsis" title={node.name}>{node.name}</span></h2>
    {node.name === here && <p className="small muted">This computer</p>}
    <dl>
      <div><dt>Status</dt><dd><StatusDot color={node.unreachable ? "var(--warning)" : statusColor(node.status)} />{node.status}{node.status !== "online" && ` · ${heartbeatAge(node.last_heartbeat_at)}`}</dd></div>
      {facts.map(([what, value]) => <div key={what}><dt>{what}</dt><dd title={value}><span className="ellipsis">{value}</span></dd></div>)}
    </dl>
    {onOpen && <><h3>Actions</h3><button type="button" className="side-row" onClick={onOpen}><Icon name="info" size={16} />Models, hardware and role</button></>}
  </section></SideCards>;
}
