import { useState, type ReactNode } from "react";

import type { CliSession } from "../../api/cli";
import { localTime } from "../../api/format";
import { Icon } from "../../components/icons";
import { Button, Dialog, Segmented } from "../../components/ui";

const PRESETS = [100_000, 250_000, 500_000, 1_000_000];
/** 312k, 1M, 950. */
export const short = (tokens: number) => (tokens >= 1_000_000 ? `${(tokens / 1_000_000).toLocaleString("en-US", { maximumFractionDigits: 1 })}M` : tokens >= 1_000 ? `${Math.floor(tokens / 1_000)}k` : String(tokens));

/** In a chat, where its model began to remember anew. */
export const clearedRows = (session: Pick<CliSession, "clears">) => (session.clears ?? []).map((c) => ({
  at: Date.parse(c.at), order: -1, key: `c:${c.at}`, node: <p key={`c:${c.at}`} className="cleared" title={localTime(c.at)}><span />{c.by === "user" ? "Cleared by you · the model starts new from here" : `Cleared by itself at ${short(c.limit ?? 0)} tokens`}<span /></p>,
}));

/** How much of its limit is used. Without a limit there is nothing to show. */
export function LimitBar({ memory, long }: { memory: CliSession["memory"]; long?: boolean }) {
  if (!memory?.limit) return null;
  const { used, limit, estimated, since } = memory;
  const about = estimated ? "≈ " : "";
  const words = long ? `${about}${used.toLocaleString("en-US")} of ${limit.toLocaleString("en-US")} tokens${since ? ` since ${localTime(since)}` : ""}` : `${about}${short(used)} / ${short(limit)}`;
  return <div className="limit" title={long ? undefined : `${about}${used.toLocaleString("en-US")} of ${limit.toLocaleString("en-US")} tokens since its model last began to remember. At the limit it starts new by itself, between two turns`}>
    <div className="limit-bar" role="progressbar" aria-label="Tokens used" aria-valuemin={0} aria-valuemax={limit} aria-valuenow={Math.min(used, limit)}><i className={used >= limit * 0.9 ? "near" : undefined} style={{ width: `${Math.min(100, (100 * used) / limit)}%` }} /></div>
    <span>{words}</span>
  </div>;
}

/** The limit: one of a few, another number, or none. `inherited`: of the workflow, when this is
 * one agent; then null means "like the workflow", and 0 off. */
export function LimitChoice({ value, inherited, onChange, disabled }: { value: number | null; inherited?: number | null; onChange: (limit: number | null) => void; disabled?: boolean }) {
  const ofAgent = inherited !== undefined;
  const off = ofAgent ? 0 : null;
  const own = value !== null && value !== 0 && !PRESETS.includes(value);
  const [other, setOther] = useState(own ? String(value) : "");
  const number = Number(other.replace(/[\s.,_]/g, ""));
  const fits = Number.isInteger(number) && number >= 1_000 && number <= 100_000_000;
  const options = [
    ...(ofAgent ? [{ value: "like", label: `Like the workflow (${inherited ? short(inherited) : "off"})` }] : []),
    ...PRESETS.map((p) => ({ value: String(p), label: short(p) })), { value: "off", label: "Off" },
  ];
  const chosen = own ? "" : value === off || (!ofAgent && !value) ? "off" : value === null ? "like" : String(value);
  return <fieldset className="limit-choice" disabled={disabled}>
    <legend>Clear it by itself at</legend>
    <div className="row wrap">
      <Segmented value={chosen} onChange={(v) => { setOther(""); onChange(v === "like" ? null : v === "off" ? off : Number(v)); }} options={options} />
      <input className="input" inputMode="numeric" aria-label="Other number of tokens" placeholder="Other" value={other} onChange={(e) => setOther(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); if (fits) onChange(number); } }} onBlur={() => { if (fits && number !== value) onChange(number); }} aria-invalid={!!other && !fits} />
    </div>
    <p className="help">{other && !fits ? "Write a number from 1,000 to 100,000,000." : "Tokens in and out since its last clear. Only between two turns, never while it works. This isn't the limit of one turn."}</p>
  </fieldset>;
}

/** The question before something is cleared: what goes, and what stays. `chat`: not an agent
 * of a workflow. */
export function ClearDialog({ title, count, working, chat, onClear, onClose }: { title: string; count: number; working?: string[]; chat?: boolean; onClear: () => Promise<unknown>; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const clear = async () => { setBusy(true); try { await onClear(); } finally { onClose(); } };
  return <Dialog title={title} width={500} onClose={onClose} dismissable={!busy} actions={<>
    <Button variant="text" disabled={busy} onClick={onClose}>Cancel</Button>
    <Button icon="broom" busy={busy} disabled={!count} autoFocus onClick={() => void clear()}>{count === 1 ? "Clear" : `Clear ${count} agents`}</Button>
  </>}>
    <div className="stack-12">
      <p><b>Goes:</b> what the model{count === 1 ? " knows of this chat" : "s know of these chats"}.</p>
      <p><b>Stays:</b> {chat ? "the model, the mode, the folder, your files, and all that you see in the chat" : "agents, models, modes, folders, connections, settings, files, and all that you see in the chats"}.</p>
      {!!working?.length && <p className="row small"><Icon name="clock" size={15} />{inWords(working)} {working.length === 1 ? "works now, so it isn't" : "work now, so they aren't"} cleared.</p>}
    </div>
  </Dialog>;
}

export const inWords = (names: string[]): ReactNode => (names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`);
