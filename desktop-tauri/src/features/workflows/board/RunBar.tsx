import { useEffect, useMemo, useRef, useState } from "react";

import type { AgentRun, WorkflowAgent } from "../../../api/agentWorkflows";
import { IconButton } from "../../../components/ui";
import { useEnd } from "../../../components/useEnd";
import { colorStyle } from "./color";
import { drawnAt, length, logOf, piecesOf } from "./timeline";

/** The seconds of now, once in each second while a run works. */
function useSeconds(on: boolean) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!on) return;
    const tick = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(tick);
  }, [on]);
  return now;
}

/** The last run at a look: a bar in the color of each agent for as long as it worked, those at
 * the same time below each other, and the whole time. A click opens the agent. */
export function RunBar({ run, agents, selected, onSelect }: { run: AgentRun; agents: WorkflowAgent[]; selected: string | null; onSelect: (id: string) => void }) {
  const live = run.status === "running";
  const now = useSeconds(live);
  const { pieces, rows, seconds } = useMemo(() => piecesOf(run, now), [run, now]);
  const colorOf = new Map(agents.map((a) => [a.id, a.color]));
  if (!pieces.length) return null;
  const places = drawnAt(pieces, seconds);
  const high = rows > 4 ? 5 : 8;
  return <div className="wf-run-bar" role="group" aria-label={`${live ? "The run until now" : "The last run"}: ${length(seconds)}`}>
    <div className="wf-run-rows" style={{ height: rows * (high + 3) - 3 }}>
      {pieces.map((p, n) => {
        const says = `${p.name} · ${length(p.to - p.from)}`;
        const gone = !colorOf.has(p.id);
        return <button key={p.id} type="button" disabled={gone} className={`${p.live ? "live" : ""} ${selected === p.id ? "selected" : ""}`} data-says={says} aria-label={says} style={{ ...colorStyle(colorOf.get(p.id) ?? null), left: `${places[n]!.left}%`, width: `${places[n]!.width}%`, top: p.row * (high + 3), height: high }} onClick={() => onSelect(p.id)} />;
      })}
    </div>
    <span className="wf-run-time">{length(seconds)}</span>
  </div>;
}

/** What happened in the last run, line by line. */
export function RunLog({ run, onSelect, onRuns, onClose }: { run: AgentRun | null; onSelect: (id: string) => void; /** The runs before it. */ onRuns: () => void; onClose: () => void }) {
  const lines = useMemo(() => (run ? logOf(run) : []), [run]);
  const { log, end } = useEnd();
  const last = useRef(0);
  useEffect(() => { if (lines.length !== last.current) { last.current = lines.length; end(); } }, [lines.length, end]);
  return <section className="wf-log-panel" aria-label="Log of the last run">
    <header><h2>Log</h2><span className="small muted grow">{run ? "The last run, step by step" : ""}</span>{run && <button type="button" className="link-button small" onClick={onRuns}>Earlier runs</button>}<IconButton icon="close" label="Hide the log" onClick={onClose} /></header>
    <div ref={log} className="wf-log-lines" role="log">
      {lines.map((l) => <p key={l.key} className={l.state}><time>{l.time}</time>{l.id ? <button type="button" className="link-button" onClick={() => onSelect(l.id!)}>{l.text}</button> : <span>{l.text}</span>}</p>)}
      {!run && <p className="muted">There was no run yet.</p>}
    </div>
  </section>;
}
