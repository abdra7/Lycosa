import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { CliAgentSettings } from "../../api/cli";
import { friendly } from "../../api/errors";
import { displayPath } from "../../api/format";
import { useNodes } from "../../api/queries";
import { SelectField, Spinner } from "../../components/ui";

/** Where an agent's tools run: the computer and its folder that are chosen, or that would be
 * taken when nothing is. `wanted`: its mode has tools. */
export function useToolPlace(agent: CliAgentSettings, wanted: boolean) {
  const nodes = useNodes();
  const online = (nodes.data ?? []).filter((n) => n.status === "online");
  const node = agent.node_id ?? online.find((n) => !n.tools_refused)?.id ?? online[0]?.id ?? null;
  const folders = useQuery({ queryKey: ["agent", "workspaces", node], queryFn: () => api.agentNodeWorkspaces(node!), enabled: wanted && !!node, retry: false });
  const allowed = folders.data?.workspaces ?? [];
  return { nodes, online, node, folders, allowed, folder: agent.workspace && allowed.includes(agent.workspace) ? agent.workspace : allowed[0] ?? null };
}

/** The computer, the folder, and the question whether what is in it may go to a provider. */
export function ToolPlaceFields({ place, agent, onChange, consent, disabled }: {
  place: ReturnType<typeof useToolPlace>;
  agent: CliAgentSettings;
  onChange: (change: (previous: CliAgentSettings) => CliAgentSettings) => void;
  /** What the user agrees to. Null: nothing leaves his network. */
  consent: string | null;
  disabled?: boolean;
}) {
  const { nodes, online, node, folders, allowed, folder } = place;
  return <>
    <SelectField label="Computer (runs the tools)" value={node ?? ""} onChange={(id) => onChange((previous) => ({ ...previous, node_id: id || null, workspace: null }))} disabled={disabled} options={online.length ? online.map((n) => ({ value: n.id, label: n.tools_refused ? `${n.name} (not encrypted yet: only its models)` : n.name, disabled: !!n.tools_refused })) : [{ value: "", label: nodes.isPending ? "Loading computers…" : "No computer is online" }]} />
    {node && (folders.isPending ? <Spinner small /> : folders.isError ? <p className="error-text small">{friendly(folders.error)}</p> : allowed.length ? <SelectField label="Workspace folder" value={folder ?? ""} onChange={(workspace) => onChange((previous) => ({ ...previous, workspace }))} disabled={disabled} options={allowed.map((w) => ({ value: w, label: displayPath(w) }))} /> : <p className="small muted">No folder is allowed on this computer yet. Add one under Settings → This computer → Local node → Agent workspace folders.</p>)}
    {consent && <label className="row small"><input type="checkbox" checked={agent.cloud_consent} disabled={disabled} onChange={(e) => onChange((previous) => ({ ...previous, cloud_consent: e.target.checked }))} />{consent}</label>}
  </>;
}
