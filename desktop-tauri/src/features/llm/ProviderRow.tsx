import { useState } from "react";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { accountIsActive, accountIsNodeRun, accountIsShared, providerIsNodeRun, providerTakesBaseUrl, type LlmAccount, type LlmProvider } from "../../api/types";
import { Icon } from "../../components/icons";
import { MenuButton, type MenuItem } from "../../components/menu";
import { ProviderIcon } from "../../components/ProviderIcon";
import { Banner, Button, Chip, Dialog, Spinner, StatusDot, useConfirm } from "../../components/ui";
import { openProviderPage } from "../../ipc/links";
import { useToast } from "../../state/toast";
import { accessText, credentialNote, probeMessage } from "./accountText";
import { ClaudeSubscriptionDialog } from "./ClaudeSubscriptionDialog";
import { ConnectAccountDialog } from "./ConnectAccountDialog";
import { CapabilityChips, ModelsDialog } from "./LlmDialogs";
import { PlanKey } from "./PlanKey";
import { UpdateKeyDialog } from "./UpdateKey";

const broken = (a: LlmAccount) => a.credential_status === "invalid" || a.credential_status === "missing";
const faulty = (a: LlmAccount) => accountIsActive(a) && (broken(a) || a.api_access === "unavailable");

/** Whether one can use it, in two words. */
function StateChip({ accounts }: { accounts: LlmAccount[] }) {
  const on = accounts.filter(accountIsActive);
  const [look, says] = !accounts.length ? ["", "Not connected"] : !on.length ? ["", "Switched off"] : on.every(faulty) ? ["failed", "Needs a look"] : on.some(faulty) ? ["approval", "One needs a look"] : on.every((a) => a.api_access === "unknown") ? ["approval", "Not tested yet"] : ["done", "Connected"];
  return <span className={`wf-state ${look}`}><i aria-hidden="true" />{says}</span>;
}

/** One provider in a line, and below it what belongs to it when it is open. `here`: its key is
 * asked for in the line itself. */
export function ProviderRow({ provider, accounts, isAdmin, here, hint, onChanged }: { provider: LlmProvider; accounts: LlmAccount[]; isAdmin: boolean; here?: boolean; /** What people often expect of it, and isn't so. */ hint?: string; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const toast = useToast();
  const go = (url: string) => void openProviderPage(url).catch((e) => toast.show(friendly(e), "error"));
  const connected = accounts.length > 0;
  const about = connected ? accounts.map((a) => a.label).join(", ") : provider.notes?.[0] ?? provider.billing_label ?? "";
  const done = (added: boolean) => { setConnecting(false); if (added) { onChanged(); setOpen(true); } };
  return <section className="prov" aria-label={provider.display_name}>
    <div className="prov-line">
      <ProviderIcon provider={provider.id} name={provider.display_name} size={38} />
      <div className="set-what">
        <h3 className="set-name">{provider.display_name}</h3>
        {about && <p className="small muted">{about}</p>}
        {provider.free_may_train_label && <Chip small title={provider.data_notice ?? undefined}>{provider.free_may_train_label}</Chip>}
        {accounts.map(credentialNote).filter(Boolean).slice(0, 1).map((note) => <p key={note} className="small error-text" role="status">{note}</p>)}
      </div>
      <div className="set-choice">
        <StateChip accounts={accounts} />
        {!connected && !here && <Button variant="outlined" onClick={() => setConnecting(true)}>Connect</Button>}
        <button type="button" className={connected ? "btn btn-outlined" : "icon-btn"} aria-expanded={open} aria-label={`${connected ? "Manage" : "About"} ${provider.display_name}`} title={connected ? undefined : "More about it"} onClick={() => setOpen(!open)}>{connected && "Manage"}<span className={open ? "turned" : ""}><Icon name="chevron" size={16} /></span></button>
      </div>
    </div>
    {here && !connected && <PlanKey provider={provider} onPage={go} onChanged={onChanged} />}
    {open && <div className="prov-more">
      {accounts.map((a) => <AccountRow key={a.id} account={a} provider={provider} isAdmin={isAdmin} onChanged={onChanged} />)}
      {hint && <p className="small muted">{hint}</p>}
      {(connected ? provider.notes ?? [] : (provider.notes ?? []).slice(1)).map((n) => <p key={n} className="small muted">{n}</p>)}
      <DataNotice provider={provider} onPage={go} />
      <CapabilityChips capabilities={provider.capabilities ?? {}} />
      <p className="small muted">{[provider.billing_label, provider.personal_only ? "For one person only" : null, provider.verified_date ? `Address checked against the provider's docs on ${provider.verified_date}` : null].filter(Boolean).join(" · ")}</p>
      <div className="row wrap">
        {connected && <Button variant="text" icon="add" onClick={() => setConnecting(true)}>Add account</Button>}
        {provider.key_url && <Button variant="text" icon="key" onClick={() => go(provider.key_url!)}>Get a key</Button>}
        {provider.docs_url && <Button variant="text" icon="info" onClick={() => go(provider.docs_url)}>Docs</Button>}
      </div>
    </div>}
    {connecting && (providerIsNodeRun(provider) ? <ClaudeSubscriptionDialog provider={provider} onClose={done} /> : <ConnectAccountDialog provider={provider} isAdmin={isAdmin} onClose={done} />)}
  </section>;
}

/** What the provider does with what one sends, and where it says so. */
export function DataNotice({ provider, onPage }: { provider: LlmProvider; onPage: (url: string) => void }) {
  return provider.data_notice ? <Banner kind="warning">{provider.data_notice}{" "}{provider.data_source && <button type="button" className="link-button" onClick={() => onPage(provider.data_source!)}>Provider's terms</button>}</Banner> : null;
}

function AccountRow({ account: a, provider, isAdmin, onChanged }: { account: LlmAccount; provider: LlmProvider; isAdmin: boolean; onChanged: () => void }) {
  const toast = useToast();
  const { confirm, element } = useConfirm();
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const [window, setWindow] = useState<"models" | "key" | null>(null);
  const attempt = async (what: () => Promise<unknown>) => { try { await what(); onChanged(); } catch (e) { toast.show(friendly(e), "error"); } };
  const test = async () => { setBusy(true); await attempt(async () => setResult(probeMessage(a, await api.testLlmAccount(a.id)))); setBusy(false); };
  const disconnect = async () => {
    const message = accountIsNodeRun(a) ? "The connection is removed from every route. Claude Code on the node stays signed in; run `claude auth logout` there to sign it out."
      : a.auth_method === "oauth_subscription" ? "Lycosa signs out of the plan, deletes the stored sign-in and removes the account from every route."
      : "The stored credential is deleted and the account is removed from every route. Revoke the key at the provider as well.";
    if (await confirm({ title: `Disconnect ${a.label}?`, message, confirmLabel: "Disconnect", danger: true })) await attempt(() => api.disconnectLlmAccount(a.id));
  };
  const details = [
    accountIsShared(a) ? "Shared" : a.mine ? "Personal" : "Another user's", a.is_local ? "Local" : null, a.auth_method === "oauth_pkce" ? "Signed in" : null,
    accountIsNodeRun(a) ? `Runs on ${a.node_name ?? "a removed node"}` : null, !accountIsActive(a) ? "Switched off" : null, accessText(a),
  ].filter(Boolean).join(" · ");
  const note = credentialNote(a);
  const more: MenuItem[] = [
    ...(a.manageable ? [{ icon: accountIsActive(a) ? "pause" : "play", label: accountIsActive(a) ? "Switch off" : "Switch on", run: () => void attempt(() => api.updateLlmAccount(a.id, { status: accountIsActive(a) ? "disabled" : "active" })) }] : []),
    ...(a.manageable || isAdmin ? [{ icon: "delete", label: "Disconnect…", danger: true, run: () => void disconnect() }] : []),
  ];
  return <div className="prov-account">
    <StatusDot color={!accountIsActive(a) ? "var(--text-2)" : faulty(a) ? "var(--error)" : a.api_access === "available" ? "var(--success)" : "var(--warning)"} />
    <div className="set-what">
      <p className="set-name">{a.label}</p>
      <p className="small muted pre-wrap">{[details, note ? null : a.last_test_detail || null, providerTakesBaseUrl(provider) ? a.base_url : null].filter(Boolean).join("\n")}</p>
    </div>
    <div className="set-choice">
      {busy && <Spinner small />}
      {a.usable && <><Button variant="text" disabled={busy} onClick={() => void test()}>Test</Button><Button variant="text" onClick={() => setWindow("models")}>Models</Button></>}
      {a.manageable && a.credential_fix === "update_key" && <Button variant={broken(a) ? "tonal" : "text"} onClick={() => setWindow("key")}>Update key</Button>}
      {more.length > 0 && <MenuButton label={`More for ${a.label}`} title="More" groups={[more]} />}
    </div>
    {result !== null && <Dialog title={`Test · ${a.label}`} onClose={() => setResult(null)} width={480} actions={<Button variant="text" onClick={() => setResult(null)}>Close</Button>}><p className="pre-wrap">{result}</p></Dialog>}
    {window === "models" && <ModelsDialog account={a} onClose={() => setWindow(null)} />}
    {window === "key" && <UpdateKeyDialog account={a} provider={provider} onClose={(updated) => { setWindow(null); if (updated) onChanged(); }} />}
    {element}
  </div>;
}
