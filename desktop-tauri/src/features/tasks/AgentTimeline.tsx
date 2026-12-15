import { useEffect, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import { agentIsBusy, type CliSession } from "../../api/cli";
import type { AgentEvent } from "../../api/types";
import { Icon } from "../../components/icons";
import { Button } from "../../components/ui";

export const AGENT_MODES = [
  { value: "chat", label: "Chat", help: "No tools; plain answers through the selected route." },
  { value: "plan", label: "Plan", help: "Reads and searches files; changes nothing." },
  { value: "agent", label: "Agent", help: "Every change asks for your approval." },
  { value: "autonomous", label: "Autonomous", help: "Changes run directly; deletes and overwrites still ask." },
] as const;

/** The agent's timeline for a CLI session (Sprint 17 §13). Polls while the
 * agent works or waits for you; otherwise refreshes when its status changes. */
export function useAgentEvents(session: CliSession) {
  const id = session.agent?.session_id;
  const busy = agentIsBusy(session);
  const events = useQuery({
    queryKey: ["agent", "events", id],
    queryFn: () => api.agentEvents(id!),
    enabled: !!id,
    refetchInterval: busy ? 1000 : false,
  });
  const { refetch } = events;
  useEffect(() => { if (id) void refetch(); }, [id, session.agent?.status, refetch]);
  return events;
}

export function useDecidedApprovals(events: AgentEvent[] | undefined) {
  return useMemo(() => new Set((events ?? []).filter((e) => e.kind === "approval_decided").map((e) => String(e.payload["approval_id"]))), [events]);
}

/** Checkpoints already undone: their Undo button goes away. */
export function useUndoneCheckpoints(events: AgentEvent[] | undefined) {
  return useMemo(() => new Set((events ?? []).filter((e) => e.kind === "rollback").map((e) => String(e.payload["checkpoint_id"]))), [events]);
}

const PREVIEW_LINES = 20;

/** A tool call's arguments as a person reads them: short values inline,
 * long text (file content, replacements) as text with real line breaks. */
function Arguments({ args }: { args: Record<string, unknown> }) {
  return <dl className="cli-args small">
    {Object.entries(args).map(([key, value]) => {
      if (typeof value === "string" && (value.includes("\n") || value.length > 80)) {
        const lines = value.split("\n");
        const shown = lines.slice(0, PREVIEW_LINES).join("\n");
        return <div key={key}><dt>{key}</dt><dd><pre>{shown}</pre>{lines.length > PREVIEW_LINES && <span className="muted">… {lines.length - PREVIEW_LINES} more lines</span>}</dd></div>;
      }
      return <div key={key}><dt>{key}</dt><dd><code>{typeof value === "string" ? value : JSON.stringify(value)}</code></dd></div>;
    })}
  </dl>;
}

export function AgentEventRow({ event: e, decided, waiting, undone, disabled, onDecide, onUndo }: {
  event: AgentEvent;
  decided: boolean;
  /** The agent is waiting for an approval right now. */
  waiting: boolean;
  undone: boolean;
  disabled: boolean;
  onDecide: (approvalId: string, decision: "approve" | "reject") => void;
  onUndo?: (checkpointId: string) => void;
}) {
  const p = e.payload;
  switch (e.kind) {
    case "user":
      return <p className="cli-prompt">› {String(p["text"])}</p>;
    case "assistant":
      return <p className="cli-output">{String(p["text"])}</p>;
    case "tool_mode":
      return <p className="cli-agent-note small muted"><Icon name="info" size={12} /> {String(p["message"])}</p>;
    case "tool_repair":
      return <p className="cli-agent-note small muted">The model's tool call was not valid ({String(p["reason"])}); asked it to fix it. Nothing ran.</p>;
    case "tool_call":
      return <p className="cli-agent-call small"><Icon name="play" size={12} /> {String(p["tool"])} <code>{JSON.stringify(p["arguments"])}</code></p>;
    case "tool_result": {
      const paths = (p["affected_paths"] as { path: string; change: string }[] | undefined) ?? [];
      const ok = p["status"] === "succeeded";
      return <p className="cli-agent-result small" style={{ color: ok ? "var(--success)" : "var(--error)" }}>
        <Icon name={ok ? "check" : "warning"} size={12} /> {String(p["tool"])}: {ok ? "done" : String(p["error"] ?? p["status"])}
        {paths.length > 0 && <span className="muted"> · {paths.map((x) => `${x.change} ${x.path}`).join(", ")}</span>}
        {ok && typeof p["checkpoint_id"] === "string" && onUndo && !undone && <Button variant="text" onClick={() => onUndo(String(p["checkpoint_id"]))}>Undo</Button>}
      </p>;
    }
    case "approval_requested":
      return <div className="cli-approval" role="group" aria-label={`Approve ${String(p["tool"])}`}>
        <p><Icon name="shield" size={14} /> <strong>Approve {String(p["tool"])}?</strong> ({String(p["risk"])})</p>
        <Arguments args={(p["arguments"] ?? {}) as Record<string, unknown>} />
        {!decided && waiting && <div className="row">
          <Button disabled={disabled} onClick={() => onDecide(String(p["approval_id"]), "approve")}>Approve</Button>
          <Button variant="outlined" disabled={disabled} onClick={() => onDecide(String(p["approval_id"]), "reject")}>Reject</Button>
        </div>}
      </div>;
    case "approval_decided":
      return <p className="small muted">Decision: {String(p["decision"])}</p>;
    case "tool_denied":
      return <p className="small muted">Blocked {String(p["tool"])} ({String(p["reason"])})</p>;
    case "rollback": {
      const outcome = (p["outcome"] ?? {}) as { restored?: string[]; removed?: string[]; conflicts?: string[] };
      return <p className="small muted">Undone: restored {outcome.restored?.length ?? 0}, removed {outcome.removed?.length ?? 0}{outcome.conflicts?.length ? `, kept your later edits in ${outcome.conflicts.join(", ")}` : ""}</p>;
    }
    case "downgraded":
      return <p className="small muted">This session is now in Chat mode.</p>;
    case "error":
      return <p className="error-text">{String(p["message"])}</p>;
    case "stopped":
      return <p className="small muted">Stopped.</p>;
    default:
      return null;
  }
}
