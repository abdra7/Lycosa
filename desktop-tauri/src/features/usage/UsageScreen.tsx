import { useState } from "react";

import { friendly, isApiError } from "../../api/errors";
import { useUsage } from "../../api/queries";
import type { CostKind, UsageDays, UsageSummary, UsageSums } from "../../api/types";
import { Icon } from "../../components/icons";
import { PageHeader, Tabs } from "../../components/page";
import { ProviderIcon } from "../../components/ProviderIcon";
import { SettingsGroup } from "../../components/settings";
import { Banner, Button, IconButton, Segmented, Spinner } from "../../components/ui";
import { costOf, dayName, estimated, full, money, share, short } from "./format";
import "../../styles/settings.css";
import { Legend, UsageChart, type Measure, type Series } from "./UsageChart";

const PERIODS = [7, 30, 90] as const;
const SOURCES: [CostKind, string][] = [
  ["reported", "Billed, reported by the provider"],
  ["own", "From your own prices"],
  ["list", "From public prices"],
  ["plan", "In your plan"],
  ["local", "Your own computer, no bill"],
  ["unknown", "Unknown"],
];

/** What the models used: tokens first, and a cost only where one is known (ADR-079). */
export function UsageScreen() {
  const [days, setDays] = useState<UsageDays>(30);
  const usage = useUsage(days);
  const data = usage.data;
  return <div className="page-middle">
    <PageHeader title="Usage" about={data ? `${dayName(data.first_day)} to ${dayName(data.last_day)}${data.time_zone === "UTC" ? ", days in UTC" : ""}` : "What your plans, keys and own models used."}><IconButton icon="refresh" label="Refresh" busy={usage.isFetching} onClick={() => void usage.refetch()} /></PageHeader>
    <Tabs label="Period" tabs={PERIODS.map((d) => ({ value: String(d), label: `${d} days` }))} value={String(days)} onChange={(d) => setDays(Number(d) as UsageDays)}>
      {usage.isError ? <Banner kind="error"><div className="row wrap">
        <span className="grow">{isApiError(usage.error, 404) ? "This controller is older than this app and can't add up its usage yet. Update Lycosa there." : `Your usage can't be shown: ${friendly(usage.error)}`}</span>
        <Button variant="text" onClick={() => void usage.refetch()}>Retry</Button>
      </div></Banner>
        : !data ? <div className="fill-center"><Spinner /></div>
        : data.totals.requests === 0 ? <div className="card empty-card"><Icon name="usage" size={36} /><h2>Nothing used in these {data.days} days</h2><p className="muted">Ask something in the CLI, with a bot or in a workflow. It is counted here from then on.</p></div>
        // the numbers of the last period stay, paler, until the new ones are there
        : <div className={`usage ${usage.isPlaceholderData ? "usage-old" : ""}`} aria-busy={usage.isPlaceholderData}><Numbers data={data} /></div>}
    </Tabs>
  </div>;
}

/** The three providers with the most tokens and the rest. A provider keeps its
 * color when another period is chosen. */
function useSeries(data: UsageSummary): (Series & { names: string[] })[] {
  const [places, setPlaces] = useState<(string | null)[]>([null, null, null]);
  const first = data.providers.filter((p) => p.tokens > 0).slice(0, 3);
  const kept = places.map((id) => (first.some((p) => p.provider === id) ? id : null));
  for (const p of first) if (!kept.includes(p.provider)) kept[kept.indexOf(null)] = p.provider;
  if (kept.some((id, n) => id !== places[n])) setPlaces(kept);
  const series = kept.flatMap((id) => {
    const p = first.find((one) => one.provider === id);
    return p ? [{ id: p.provider, name: p.name, names: [p.name], providers: [p.provider] }] : [];
  });
  const rest = data.providers.filter((p) => p.tokens > 0 && !first.includes(p));
  if (rest.length) series.push({ id: "", name: rest.length === 1 ? rest[0]!.name : "Other", names: rest.map((p) => p.name), providers: rest.map((p) => p.provider) });
  return series;
}

function Numbers({ data }: { data: UsageSummary }) {
  const [measure, setMeasure] = useState<Measure>("tokens");
  const [by, setBy] = useState<"model" | "day">("model");
  const series = useSeries(data);
  const { totals, sources } = data;
  const active = data.by_day.filter((d) => d.tokens > 0).length;
  const partly = data.details_since !== null && data.details_since > data.first_day;
  const since = partly ? `, since ${dayName(data.details_since!)}` : "";
  const listed = !!(sources.list || sources.plan);

  return <>
    <section className="set-group">
      <h2>Tokens</h2>
      <div className="set-card usage-card">
        <div className="usage-head">
          <div className="grow">
            <p><span className="usage-hero" title={`${full(totals.tokens)} tokens`}>{short(totals.tokens)}</span> <span className="muted">tokens</span></p>
            {totals.cost === null ? <p className="usage-cost">Cost unknown<span className="muted"> · no price is known for these models</span></p>
              : <p className="usage-cost">{money(totals.cost)}<span className="muted">{listed ? " at public API prices *" : ` for ${share(totals.priced_tokens, totals.tokens)} of these tokens`}</span></p>}
          </div>
          <Segmented value={measure} onChange={setMeasure} options={[{ value: "tokens", label: "Tokens" }, { value: "cost", label: "Cost" }]} />
        </div>
        <UsageChart days={data.by_day} series={series} measure={measure} />
        <div className="usage-under"><Legend series={series} /><span className="small muted">{measure === "tokens" ? `${short(active ? totals.tokens / active : 0)} on a day with work` : totals.cost === null ? "No cost is known" : "Only the known costs"}</span></div>
      </div>
      {totals.cost !== null && listed && <p className="small muted">* What {share(totals.priced_tokens, totals.tokens)} of these tokens cost with a normal API key. A plan or a free key costs you less.</p>}
    </section>

    <SettingsGroup title="Your providers">
      {data.providers.map((p) => {
        const cost = costOf(p);
        return <div key={p.provider} className="set-row usage-provider">
          <ProviderIcon provider={p.provider} name={p.name} size={28} />
          <span className="set-name ellipsis" title={p.name}>{p.name}</span>
          <div className="usage-bar" title={`${share(p.tokens, totals.tokens)} of the tokens`}><div style={{ width: `${totals.tokens ? (100 * p.tokens) / totals.tokens : 0}%` }} /></div>
          <span className="num"><b title={`${full(p.tokens)} tokens`}>{short(p.tokens)}</b><span className="small muted"> {[estimated(p), cost.known ? `${cost.text} ${cost.note}` : cost.text === "unknown" ? "cost unknown" : cost.text].filter(Boolean).join(" · ")}</span></span>
        </div>;
      })}
    </SettingsGroup>

    <details className="usage-details">
      <summary><Icon name="chevron" size={16} />More numbers<span className="small muted">each model and day, the cache, and where the costs come from</span></summary>
      <section className="set-group">
        <div className="usage-section-head"><h2 className="grow">Breakdown</h2><Segmented value={by} onChange={setBy} options={[{ value: "model", label: "Model" }, { value: "day", label: "Day" }]} /></div>
        <div className="set-card usage-scroll">{by === "model" ? <Models data={data} /> : <DayTable data={data} />}</div>
      </section>
      <section className="set-group"><h2>What was counted</h2><dl className="set-card usage-facts">
        <Fact name="Requests" value={full(totals.requests)} note={[`${full(totals.failed)} failed`, `${full(totals.stopped)} stopped`, totals.uncounted ? `${full(totals.uncounted)} without a count` : null].filter(Boolean).join(", ")} />
        {data.details_since === null ? <>
          <Fact name="Input" value={short(totals.input)} title={totals.input} note="what the models read" />
          <Fact name="Cached input" value="—" note="not reported" />
        </> : <>
          <Fact name="Cached input" value={short(totals.cached)} title={totals.cached} note={`${share(totals.cached, totals.input_since)} of the input${since}`} />
          <Fact name="New input" value={short(totals.input_since - totals.cached)} title={totals.input_since - totals.cached} note={`not from the cache${since}`} />
        </>}
        <Fact name="Output" value={short(totals.output)} title={totals.output} note={totals.reasoning ? `${partly ? "at least " : ""}${short(totals.reasoning)} of it is reasoning` : "what the models wrote"} />
        <Fact name="Really billed" value={totals.billed === null ? "—" : money(totals.billed)} note={totals.billed === null ? "no provider reported a bill" : `reported by ${totals.billed_by.join(", ")}`} />
      </dl></section>
      <section className="set-group"><h2>Where the costs come from</h2><dl className="set-card usage-facts">
        {SOURCES.filter(([kind]) => kind !== "own" || sources.own).map(([kind, label]) => <div key={kind}><dt>{label}</dt><dd className="num">{share(sources[kind] ?? 0, totals.tokens)}</dd></div>)}
      </dl>
      <p className="small muted">
        Share of the tokens.{data.prices_checked && ` Public prices looked up on ${dayName(data.prices_checked, true)}.`}
        {Object.entries(data.other_currencies).map(([currency, sum]) => ` Not in these costs: ${full(sum)} ${currency} by your own prices.`)}
      </p></section>
    </details>

    <p className="small muted">
      Counted: agents, bots, workflows and plain answers, with your plans, API keys and the models on your computers. Not counted: private agents, because Lycosa keeps nothing about them.
      {partly && ` Costs at public prices, cached and reasoning tokens are counted since ${dayName(data.details_since!)}.`}
      {totals.estimated_tokens > 0 && " Estimated: the model's program gave no count, so Lycosa counted the text."}
    </p>
  </>;
}

const Fact = ({ name, value, note, title }: { name: string; value: string; note: string; title?: number }) =>
  <div><dt>{name}</dt><dd><b title={title === undefined ? undefined : full(title)}>{value}</b><span className="small muted">{note}</span></dd></div>;

function CostCell({ of }: { of: UsageSums }) {
  const cost = costOf(of);
  return (
    <td className="num">
      <span className={cost.known ? undefined : "muted"}>{cost.text}</span>
      <div className="small muted">{cost.note}</div>
    </td>
  );
}

function Models({ data }: { data: UsageSummary }) {
  return (
    <table className="table usage-table">
      <thead>
        <tr>
          <th>Model</th>
          <th className="num">Tokens</th>
          <th className="num">Share</th>
          <th className="num">Cost</th>
        </tr>
      </thead>
      <tbody>
        {data.models.map((m) => (
          <tr key={`${m.provider} ${m.model}`}>
            <td>
              <div className="row">
                <ProviderIcon provider={m.provider} name={m.name} size={24} />
                <div className="usage-model">
                  <div>{m.model === "default" ? "Plan default" : m.model}</div>
                  <div className="small muted">{m.name}</div>
                </div>
              </div>
            </td>
            <td className="num" title={full(m.tokens)}>
              {short(m.tokens)}
              {estimated(m) && <div className="small muted">{estimated(m)}</div>}
            </td>
            <td className="num muted">{share(m.tokens, data.totals.tokens)}</td>
            {m.tokens ? <CostCell of={m} /> : <td className="num muted">no answer</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function DayTable({ data }: { data: UsageSummary }) {
  return (
    <table className="table usage-table">
      <thead>
        <tr>
          <th>Day</th>
          <th className="num">Requests</th>
          <th className="num">Tokens</th>
          <th className="num">Cost</th>
        </tr>
      </thead>
      <tbody>
        {[...data.by_day].reverse().map((d) => (
          <tr key={d.day}>
            <td>{dayName(d.day, true)}</td>
            <td className="num">{d.requests ? full(d.requests) : "—"}</td>
            <td className="num">
              {d.tokens ? full(d.tokens) : "—"}
              {estimated(d) && <div className="small muted">{estimated(d)}</div>}
            </td>
            {d.tokens ? <CostCell of={d} /> : <td className="num">—</td>}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
