// A run as bars: who worked when. Pure, the bar and the log only draw it.

import type { AgentRun, RunStep } from "../../../api/agentWorkflows";
import { localTime } from "../../../api/format";

export interface Piece { id: string; name: string; /** Seconds since the run began. */ from: number; to: number; row: number; live: boolean }

const at = (iso: string) => Date.parse(iso) / 1000;
/** When a run is over, or the time of now while it works. */
export const endOf = (run: AgentRun, now: number) => (run.status === "running" || !run.finished_at ? now : at(run.finished_at));

/** One bar for each step that worked. Those at the same time stand below each other. */
export function piecesOf(run: AgentRun, now: number): { pieces: Piece[]; rows: number; seconds: number } {
  const begin = at(run.started_at);
  const end = endOf(run, now);
  const rows: number[] = []; // where each row ends
  const worked = Object.entries(run.steps).filter((e): e is [string, RunStep & { started_at: string }] => !!e[1].started_at && e[1].status !== "waiting").sort((a, b) => at(a[1].started_at) - at(b[1].started_at));
  const pieces = worked.map(([id, step]) => {
    const live = step.status === "running";
    const from = Math.max(0, at(step.started_at) - begin);
    const to = Math.max(from, (live || !step.finished_at ? end : at(step.finished_at)) - begin);
    let row = rows.findIndex((over) => over <= from);
    if (row < 0) row = rows.length;
    rows[row] = to;
    return { id, name: step.name, from, to, row, live };
  });
  return { pieces, rows: rows.length, seconds: Math.max(0, end - begin) };
}

/** Where the bars stand, in percent of the whole width. A second in a run of minutes is still
 * seen, and doesn't lie under the one after it. */
export function drawnAt(pieces: Piece[], seconds: number, least = 3, gap = 1.2): { left: number; width: number }[] {
  const ends: number[] = [];
  const drawn = pieces.map((p) => {
    const left = Math.max((p.from / Math.max(1, seconds)) * 100, (ends[p.row] ?? -gap) + gap);
    const right = Math.max((p.to / Math.max(1, seconds)) * 100, left + least);
    ends[p.row] = right;
    return { left, right };
  });
  const scale = 100 / Math.max(100, ...ends);
  return drawn.map((d) => ({ left: d.left * scale, width: (d.right - d.left) * scale }));
}

/** "1m 12s", as on the bar. */
export function length(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  return m < 60 ? `${m}m ${String(s % 60).padStart(2, "0")}s` : `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
}

export interface LogLine { key: string; time: string; id: string | null; text: string; state: "plain" | "good" | "bad" | "waits" }
const DID: Record<string, { says: string; state: LogLine["state"] }> = {
  succeeded: { says: "finished", state: "good" }, failed: { says: "failed", state: "bad" }, stopped: { says: "was stopped", state: "plain" }, skipped: { says: "was skipped", state: "plain" },
};

/** What happened in a run, in the order of time. */
export function logOf(run: AgentRun): LogLine[] {
  const lines: (LogLine & { at: number })[] = [];
  const say = (iso: string, key: string, id: string | null, text: string, state: LogLine["state"] = "plain") => lines.push({ at: at(iso), key, time: localTime(iso).slice(11), id, text, state });
  say(run.started_at, "start", null, run.started_by ? `${run.started_by} started the run` : "You started the run");
  for (const [id, step] of Object.entries(run.steps)) {
    if (step.started_at && step.status !== "waiting") say(step.started_at, `${id}:start`, id, `${step.name} started`);
    const did = DID[step.status];
    if (step.finished_at && did && !step.off) {
      const took = step.started_at ? ` after ${length(at(step.finished_at) - at(step.started_at))}` : "";
      say(step.finished_at, `${id}:end`, id, `${step.name} ${did.says}${step.took ? `: ${step.took === "yes" ? "Yes" : "No"}` : took}${step.error ? `. ${step.error}` : ""}`, did.state);
    }
    if (step.retry_at) say(run.started_at, `${id}:retry`, id, `${step.name} tries again at ${localTime(step.retry_at).slice(11)}. ${step.error ?? ""}`.trim(), "waits");
  }
  if (run.finished_at) say(run.finished_at, "end", null, run.status === "succeeded" ? "The run is finished" : run.status === "failed" ? `The run failed${run.error ? `: ${run.error}` : ""}` : "The run was stopped", run.status === "failed" ? "bad" : run.status === "succeeded" ? "good" : "plain");
  const last = (key: string) => (key === "start" ? 0 : key === "end" ? 2 : 1);
  return lines.sort((a, b) => last(a.key) - last(b.key) || a.at - b.at).map(({ at: _, ...line }) => line);
}
