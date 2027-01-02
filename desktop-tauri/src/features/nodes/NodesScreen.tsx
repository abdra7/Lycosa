import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { friendly } from "../../api/errors";
import { heartbeatAge, percent } from "../../api/format";
import { useNodes } from "../../api/queries";
import type { NodeInfo } from "../../api/types";
import { Icon } from "../../components/icons";
import { Button, IconButton, Segmented, Spinner } from "../../components/ui";
import { PageHeader } from "../../components/page";
import { useKept } from "../../state/kept";
import { useNav } from "../../state/nav";
import { useIsAdmin } from "../../state/session";
import { AddNodeDialog } from "./AddNodeDialog";
import { NodeDetail } from "./NodeDetail";
import { StatusChip, UnreachableNotice } from "./NodeState";
import { NodesGraph } from "./NodesGraph";
import { NodeCard, NodesPanel, useThisComputer } from "./NodesPanel";
import { NoModelNotice } from "./NoModelNotice";
import { useScan, type Scan } from "./useScan";
import "../../styles/nodes.css";

/** All computers, or one of them (`nodeId`), with the list beside both. */
export function NodesScreen({ nodeId }: { nodeId?: string }) {
  const nodes = useNodes();
  const nav = useNav();
  const isAdmin = useIsAdmin();
  const [adding, setAdding] = useState(false);
  const scan = useScan();
  const here = useThisComputer();
  const list = nodes.data ?? [];
  const shown = list.find((n) => (nodeId ? n.id === nodeId : n.name === here)) ?? (nodeId ? undefined : list.find((n) => n.status === "online"));
  return <>
    <NodesPanel nodes={list} open={nodeId} onAdd={isAdmin ? () => setAdding(true) : null} scan={() => { nav.go("nodes"); void scan.start(); }} />
    {shown && <NodeCard node={shown} onOpen={nodeId ? undefined : () => nav.push({ kind: "node", nodeId: shown.id })} />}
    {nodeId ? <NodeDetail key={nodeId} nodeId={nodeId} /> : <Overview nodes={nodes} here={here} scan={scan} onAdd={isAdmin ? () => setAdding(true) : null} />}
    {adding && <AddNodeDialog onClose={() => setAdding(false)} />}
  </>;
}

function Overview({ nodes, here, scan, onAdd }: { nodes: ReturnType<typeof useNodes>; here: string | null; scan: Scan; onAdd: (() => void) | null }) {
  const nav = useNav();
  const queries = useQueryClient();
  const [asList, setAsList] = useKept("lycosa_nodes_list", false);
  const list = nodes.data ?? [];
  const online = list.filter((n) => n.status === "online");
  const mine = list.find((n) => n.name === here) ?? (online.length === 1 ? online[0] : undefined);
  const running = online.reduce((sum, n) => sum + (Number(n.metrics?.["running_tasks"]) || 0), 0);
  // the graph lies open under all of it, as the board of a workflow
  const open = !asList && list.length > 0;
  return (
    <div className={open ? "nodes-open" : "page-middle"}>
      <PageHeader title="Nodes" about="Every computer that runs Lycosa, and what it does right now.">
        <Segmented label="How to show them" value={asList ? "list" : "graph"} onChange={(to) => setAsList(to === "list")} options={[{ value: "graph", label: "Graph", icon: "hub" }, { value: "list", label: "List", icon: "list" }]} />
        <IconButton icon="radar" label="Find computers on the network" busy={scan.busy} onClick={() => void scan.start()} />
        <IconButton icon="refresh" label="Refresh" onClick={() => void queries.invalidateQueries({ queryKey: ["nodes"] })} />
      </PageHeader>
      {list.filter((n) => n.unreachable).map((n) => (
        <UnreachableNotice key={n.id} node={n} />
      ))}
      {list.filter((n) => n.has_model === false).map((n) => (
        <NoModelNotice key={n.id} node={n} onOpen={() => nav.push({ kind: "node", nodeId: n.id })} />
      ))}
      <ScanResults scan={scan} registered={new Map(list.map((n) => [n.name, n.id]))} onAdd={onAdd} />
      {nodes.isPending ? (
        <div className="fill-center"><Spinner /></div>
      ) : nodes.isError ? (
        <div className="fill-center error-text">Failed to load nodes: {friendly(nodes.error)}</div>
      ) : list.length === 0 ? (
        <div className="card empty-card"><Icon name="nodes" size={34} /><h2>No computers yet</h2><p className="muted">Add one and run lycosa-agent on it, or turn on the local node at Settings → This computer.</p>{onAdd && <Button icon="add" onClick={onAdd}>Add a computer</Button>}</div>
      ) : <>
        {asList ? <div className="card table-card"><NodesTable nodes={list} /></div> : <NodesGraph nodes={list} here={here} />}
        <dl className="numbers">
          <div><dd>{online.length}<small> of {list.length}</small></dd><dt>Computers online</dt></div>
          <div><dd>{running}</dd><dt>Running tasks</dt></div>
          {mine?.metrics && <>
            <div><dd>{percent(mine.metrics["cpu_percent"])}</dd><dt>CPU · {mine.name}</dt></div>
            <div><dd>{percent(mine.metrics["ram_percent"])}</dd><dt>RAM · {mine.name}</dt></div>
          </>}
        </dl>
      </>}
    </div>
  );
}

function NodesTable({ nodes }: { nodes: NodeInfo[] }) {
  const nav = useNav();
  return (
    <table className="table">
      <thead>
        <tr>
          <th>Name</th>
          <th>Status</th>
          <th>Role</th>
          <th>Recommended</th>
          <th>Last seen</th>
          <th>CPU</th>
          <th>RAM</th>
        </tr>
      </thead>
      <tbody>
        {nodes.map((n) => (
          <tr
            key={n.id}
            className="clickable"
            tabIndex={0}
            onClick={() => nav.push({ kind: "node", nodeId: n.id })}
            onKeyDown={(e) => e.key === "Enter" && nav.push({ kind: "node", nodeId: n.id })}
          >
            <td>{n.name}</td>
            <td>
              <StatusChip status={n.status} warning={n.unreachable ? "no tasks" : null} />
            </td>
            <td>{n.role ?? "—"}</td>
            <td>{n.recommended_role ? `${n.recommended_role} (${Math.round((n.recommendation_confidence ?? 0) * 100)}%)` : "—"}</td>
            <td>{heartbeatAge(n.last_heartbeat_at)}</td>
            <td>{percent(n.metrics?.["cpu_percent"])}</td>
            <td>{percent(n.metrics?.["ram_percent"])}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** What the scan found. Nothing is here before somebody looked. */
function ScanResults({ scan, registered, onAdd }: { scan: Scan; registered: Map<string, string>; onAdd: (() => void) | null }) {
  const nav = useNav();
  const { error, found } = scan;
  if (error) return <p className="error-text" role="alert">{error}</p>;
  if (!found) return null;
  return (
    <section className="card" aria-label="Found on the network">
      <h2>Found on the network</h2>
      {found.length === 0 ? (
        <p className="muted">
          No agents found. Check that lycosa-agent is running on the device and the firewall allows UDP 5353 (mDNS) plus
          TCP 8010 (agent exec API).
        </p>
      ) : (
        <ul className="found">
          {found.map((agent) => {
            const nodeId = registered.get(agent.name);
            return (
              <li key={`${agent.name}@${agent.address}:${agent.port}`}>
                <span style={{ color: nodeId ? "var(--success-text)" : "var(--warning-text)" }}>
                  <Icon name={nodeId ? "check" : "info"} />
                </span>
                <div className="grow">
                  <div>{agent.name}</div>
                  <div className="small muted">
                    {agent.address}:{agent.port}
                    {agent.version ? ` · v${agent.version}` : ""} · {nodeId ? "is one of your nodes" : "not registered"}
                  </div>
                </div>
                {nodeId ? <Button variant="outlined" onClick={() => nav.push({ kind: "node", nodeId })}>Open</Button> : onAdd && <Button variant="outlined" onClick={onAdd}>Add</Button>}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
