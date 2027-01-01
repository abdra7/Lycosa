import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { friendly } from "../../api/errors";
import { useLlmAccounts, useLlmProviders, useLlmRouting } from "../../api/queries";
import { providerGroup, routeFor, type LlmAccount, type LlmProvider, type LlmRouting, type ProviderGroup, type RouteEntry } from "../../api/types";
import { Icon } from "../../components/icons";
import { PageHeader, Tabs } from "../../components/page";
import { PanelSearch } from "../../components/panel";
import { SettingsGroup, SettingsRow } from "../../components/settings";
import { Button, IconButton, Spinner } from "../../components/ui";
import { useIsAdmin } from "../../state/session";
import { fitsWords } from "../settings/pages";
import { PromptTestDialog, RoutingDialog } from "./LlmDialogs";
import { ProviderRow } from "./ProviderRow";

const TABS: { value: ProviderGroup; label: string; title: string; help: string }[] = [
  { value: "plans", label: "Subscriptions", title: "Your subscriptions", help: "Plans that you already pay for, with their own sign-in or key." },
  { value: "cloud", label: "API keys", title: "API keys", help: "Each call is billed by the provider to your own account there." },
  { value: "network", label: "Local", title: "On this computer and your network", help: "Nothing that you write leaves your network." },
];
/** The plans that stand first, connected or not (his choice, mockup 08). */
const FIRST = ["claude_subscription", "chatgpt", "zai_coding"];
/** One with a key and no sign-in: the box for it stands in its line. */
const KEY_HERE = "zai_coding";

/** Providers: connect accounts, test them, browse models, set the default
 * model and fallback routes (ADR-031). */
export function ProvidersScreen() {
  const providers = useLlmProviders();
  const accounts = useLlmAccounts();
  const routing = useLlmRouting();
  const isAdmin = useIsAdmin();
  const queries = useQueryClient();
  const [dialog, setDialog] = useState<"test" | "routing" | null>(null);
  const [tab, setTab] = useState<ProviderGroup>("plans");
  const [words, setWords] = useState("");
  const [more, setMore] = useState<ReadonlySet<ProviderGroup>>(new Set());
  const refresh = () => void queries.invalidateQueries({ queryKey: ["llm"] });
  const error = providers.error ?? accounts.error;
  const all = providers.data ?? [];
  const mine = accounts.data ?? [];
  const has = (p: LlmProvider) => mine.some((a) => a.provider === p.id);
  const rank = (p: LlmProvider) => (FIRST.includes(p.id) ? FIRST.indexOf(p.id) : has(p) ? FIRST.length : FIRST.length + 1);
  const ordered = [...all].sort((a, b) => rank(a) - rank(b) || a.display_name.localeCompare(b.display_name));
  const row = (p: LlmProvider) => <ProviderRow key={p.id} provider={p} accounts={mine.filter((a) => a.provider === p.id)} isAdmin={isAdmin} here={p.id === KEY_HERE} onChanged={refresh}
    // Pro and Max plans have no API access; the plan has a line of its own
    hint={p.id === "anthropic" && all.some((o) => o.id === "claude_subscription") ? "Claude Pro and Max have no API access. Use the Claude subscription instead: it runs Claude Code on your own computer with your plan." : undefined} />;
  const found = ordered.filter((p) => fitsWords(words, p.display_name, p.id, ...(p.notes ?? [])));
  const searching = !!words.trim();

  const body = (group: (typeof TABS)[number]) => {
    const here = ordered.filter((p) => providerGroup(p) === group.value);
    const first = here.filter((p) => has(p) || FIRST.includes(p.id));
    const rest = here.filter((p) => !first.includes(p));
    const open = more.has(group.value) || !first.length;
    return <>
      <p className="muted">{group.help}</p>
      {first.length > 0 && <SettingsGroup title={group.title}>{first.map(row)}</SettingsGroup>}
      {rest.length > 0 && !open && <button type="button" className="prov-rest" onClick={() => setMore(new Set([...more, group.value]))}>
        <strong>Show more providers</strong><span className="muted ellipsis">{rest.length} more · {rest.slice(0, 4).map((p) => p.display_name).join(", ")}{rest.length > 4 ? "…" : ""}</span><Icon name="chevron" size={16} />
      </button>}
      {rest.length > 0 && open && <SettingsGroup title={first.length ? "More providers" : group.title}>{rest.map(row)}</SettingsGroup>}
      {!here.length && <p className="muted">There is none of this kind.</p>}
    </>;
  };

  return <div className="page-middle">
    <PageHeader title="Providers" about="Your plans first, and everything else one click away. Agents never see a key: the controller keeps them encrypted.">
      <Button variant="outlined" icon="science" onClick={() => setDialog("test")}>Test a route</Button>
      <IconButton icon="refresh" label="Refresh" onClick={refresh} />
    </PageHeader>
    <PanelSearch inPage label={all.length ? `Search all ${all.length} providers` : "Search providers"} value={words} onChange={setWords} />
    {error ? <p className="error-text">Failed to load providers: {friendly(error)}</p>
      : !providers.data || !accounts.data ? <div className="fill-center"><Spinner /></div>
      : searching ? (found.length ? <SettingsGroup title={found.length === 1 ? "1 provider found" : `${found.length} providers found`}>{found.map(row)}</SettingsGroup> : <p className="muted" role="status">No provider matches “{words.trim()}”.</p>)
      : <Tabs label="Kinds of providers" tabs={TABS} value={tab} onChange={setTab}>{body(TABS.find((t) => t.value === tab)!)}</Tabs>}
    <SettingsGroup title="The usual model"><DefaultRoute routing={routing.data} accounts={mine} onChange={mine.length && routing.data ? () => setDialog("routing") : undefined} /></SettingsGroup>
    {dialog === "test" && <PromptTestDialog onClose={() => setDialog(null)} />}
    {dialog === "routing" && accounts.data && routing.data && <RoutingDialog accounts={accounts.data} routing={routing.data} isAdmin={isAdmin} onClose={(changed) => { setDialog(null); if (changed) refresh(); }} />}
  </div>;
}

function DefaultRoute({ routing, accounts, onChange }: { routing: LlmRouting | undefined; accounts: LlmAccount[]; onChange?: () => void }) {
  const route = routeFor(routing, "default", "personal") ?? routeFor(routing, "default", "deployment");
  const describe = (e: RouteEntry) => {
    const a = accounts.find((x) => x.id === e.account_id);
    return a ? `${a.provider_name} · ${a.label} · ${e.model}` : `(removed account) · ${e.model}`;
  };
  const first = route?.chain[0];
  const rest = route?.chain.slice(1).map(describe) ?? [];
  return <SettingsRow title={first ? describe(first) : "No default model yet"}
    help={route ? [route.scope === "deployment" ? "For everyone on this controller" : "Your default", rest.length ? `then ${rest.join(", then ")}` : null].filter(Boolean).join(" · ") : "Connect an account, then choose a model under its Models or here."}>
    <Button variant="outlined" icon="route" disabled={!onChange} onClick={onChange}>Routing &amp; fallback</Button>
  </SettingsRow>;
}
