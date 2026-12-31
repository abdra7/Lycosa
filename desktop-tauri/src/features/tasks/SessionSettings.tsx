import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import { DEFAULT_CLI_SETTINGS, type CliSession, type CliSettings } from "../../api/cli";
import { credentialProblemOf, friendly } from "../../api/errors";
import { displayPath } from "../../api/format";
import { useAccountModels, useCollections, useLlmAccounts, useNodeModels, useNodes } from "../../api/queries";
import { accountIsActive, accountIsNodeRun, startModel, type AgentMode, type Effort, type NodeInfo } from "../../api/types";
import { Button, Dialog, SelectField, Spinner, TextField } from "../../components/ui";
import { CredentialAction } from "../llm/UpdateKey";
import { anyNodeModelOptions, nodeModelOptions, optionOf } from "../nodes/modelOptions";
import { AGENT_MODES } from "./AgentTimeline";
import { SeesPictures } from "./SeesPictures";
import { PROVIDER_LABELS } from "./providerLabels";

const LOCAL_ROUTES = ["private", "offline"];

export const EFFORT_LABELS: Record<Effort, string> = { low: "Low", medium: "Medium", high: "High", xhigh: "Extra", max: "Max" };

const ROUTES = [
  { value: "node", label: "Selected provider / node" },
  ...["auto", "default", "coding", "reasoning", "vision", "cheap", "private", "offline"].map((r) => ({ value: r, label: `LLM route: ${r}` })),
];

export function SessionSettings({ session, bot = false, onClose, onSave }: {
  session: CliSession;
  /** A bot's settings (ADR-070), which has its name on its own page. */
  bot?: boolean;
  onClose: () => void;
  onSave: (changes: { name: string; settings: CliSettings; node_id: string | null }) => Promise<void>;
}) {
  const [name, setName] = useState(session.name);
  const [settings, setSettings] = useState(session.settings);
  const [route, setRoute] = useState(session.settings.llm_account_id ? `account:${session.settings.llm_account_id}` : session.settings.route ?? "node");
  const accountsQuery = useLlmAccounts();
  const catalog = useQuery({ queryKey: ["providers-catalog"], queryFn: api.providerCatalog, retry: false });
  const accounts = (accountsQuery.data ?? []).filter((a) => a.usable && accountIsActive(a));
  const account = accounts.find((a) => `account:${a.id}` === route);
  const providers = catalog.data?.length ? catalog.data.map((p) => String(p["name"])) : Object.keys(PROVIDER_LABELS);
  // the agent (Sprint 17 §13): a mode, the computer that runs the tools, one
  // folder its owner allowed, and consent before a cloud model reads files
  const [agent, setAgent] = useState(session.settings.agent ?? DEFAULT_CLI_SETTINGS.agent);
  const toolMode = agent.mode !== "chat";
  const nodes = useNodes();
  const online = (nodes.data ?? []).filter((n) => n.status === "online");
  const refused = (n: NodeInfo) => !!n.tools_refused;
  const agentNode = agent.node_id ?? online.find((n) => !refused(n))?.id ?? online[0]?.id ?? null;
  const folders = useQuery({ queryKey: ["agent", "workspaces", agentNode], queryFn: () => api.agentNodeWorkspaces(agentNode!), enabled: toolMode && !!agentNode, retry: false });
  const allowed = folders.data?.workspaces ?? [];
  const folder = agent.workspace && allowed.includes(agent.workspace) ? agent.workspace : allowed[0] ?? null;
  const cloud = account ? !account.is_local : route !== "node" && !LOCAL_ROUTES.includes(route);
  // like Chat: an account's models in a list, the first preselected
  const collections = useCollections();
  const knowledgeOptions = [
    { value: "", label: "None" },
    ...(collections.data ?? []).map((c) => ({ value: c.name, label: `Collection: ${c.name}` })),
    ...(settings.knowledge_collection && !(collections.data ?? []).some((c) => c.name === settings.knowledge_collection)
      ? [{ value: settings.knowledge_collection, label: collections.isPending ? settings.knowledge_collection : `${settings.knowledge_collection} (not found)` }]
      : []),
  ];
  const accountModels = useAccountModels(account?.id ?? null);
  const modelList = accountModels.data ?? [];
  const modelsProblem = credentialProblemOf(accountModels.error);
  const pickModel = !!account && modelList.length > 0;
  const savedModel = settings.model?.trim() || null;
  // a computer's Claude plan: its list starts with the plan's default, and the
  // note above says how it uses tools
  const planRun = !!account && accountIsNodeRun(account);
  const modelOptions = [
    ...(savedModel && !modelList.some((m) => m.id === savedModel) ? [{ value: savedModel, label: `${savedModel} (saved)` }] : []),
    ...modelList.map((m) => ({ value: m.id, label: `${m.display_name ?? m.id}${toolMode && !planRun && m.capabilities?.["tool_calling"] === false ? " (no native tools: JSON tool calls)" : ""}` })),
  ];
  // "Selected provider / node": the computer, and the models installed on it
  const [nodeId, setNodeId] = useState(session.node_id);
  const onNode = route === "node" && ["ollama", "anthropic"].includes(settings.provider);
  const nodeModels = useNodeModels(onNode && settings.provider === "ollama" ? nodeId : null);
  const nodeOptions = [
    { value: "", label: "Auto-select an online computer" },
    ...(nodeId && nodes.data && !nodes.data.some((n) => n.id === nodeId) ? [{ value: nodeId, label: "Unavailable computer" }] : []),
    ...(nodes.data ?? []).map((n) => ({ value: n.id, label: n.status === "online" ? n.name : `${n.name} (${n.status})`, disabled: n.status !== "online" })),
  ];
  const installed = nodeId ? nodeModels.data && nodeModelOptions(nodeModels.data) : nodes.data && anyNodeModelOptions(online);
  const blank = nodeModels.data?.used_when_blank?.name;
  const savedOption = installed && optionOf(installed, savedModel, settings.model_runtime);
  const localOptions = installed && [
    { value: "", label: !nodeId ? "Each computer's default" : blank ? `Default: ${blank}` : "No model here can answer" },
    ...(savedModel && !savedOption ? [{ value: savedModel, label: `${savedModel} (not on ${nodeId ? "this computer" : "an online computer"})` }] : []),
    ...installed,
  ];
  // an agent on a computer's own model: the model there, the tools maybe elsewhere
  const ownModel = toolMode && onNode && settings.provider === "ollama";
  const nameOf = (id: string | null) => nodes.data?.find((n) => n.id === id)?.name ?? "that computer";
  const leaves = ownModel && !!nodeModels.data?.runtimes.some((r) => (!settings.model_runtime || r.name === settings.model_runtime) && r.models.some((m) => m.name === savedModel && m.remote));
  const model = savedModel ?? (pickModel ? startModel(modelList) : null);
  // how much it thinks: only the levels this model has
  const chosenModel = account && modelList.find((m) => m.id === model);
  const levels = chosenModel?.effort_levels ?? [];
  const wanted = settings.reasoning_effort ?? null;
  const effort = !account || (chosenModel && wanted && !levels.includes(wanted)) ? null : wanted;
  // whether the agent's model sees web pages; a route can pick another model each time
  const ownVision = nodeModels.data?.runtimes.filter((r) => !settings.model_runtime || r.name === settings.model_runtime).flatMap((r) => r.models).find((m) => m.name === savedModel)?.vision ?? null;
  const accountVision = chosenModel ? chosenModel.capabilities?.["vision"] ?? null : planRun ? true : null;
  const sees = account ? accountVision : ownVision;
  const saysSees = toolMode && (account ? !accountModels.isPending && !!model : ownModel && !!nodeId && !!savedModel && !!nodeModels.data);
  const chooseLocal = (value: string) => {
    const chosen = installed ? installed.find((m) => m.value === value) : undefined;
    setSettings((previous) => ({ ...previous, model: chosen?.model ?? (value || null), model_runtime: chosen?.runtime ?? null }));
  };
  const update = <K extends keyof CliSettings>(key: K, value: CliSettings[K]) => setSettings((previous) => ({ ...previous, [key]: value }));
  const save = useMutation({ mutationFn: async () => {
    if (route.startsWith("account:") && !account) throw new Error("This account is unavailable. Choose another route or account.");
    if (account && !accountIsNodeRun(account) && !model) throw new Error(`Enter the model to use with ${account.label}.`);
    if (toolMode && route === "node" && !ownModel) throw new Error("Agent modes need an account, an LLM route, or a computer's own model. Choose the provider Ollama (local) for that.");
    if (ownModel && !nodeId) throw new Error("Choose the computer that runs the model.");
    if (toolMode && (!agentNode || !folder)) throw new Error("Choose the computer and the folder the agent may work in.");
    if (leaves && !agent.cloud_consent) throw new Error("This model can answer on somebody else's servers: confirm that files the agent reads, and pictures of web pages it opens, may be sent there.");
    if (toolMode && cloud && !agent.cloud_consent) throw new Error("This model runs in the cloud: confirm that files the agent reads, and pictures of web pages it opens, may be sent to the provider.");
    const next: CliSettings = {
      ...settings,
      provider: route === "node" ? settings.provider : "ollama",
      route: route === "node" || account ? null : route,
      llm_account_id: account?.id ?? null,
      model: model || (planRun ? "default" : null),
      reasoning_effort: effort,
      model_runtime: onNode && settings.provider === "ollama" && nodeId && model ? settings.model_runtime ?? null : null,
      knowledge_query: settings.knowledge_query?.trim() || null,
      knowledge_collection: settings.knowledge_collection?.trim() || null,
      agent: toolMode ? { ...agent, node_id: agentNode, workspace: folder } : { ...agent, mode: "chat" },
    };
    await onSave({ name: name.trim(), settings: next, node_id: route === "node" && ["ollama", "anthropic"].includes(next.provider) ? nodeId : null });
  } });

  return <Dialog title={`Settings · ${session.name}`} width={590} onClose={onClose} dismissable={!save.isPending} actions={<><Button variant="text" disabled={save.isPending} onClick={onClose}>Cancel</Button><Button busy={save.isPending} disabled={!name.trim()} onClick={() => save.mutate()}>Save settings</Button></>}>
    <form className="stack-12" onSubmit={(e) => { e.preventDefault(); if (name.trim() && !save.isPending) save.mutate(); }}>
      {!bot && <TextField label="Session name" value={name} onChange={setName} maxLength={60} autoFocus />}
      <SelectField label="Route" value={route} onChange={(value) => { setRoute(value); setSettings((previous) => ({ ...previous, model: null, reasoning_effort: null })); }} disabled={save.isPending} options={[
        ...ROUTES,
        ...(route.startsWith("account:") && !account ? [{ value: route, label: "Unavailable account — choose another" }] : []),
        ...accounts.map((a) => ({ value: `account:${a.id}`, label: `Account: ${a.provider_name} · ${a.label}` })),
      ]} />
      {accountsQuery.isError && <p className="error-text small">Could not load accounts: {friendly(accountsQuery.error)}</p>}
      <SelectField label="Mode" value={agent.mode} onChange={(mode) => setAgent((previous) => ({ ...previous, mode: mode as AgentMode }))} disabled={save.isPending} options={AGENT_MODES.map((m) => ({ value: m.value, label: `${m.label}: ${m.help}` }))} />
      {toolMode && <div className="stack-12 cli-agent-settings">
        {account && accountIsNodeRun(account) && <p className="small muted">Your Claude plan works through JSON tool calls: Lycosa checks each one, asks you where the mode requires it, and runs it on the computer below. Claude Code's own tools stay off. Each step is one Claude Code run on your plan (at most 12 per prompt).</p>}
        <SelectField label="Computer (runs the tools)" value={agentNode ?? ""} onChange={(id) => setAgent((previous) => ({ ...previous, node_id: id || null, workspace: null }))} disabled={save.isPending} options={online.length ? online.map((n) => ({ value: n.id, label: refused(n) ? `${n.name} (not encrypted yet: only its models)` : n.name, disabled: refused(n) })) : [{ value: "", label: nodes.isPending ? "Loading computers…" : "No computer is online" }]} />
        {agentNode && (folders.isPending ? <Spinner small /> : folders.isError ? <p className="error-text small">{friendly(folders.error)}</p> : allowed.length ? <SelectField label="Workspace folder" value={folder ?? ""} onChange={(workspace) => setAgent((previous) => ({ ...previous, workspace }))} disabled={save.isPending} options={allowed.map((w) => ({ value: w, label: displayPath(w) }))} /> : <p className="small muted">No folder is allowed on this computer yet. Add one under Settings → This computer → Local node → Agent workspace folders.</p>)}
        {cloud && <label className="row small"><input type="checkbox" checked={agent.cloud_consent} onChange={(e) => setAgent((previous) => ({ ...previous, cloud_consent: e.target.checked }))} />This model runs in the cloud. Files the agent reads, and pictures of web pages it opens, may be sent to the provider.</label>}
        {leaves && <label className="row small"><input type="checkbox" checked={agent.cloud_consent} onChange={(e) => setAgent((previous) => ({ ...previous, cloud_consent: e.target.checked }))} />This model can answer on somebody else's servers. Files the agent reads, and pictures of web pages it opens, may be sent there.</label>}
      </div>}
      <SelectField label="Provider" value={settings.provider} onChange={(provider) => setSettings((previous) => ({ ...previous, provider, model: null }))} disabled={route !== "node" || save.isPending} options={providers.map((p) => ({ value: p, label: PROVIDER_LABELS[p] ?? p }))} />
      {onNode && <SelectField label={ownModel ? "Computer (runs the model)" : "Computer"} value={nodeId ?? ""} onChange={(id) => setNodeId(id || null)} disabled={save.isPending} options={nodeOptions} />}
      {account ? <p className="small muted">{accountIsNodeRun(account) ? `Runs Claude Code on ${account.node_name ?? "your node"} with your own Claude plan.${pickModel ? "" : " Model: sonnet, opus, haiku, or blank for the plan default."}` : pickModel ? "Runs on this account only. Pick the model to use." : "Runs on this account only. Enter the model to use."}</p> : route !== "node" ? <p className="small muted">The route picks the account and model configured under Settings → Providers.</p> : settings.provider !== "ollama" ? <p className="small muted">This external provider receives your prompt and retrieved context. Configure its key in Settings → Admin → Legacy provider keys.{settings.provider === "openrouter" ? " Enter any OpenRouter model id (for example anthropic/claude-sonnet-5), or leave Model blank to let OpenRouter Auto choose. Usage is billed to your OpenRouter account." : ""}</p> : ownModel ? <WhereItRuns model={nodeId && nameOf(nodeId)} tools={agentNode && nameOf(agentNode)} /> : <p className="small muted">Your selected node runs the model. Auto-select lets Lycosa choose an available node.</p>}
      <div className="cli-settings-row"><SelectField label="Type" value={settings.type ?? "auto"} onChange={(value) => update("type", value === "auto" ? null : value)} options={["auto", "coding", "retrieval", "tool", "vision", "general"].map((value) => ({ value, label: value }))} />{!account && onNode && settings.provider === "ollama" && localOptions ? <SelectField label="Model" value={savedOption ? savedOption.value : settings.model ?? ""} onChange={chooseLocal} disabled={save.isPending} options={localOptions} /> : !account && onNode && (nodeModels.isLoading || nodes.isPending) ? <Spinner small /> : !account ? <TextField label="Model (optional)" value={settings.model ?? ""} onChange={(value) => update("model", value)} /> : accountModels.isPending ? <Spinner small /> : pickModel ? <SelectField label="Model" value={model ?? ""} onChange={(value) => update("model", value || null)} disabled={save.isPending} options={modelOptions} /> : <TextField label="Model" value={settings.model ?? ""} onChange={(value) => update("model", value)} />}</div>
      {levels.length > 0 && <SelectField label="Effort" value={effort ?? ""} onChange={(value) => update("reasoning_effort", (value || null) as Effort | null)} disabled={save.isPending} options={[{ value: "", label: "Default" }, ...levels.map((level) => ({ value: level, label: EFFORT_LABELS[level] }))]} help="How much the model thinks before it answers. More is slower, and uses more of your plan or credit." />}
      {saysSees && <SeesPictures sees={sees} />}
      {account && accountModels.isError && <div className="row small" role="status"><span className="error-text grow">Could not list this account's models: {friendly(accountModels.error)}</span>{modelsProblem && <CredentialAction problem={modelsProblem} />}</div>}
      <SelectField label="Knowledge" value={settings.knowledge_collection ?? ""} onChange={(value) => update("knowledge_collection", value || null)} disabled={save.isPending} options={knowledgeOptions} />
      <TextField label="Knowledge query (optional)" value={settings.knowledge_query ?? ""} onChange={(value) => update("knowledge_query", value)} help={settings.knowledge_collection ? "Leave blank to search the collection for each prompt." : "Searches every collection for this text on each prompt. Leave blank to use no knowledge."} />
      {save.isError && <p className="error-text" role="alert">{friendly(save.error)}</p>}
    </form>
  </Dialog>;
}

/** The model's computer and the tools' computer, and what travels between them. */
function WhereItRuns({ model, tools }: { model: string | null; tools: string | null }) {
  if (!model) return <p className="small muted">Choose the computer whose own model the agent uses. The tools run on the computer you chose above.</p>;
  if (!tools || model === tools) return <p className="small muted">The model and the tools run on {model}. Nothing leaves it.</p>;
  return <p className="small muted">The model runs on {model}. The tools run on {tools}, and only there. Your prompts and the files the agent reads travel to {model} over your network without encryption, so use this only on a network you trust.</p>;
}
