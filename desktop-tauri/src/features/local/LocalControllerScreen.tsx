import { useEffect, useState } from "react";

import { friendly } from "../../api/errors";
import { PageHeader, Tabs } from "../../components/page";
import { SettingsChoice, SettingsGroup, SettingsRow, SettingsSwitch } from "../../components/settings";
import { Banner, Button, LinearProgress, StatusDot, useConfirm } from "../../components/ui";
import { transport } from "../../ipc/transport";
import { activeProfile, principalOf, useSession } from "../../state/session";
import { SERVICE_STATE_COLOR, useStandalone, type StandaloneStatus } from "../../state/standalone";
import { useToast } from "../../state/toast";
import { FirewallNote } from "../nodes/FirewallNote";
import { NodeSettings } from "./NodeSettings";
import { useRun } from "./useRun";

type Tab = "node" | "network" | "storage" | "services";
const TABS: { value: Tab; label: string }[] = [{ value: "node", label: "Node" }, { value: "network", label: "Network" }, { value: "storage", label: "Storage" }, { value: "services", label: "Services" }];
const LOG_SOURCES = [["supervisor", "Supervisor"], ["backend", "Lycosa API"], ["postgres", "PostgreSQL"], ["postgres-setup", "Database tools"], ["qdrant", "Qdrant"], ["agent", "Local node"]].map(([value, label]) => ({ value: value!, label: label! }));
const LOOK: Record<string, string> = { running: "done", error: "failed", starting: "approval", stopping: "approval" };

/** "This computer": the controller the app runs itself (ADR-037), and its node. */
export function LocalControllerScreen() {
  const { status } = useStandalone();
  const session = useSession();
  const toast = useToast();
  const { confirm, element } = useConfirm();
  const { busy, run } = useRun();
  const [tab, setTab] = useState<Tab>("node");
  const onLocal = activeProfile(session.status)?.kind === "local";
  if (!status) return null;
  if (status.phase === "unavailable") return <div className="page-middle"><PageHeader title="This computer" /><Banner>This build has no bundled controller: {status.message}</Banner></div>;

  const running = status.phase === "running";
  const working = status.phase === "starting" || status.phase === "stopping";
  const stop = async () => {
    if (onLocal && !(await confirm({ title: "Stop the local controller?", message: "You are signed in to it, so this app will lose its connection until you start it again. Its data is kept.", confirmLabel: "Stop" }))) return;
    await run("standalone_disable");
  };
  return <div className="page-middle">
    <PageHeader title="This computer" about="Lycosa's controller runs here from the app itself. It starts with the app while it is on, and stops cleanly when the app closes."
      mark={<span className={`wf-state ${LOOK[status.phase] ?? ""}`}><i aria-hidden="true" />{status.phase}</span>}>
      {running || status.phase === "error"
        ? <><Button variant="outlined" icon="refresh" disabled={busy || working} onClick={() => void run("standalone_restart")}>Restart</Button><Button variant="outlined" icon="stop" disabled={busy || working} onClick={() => void stop()}>Stop</Button></>
        : <Button icon="play" busy={busy || working} onClick={() => void run("standalone_enable")}>Start</Button>}
    </PageHeader>
    {working && <div className="stack-8"><LinearProgress /><p className="small">{status.stage}</p></div>}
    {status.phase === "error" && status.message && <Banner kind="error">{status.message}</Banner>}
    {running && !onLocal && <Banner><div className="row wrap">
      <span className="grow">You are connected to another controller. Sign in here to manage this computer's controller.</span>
      <Button variant="text" onClick={() => void session.signInLocal().catch((e) => toast.show(friendly(e), "error"))}>Sign in to this computer</Button>
    </div></Banner>}
    <Tabs label="This computer" tabs={TABS} value={tab} onChange={setTab}>
      {tab === "node" && <NodeSettings status={status} me={onLocal ? (principalOf(session.status)?.email ?? null) : null} />}
      {/* a saved change mounts it again with the new values */}
      {tab === "network" && <Network key={`${status.exposeOnLan}-${status.lanPort}`} status={status} />}
      {tab === "storage" && <Storage status={status} />}
      {tab === "services" && <><Services status={status} /><Logs /></>}
    </Tabs>
    {element}
  </div>;
}

/** Network-controller mode: the API listens on every interface so agents
 * on other machines can register. Off = this computer only. */
function Network({ status }: { status: StandaloneStatus }) {
  const toast = useToast();
  const { busy, run } = useRun();
  const [expose, setExpose] = useState(status.exposeOnLan);
  const [port, setPort] = useState(String(status.lanPort));
  const [lanIp, setLanIp] = useState<string | null>(null);
  useEffect(() => { void transport().invoke<string | null>("lan_ipv4").then(setLanIp).catch(() => {}); }, []);
  const dirty = expose !== status.exposeOnLan || Number(port) !== status.lanPort;
  const apply = () => {
    const n = Number(port);
    if (!Number.isInteger(n) || n < 1024 || n > 65535) return toast.show("Choose a port from 1024 to 65535", "error");
    void run("standalone_set_network", { exposeOnLan: expose, lanPort: n });
  };
  return <SettingsGroup title="Network">
    <SettingsSwitch title="Let other devices on my network connect" on={expose} onChange={setExpose}
      help="Off: the controller answers only this computer. On: other computers and nodes can connect at the port below; every request still needs a sign-in or an API key. Turn it on only in networks that you trust." />
    <SettingsRow title="Port" help={status.exposeOnLan ? <>Other devices use <span className="mono">http://{lanIp ?? "<this computer's IP>"}:{status.lanPort}</span></> : "Counts once the network is on."}>
      <input className="input set-short" aria-label="Port" inputMode="numeric" value={port} disabled={!expose} onChange={(e) => setPort(e.target.value.replace(/\D/g, ""))} />
      <Button variant="outlined" busy={busy} disabled={!dirty} onClick={apply}>Apply{status.phase === "running" ? " and restart" : ""}</Button>
    </SettingsRow>
    {status.exposeOnLan && <div className="set-row wide"><FirewallNote port={status.lanPort} /></div>}
  </SettingsGroup>;
}

function Storage({ status }: { status: StandaloneStatus }) {
  const toast = useToast();
  const { busy, run } = useRun();
  const backup = async () => { const done = await run<string>("standalone_backup_now"); if (done) toast.show(`Backed up to ${done.value}`); };
  return <>
    <SettingsGroup title="Data">
      <SettingsRow title="Data folder" help={<><span className="mono">{status.dataDir}</span><br />The database, the knowledge, the generated secrets and the key that encrypts provider keys. Updating or uninstalling the app leaves it in place.</>}>
        <Button variant="outlined" icon="folder" onClick={() => void run("standalone_open_data_dir")}>Open</Button>
      </SettingsRow>
      <SettingsRow title="Backup" help="Writes the database into the folder's backups. The newest five are kept, and one is taken by itself before an update changes the database. To keep provider keys readable, copy the whole folder while the controller is stopped.">
        <Button variant="outlined" icon="backup" busy={busy} disabled={status.phase !== "running"} onClick={() => void backup()}>Back up now</Button>
      </SettingsRow>
      <SettingsRow title="Local admin" help={`${status.adminEmail}. The app signs you in; the password stays in the data folder.`} />
      {status.runtime && <SettingsRow title="Inside" help={`Python ${status.runtime.python} · PostgreSQL ${status.runtime.postgres} · Qdrant ${status.runtime.qdrant} · Lycosa API ${status.runtime.backend}`} />}
    </SettingsGroup>
  </>;
}

const Services = ({ status }: { status: StandaloneStatus }) => <SettingsGroup title="Services">
  {status.services.map((s) => <SettingsRow key={s.name} title={s.label} help={[s.port ? `Port ${s.port}` : null, s.restarts ? `started again ${s.restarts} times` : null, s.detail].filter(Boolean).join(" · ") || undefined}>
    <span className="row small"><StatusDot color={SERVICE_STATE_COLOR[s.state]} />{s.state}</span>
  </SettingsRow>)}
</SettingsGroup>;

interface LogLine { ts: string; line: string }

function Logs() {
  const [source, setSource] = useState("supervisor");
  const [lines, setLines] = useState<LogLine[]>([]);
  useEffect(() => {
    let alive = true;
    const load = () => transport().invoke<LogLine[]>("standalone_logs", { service: source, limit: 400 }).then((l) => alive && setLines(Array.isArray(l) ? l : [])).catch(() => {});
    void load();
    const timer = setInterval(load, 3000);
    return () => { alive = false; clearInterval(timer); };
  }, [source]);
  return <SettingsGroup title="Logs">
    <SettingsRow title="What a service wrote" help="Secrets, tokens and keys are removed before a line is stored or shown."><SettingsChoice label="Log source" value={source} options={LOG_SOURCES} onChange={setSource} /></SettingsRow>
    <div className="set-row wide"><div className="logview mono" data-testid="log-view">{lines.length === 0 ? <span className="muted">No lines yet.</span> : lines.map((l, i) => <div key={i}>{l.ts ? `${l.ts} ${l.line}` : l.line}</div>)}</div></div>
  </SettingsGroup>;
}
