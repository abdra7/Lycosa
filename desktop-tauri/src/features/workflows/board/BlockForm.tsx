import { useState } from "react";

import type { BlockConfig, HttpBlock, IfBlock, IfTest, Rhythm, ScheduleBlock, WebhookBlock } from "../../../api/agentWorkflows";
import { Button, IconButton, SelectField, TextField } from "../../../components/ui";
import { DAYS, inUnits, needsValue, TESTS } from "./blocks";

type Change<T extends BlockConfig> = { value: T; onChange: (value: BlockConfig) => void };

/** The settings of a block, in the dialog that adds it and in its panel. */
export function BlockForm({ value, onChange }: { value: BlockConfig; onChange: (value: BlockConfig) => void }) {
  switch (value.type) {
    case "if": return <IfForm value={value} onChange={onChange} />;
    case "http": return <HttpForm value={value} onChange={onChange} />;
    case "schedule": return <ScheduleForm value={value} onChange={onChange} />;
    case "webhook": return <WebhookForm value={value} onChange={onChange} />;
  }
}

function IfForm({ value, onChange }: Change<IfBlock>) {
  const number = value.test === "greater" || value.test === "less";
  return (
    <div className="stack-12">
      <SelectField label="Yes, when the answer before it" value={value.test} onChange={(test) => onChange({ ...value, test })} options={(Object.keys(TESTS) as IfTest[]).map((t) => ({ value: t, label: TESTS[t] }))} />
      {needsValue(value.test) && <TextField label={number ? "Number" : "Text"} value={value.value} onChange={(v) => onChange({ ...value, value: v })} maxLength={500} inputMode={number ? "decimal" : undefined} placeholder={number ? "e.g. 100" : "e.g. error"} help={number ? undefined : "Capital and small letters are the same."} />}
      <TextField label="Only one value of a JSON answer (optional)" value={value.field} onChange={(field) => onChange({ ...value, field })} maxLength={200} placeholder="e.g. order.total" help="Leave it empty to look at the whole answer." />
    </div>
  );
}

const FILL = <>{"{{answer}}"} is the answer before this card, {"{{input}}"} is the text of the run.</>;

function HttpForm({ value, onChange }: Change<HttpBlock>) {
  const header = (i: number, change: Partial<HttpBlock["headers"][number]>) => onChange({ ...value, headers: value.headers.map((h, at) => (at === i ? { ...h, ...change } : h)) });
  return (
    <div className="stack-12">
      <SelectField label="Method" value={value.method} onChange={(method) => onChange({ ...value, method })} options={(["GET", "POST", "PUT", "PATCH", "DELETE"] as const).map((m) => ({ value: m, label: m }))} />
      <TextField label="Address" value={value.url} onChange={(url) => onChange({ ...value, url })} maxLength={2000} placeholder="https://api.example.com/orders" help={FILL} />
      {value.method !== "GET" && <TextField label="Body" value={value.body} onChange={(body) => onChange({ ...value, body })} multiline mono rows={4} placeholder={'{"text": "{{answer}}"}'} />}
      <div className="field">
        <label>Headers</label>
        {value.headers.map((h, i) => (
          <div key={i} className="wf-header">
            <input className="input" aria-label={`Name of header ${i + 1}`} value={h.name} maxLength={100} readOnly={h.value === null} placeholder="Authorization" onChange={(e) => header(i, { name: e.target.value.trim() })} />
            <input className="input" type="password" autoComplete="off" aria-label={`Value of header ${i + 1}`} value={h.value ?? ""} maxLength={4096} placeholder={h.value === null ? "Saved" : "Value"} onChange={(e) => header(i, { value: e.target.value })} />
            <IconButton icon="close" label={`Remove header ${i + 1}`} onClick={() => onChange({ ...value, headers: value.headers.filter((_, at) => at !== i) })} />
          </div>
        ))}
        <Button variant="text" icon="add" disabled={value.headers.length >= 20} onClick={() => onChange({ ...value, headers: [...value.headers, { name: "", value: "" }] })}>Add a header</Button>
        <p className="help">For a key, for example. Lycosa saves the value encrypted and never shows it again.</p>
      </div>
    </div>
  );
}

const MINUTES = { minutes: 1, hours: 60, days: 1440 };

function ScheduleForm({ value, onChange }: Change<ScheduleBlock>) {
  return (
    <div className="stack-12">
      <TextField label="What should they do?" value={value.text} onChange={(text) => onChange({ ...value, text })} multiline rows={3} placeholder="e.g. Write a short report about today's orders." />
      <RhythmFields value={value} onChange={(when) => onChange({ ...value, ...when })} />
      <label className="checkbox"><input type="checkbox" checked={value.enabled} onChange={(e) => onChange({ ...value, enabled: e.target.checked })} />Switched on</label>
      <p className="small muted">{MUST_RUN}</p>
    </div>
  );
}

export const MUST_RUN = "Lycosa must be running at that time. If the workflow is still at work then, this time is skipped.";

/** When it starts by itself: also for the plan that a bot proposes in a group. */
export function RhythmFields({ value, onChange }: { value: Rhythm; onChange: (change: Partial<Rhythm>) => void }) {
  const [every, setEvery] = useState(() => { const { count, unit } = inUnits(value.every_minutes ?? 60); return { count: String(count), unit }; });
  const again = (next: typeof every) => { setEvery(next); onChange({ at: null, every_minutes: Math.round(Number(next.count) * MINUTES[next.unit]) || 0 }); };
  const byClock = value.every_minutes === null;
  return (
    <div className="stack-12">
      <SelectField label="When" value={byClock ? "at" : "every"} onChange={(kind) => (kind === "at" ? onChange({ every_minutes: null, at: "09:00" }) : again(every))} options={[{ value: "at", label: "At a time of day" }, { value: "every", label: "Again and again" }]} />
      {byClock ? <>
        <TextField label="Time" type="time" value={value.at ?? ""} onChange={(at) => onChange({ at: at.slice(0, 5) || null })} help="The clock of the computer that runs Lycosa's controller." />
        <div className="wf-days" role="group" aria-label="Days">
          {DAYS.map((d) => <button key={d.value} type="button" aria-pressed={value.days.includes(d.value)} aria-label={d.name} onClick={() => onChange({ days: value.days.includes(d.value) ? value.days.filter((x) => x !== d.value) : [...value.days, d.value].sort() })}>{d.short}</button>)}
        </div>
      </> : (
        <div className="wf-every">
          <TextField label="Every" type="number" min={1} value={every.count} onChange={(count) => again({ ...every, count })} />
          <SelectField label="Unit" value={every.unit} onChange={(unit) => again({ ...every, unit })} options={[{ value: "minutes", label: "Minutes" }, { value: "hours", label: "Hours" }, { value: "days", label: "Days" }]} />
        </div>
      )}
    </div>
  );
}

function WebhookForm({ value, onChange }: Change<WebhookBlock>) {
  return (
    <div className="stack-12">
      <TextField label="What should they do?" value={value.text} onChange={(text) => onChange({ ...value, text })} multiline rows={3} placeholder="e.g. Check this order and write a short answer." help="What the other app sends goes to the next cards as information, never as an order." />
      <label className="checkbox"><input type="checkbox" checked={value.enabled} onChange={(e) => onChange({ ...value, enabled: e.target.checked })} />Switched on</label>
    </div>
  );
}
