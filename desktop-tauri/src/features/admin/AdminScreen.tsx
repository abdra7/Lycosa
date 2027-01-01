import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { localTime } from "../../api/format";
import { useApiKeys, useAuditLogs } from "../../api/queries";
import { auditActor, type ApiKeyInfo } from "../../api/types";
import { PageHeader, Tabs } from "../../components/page";
import { SettingsGroup, SettingsRow } from "../../components/settings";
import { Button, Dialog, IconButton, LinearProgress, Spinner, useConfirm } from "../../components/ui";
import { usePrincipal } from "../../state/session";
import { useToast } from "../../state/toast";
import { PROVIDER_LABELS } from "../tasks/providerLabels";

type Tab = "keys" | "log";
const TABS: { value: Tab; label: string }[] = [{ value: "keys", label: "API keys" }, { value: "log", label: "Audit log" }];

export function AdminScreen() {
  const principal = usePrincipal();
  const queries = useQueryClient();
  const [legacy, setLegacy] = useState(false);
  const [tab, setTab] = useState<Tab>("keys");
  if (principal.role !== "admin") return <div className="fill-center muted">This section requires the admin role.</div>;
  const refresh = () => { for (const key of ["audit-logs", "api-keys"]) void queries.invalidateQueries({ queryKey: [key] }); };
  return <div className={`page-middle ${tab === "log" ? "wide" : ""}`}>
    <PageHeader title="Admin" about="The keys that computers and programs use for Lycosa itself, and a record of what happened."><IconButton icon="refresh" label="Refresh" onClick={refresh} /></PageHeader>
    <Tabs label="Admin" tabs={TABS} value={tab} onChange={setTab}>
      {tab === "keys" ? <>
        <ApiKeys />
        {/* not "Providers": that is the page for the accounts of models */}
        <SettingsGroup title="Older settings"><SettingsRow title="Legacy provider keys" help="Keys of model providers for the whole controller, from before the page Providers."><Button variant="outlined" icon="key" onClick={() => setLegacy(true)}>Legacy provider keys</Button></SettingsRow></SettingsGroup>
      </> : <AuditLog />}
    </Tabs>
    {legacy && <LegacyKeysDialog onClose={() => setLegacy(false)} />}
  </div>;
}

function ApiKeys() {
  const keys = useApiKeys();
  const queries = useQueryClient();
  const toast = useToast();
  const { confirm, element } = useConfirm();
  const [old, setOld] = useState(false);
  const revoke = async (key: ApiKeyInfo) => {
    if (!(await confirm({ title: `Revoke ${key.name}?`, message: "Anything using this key stops working at once; a node using it is cut off until it gets a new key. This cannot be undone.", confirmLabel: "Revoke", danger: true }))) return;
    try {
      await api.revokeApiKey(key.id);
      for (const k of ["api-keys", "audit-logs"]) void queries.invalidateQueries({ queryKey: [k] });
      toast.show(`Revoked ${key.name}`);
    } catch (e) { toast.show(friendly(e), "error"); }
  };
  if (keys.isPending) return <div className="fill-center"><Spinner /></div>;
  if (keys.isError) return <p className="error-text">Failed: {friendly(keys.error)}</p>;
  const [live, gone] = [keys.data.filter((k) => !k.revoked_at), keys.data.filter((k) => k.revoked_at)];
  const row = (k: ApiKeyInfo) => <SettingsRow key={k.id} title={k.name} help={[`${k.key_prefix}…`, k.revoked_at ? "revoked" : null, k.node_id ? "bound to a node" : null, k.last_used_at ? `last used ${localTime(k.last_used_at)}` : "never used"].filter(Boolean).join(" · ")}>
    {!k.revoked_at && <Button variant="outlined" onClick={() => void revoke(k)}>Revoke</Button>}
  </SettingsRow>;
  return <>
    <SettingsGroup title="API keys">{live.length ? live.map(row) : <SettingsRow title="No API keys" />}</SettingsGroup>
    {gone.length > 0 && (old ? <SettingsGroup title="Revoked">{gone.map(row)}</SettingsGroup> : <div><Button variant="text" onClick={() => setOld(true)}>Show {gone.length} revoked</Button></div>)}
    {element}
  </>;
}

function AuditLog() {
  const logs = useAuditLogs();
  if (logs.isPending) return <div className="fill-center"><Spinner /></div>;
  if (logs.isError) return <p className="error-text">Failed: {friendly(logs.error)}</p>;
  if (!logs.data.length) return <p className="muted">No audit entries.</p>;
  return <div className="set-card admin-log"><table className="table">
    <thead><tr>{["Time", "Action", "Actor", "Resource", "IP"].map((h) => <th key={h}>{h}</th>)}</tr></thead>
    <tbody>{logs.data.map((entry, i) => <tr key={`${entry.created_at}-${i}`}><td className="nowrap">{localTime(entry.created_at)}</td><td>{entry.action}</td><td>{auditActor(entry)}</td><td>{entry.resource_type ?? "—"}</td><td>{entry.ip_address ?? "—"}</td></tr>)}</tbody>
  </table></div>;
}

/** Controller-wide keys of the older provider route (ADR-029). Exceptions
 * from credential-bearing calls are never rendered. */
function LegacyKeysDialog({ onClose }: { onClose: () => void }) {
  const catalog = useQuery({ queryKey: ["providers-catalog"], queryFn: api.providerCatalog, retry: false });
  const providers = catalog.data?.length
    ? catalog.data.filter((p) => p["execution_mode"] === "cloud").map((p) => String(p["name"]))
    : Object.keys(PROVIDER_LABELS).filter((p) => p !== "ollama");
  const [provider, setProvider] = useState("openrouter");
  const [storage, setStorage] = useState("session");
  const [key, setKey] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  const act = async (action: "save" | "delete" | "status") => {
    setBusy(true);
    setMessage("");
    try {
      if (action === "save") {
        await api.saveLegacyProviderKey(provider, key, storage);
        setKey("");
      } else if (action === "delete") {
        await api.deleteLegacyProviderKey(provider, storage);
      }
      const list = await api.listLegacyProviders();
      const selected = list.find((p) => p["name"] === provider);
      setMessage(
        selected?.["credential_configured"] === true
          ? "Key configured (not yet validated). Use a CLI session to test the model."
          : "No key configured.",
      );
    } catch {
      setMessage(
        "Operation failed. Check controller access, HTTPS/loopback URL, and storage support. Session mode requires one worker; vault mode requires a controller OS vault.",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="Legacy provider keys"
      onClose={onClose}
      width={600}
      actions={
        <>
          <Button variant="text" disabled={busy} onClick={() => void act("status")}>
            Check status
          </Button>
          <Button variant="text" disabled={busy} onClick={() => void act("delete")}>
            Remove selected key
          </Button>
          <Button disabled={busy} onClick={() => void act("save")}>
            Save key
          </Button>
          <Button variant="text" disabled={busy} onClick={onClose}>
            Close
          </Button>
        </>
      }
    >
      <div className="stack-12">
        <p>
          Controller-wide keys for the provider route in CLI session settings. To connect accounts, pick
          models and set routing, use the Providers section instead.
        </p>
        <p className="small muted">
          Cloud providers require administrator-enabled model policies and credentials. New adapters run on the controller;
          Anthropic retains its trusted-agent route. Bedrock and Vertex AI may instead use configured workload identity.
          Phantom never uses cloud providers.
        </p>
        <label className="field">
          <span className="small muted">Provider</span>
          <select
            className="select"
            value={provider}
            disabled={busy}
            onChange={(e) => {
              setProvider(e.target.value);
              setStorage("session");
              setKey("");
              setMessage("");
            }}
          >
            {providers.map((p) => (
              <option key={p} value={p}>
                {PROVIDER_LABELS[p] ?? p}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span className="small muted">Storage</span>
          <select className="select" value={storage} disabled={busy} onChange={(e) => setStorage(e.target.value)}>
            <option value="session">Controller memory (until restart)</option>
            <option value="vault">Controller OS credential vault</option>
          </select>
        </label>
        <label className="field">
          <span className="small muted">API key</span>
          <input className="input" type="password" value={key} disabled={busy} autoComplete="off" onChange={(e) => setKey(e.target.value)} />
        </label>
        <p className="small muted">
          Saving authorizes permitted controller users to use this provider. Session storage is temporary and single-worker
          only. Removing a session key can reveal an existing vault key; Check status shows effective availability.
        </p>
        <p className="small muted">
          These are API keys, not subscriptions: Claude Pro / ChatGPT Plus sign-in does not work here. To use a Claude Pro
          or Max plan, connect it under Settings → Providers → Claude subscription.
        </p>
        {busy && <LinearProgress />}
        {message && <p>{message}</p>}
      </div>
    </Dialog>
  );
}
