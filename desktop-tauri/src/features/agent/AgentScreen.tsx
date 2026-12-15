import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { useLlmAccounts, useNodes } from "../../api/queries";
import { accountIsActive, type AgentEvent, type AgentMode, type AgentSession } from "../../api/types";
import { Icon } from "../../components/icons";
import { Button, Card, Chip, Dialog, SelectField, Spinner, TextField } from "../../components/ui";
import { useToast } from "../../state/toast";

const MODES: { value: AgentMode; label: string; help: string }[] = [
  { value: "chat", label: "Chat", help: "No tools; text answers only." },
  { value: "plan", label: "Plan", help: "Reads and searches files; changes nothing." },
  { value: "agent", label: "Agent", help: "Every change asks for your approval." },
  { value: "autonomous", label: "Autonomous", help: "Changes run directly; deletes and overwrites still ask." },
];
const BUSY = new Set(["running", "awaiting_approval"]);

/** The file agent (ADR-047): a model that works in a folder its computer's
 * owner allowed, through tools that run on that computer. Every action is
 * shown here as it happens; changes that need approval wait for you, and a
 * change with a checkpoint can be undone. */
export function AgentScreen() {
  const queries = useQueryClient();
  const sessions = useQuery({ queryKey: ["agent", "sessions"], queryFn: api.listAgentSessions });
  const [selected, setSelected] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const current = (sessions.data ?? []).find((s) => s.id === selected) ?? (sessions.data ?? [])[0];

  return (
    <div className="agent-screen" style={{ display: "grid", gridTemplateColumns: "260px 1fr", gap: 16, height: "100%" }}>
      <Card title="Agent sessions" icon="sparkle" actions={<Button icon="add" onClick={() => setCreating(true)}>New</Button>}>
        {sessions.isPending ? (
          <Spinner />
        ) : sessions.isError ? (
          <p className="error-text">{friendly(sessions.error)}</p>
        ) : sessions.data.length === 0 ? (
          <p className="small muted">No sessions yet. Create one to let a model work in a folder you allowed.</p>
        ) : (
          <div className="stack-8">
            {sessions.data.map((s) => (
              <button key={s.id} type="button" className={`list-row ${current?.id === s.id ? "selected" : ""}`} onClick={() => setSelected(s.id)}>
                <div>{s.title}</div>
                <div className="small muted">
                  {s.mode} · {s.status}
                </div>
              </button>
            ))}
          </div>
        )}
      </Card>
      {current ? <SessionView key={current.id} session={current} /> : <div />}
      {creating && (
        <NewSessionDialog
          onClose={(created) => {
            setCreating(false);
            if (created) {
              setSelected(created.id);
              void queries.invalidateQueries({ queryKey: ["agent", "sessions"] });
            }
          }}
        />
      )}
    </div>
  );
}

function SessionView({ session: initial }: { session: AgentSession }) {
  const toast = useToast();
  const queries = useQueryClient();
  const live = useQuery({
    queryKey: ["agent", "session", initial.id],
    queryFn: () => api.getAgentSession(initial.id),
    initialData: initial,
    refetchInterval: (q) => (BUSY.has(q.state.data?.status ?? "") ? 1000 : false),
  });
  const session = live.data ?? initial;
  const events = useQuery({
    queryKey: ["agent", "events", initial.id],
    queryFn: () => api.agentEvents(initial.id),
    refetchInterval: BUSY.has(session.status) ? 1000 : false,
  });
  const [text, setText] = useState("");
  const [working, setWorking] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const busy = BUSY.has(session.status);

  useEffect(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [events.data?.length]);

  const refresh = () => {
    void queries.invalidateQueries({ queryKey: ["agent", "session", initial.id] });
    void queries.invalidateQueries({ queryKey: ["agent", "events", initial.id] });
    void queries.invalidateQueries({ queryKey: ["agent", "sessions"] });
  };
  const act = async (fn: () => Promise<unknown>, done?: string) => {
    setWorking(true);
    try {
      await fn();
      if (done) toast.show(done);
    } catch (e) {
      toast.show(friendly(e), "error");
    } finally {
      setWorking(false);
      refresh();
    }
  };
  const send = () => {
    const message = text.trim();
    if (!message || busy) return;
    setText("");
    void act(() => api.sendAgentMessage(session.id, message));
  };

  // decided approvals, so their cards stop offering buttons
  const decided = useMemo(() => new Set((events.data ?? []).filter((e) => e.kind === "approval_decided").map((e) => String(e.payload.approval_id))), [events.data]);

  return (
    <Card
      title={session.title}
      icon="terminal"
      actions={
        <div className="row">
          <Chip small>{session.mode}</Chip>
          <Chip small>{session.status.replace("_", " ")}</Chip>
          {busy && (
            <Button variant="outlined" icon="stop" disabled={working} onClick={() => void act(() => api.stopAgentSession(session.id), "Stopped")}>
              Stop
            </Button>
          )}
        </div>
      }
    >
      <div className="stack-8">
        <p className="small muted">
          Workspace: {session.workspace} · model {session.model}
        </p>
        {!busy && (
          <SelectField
            label="Mode"
            value={session.mode}
            onChange={(mode) => void act(() => api.setAgentMode(session.id, mode as AgentMode))}
            options={MODES.map((m) => ({ value: m.value, label: `${m.label}: ${m.help}` }))}
          />
        )}
        <div ref={scroller} className="stack-8" style={{ maxHeight: 460, overflowY: "auto" }}>
          {(events.data ?? []).map((e) => (
            <EventRow
              key={e.seq}
              event={e}
              decided={decided.has(String(e.payload.approval_id))}
              disabled={working}
              onDecide={(approvalId, decision) => void act(() => api.decideAgentApproval(session.id, approvalId, decision))}
              onUndo={busy ? undefined : (checkpointId) => void act(() => api.rollbackAgentChange(session.id, checkpointId), "Change undone")}
            />
          ))}
          {session.status === "running" && <p className="small muted">Working…</p>}
          {session.status === "failed" && session.last_error && <p className="error-text">{session.last_error}</p>}
        </div>
        <TextField
          label="Message"
          value={text}
          onChange={setText}
          multiline
          rows={3}
          disabled={busy}
          placeholder={busy ? "The agent is working…" : "For example: create a folder demo with a README.md"}
        />
        <div className="row">
          <Button icon="send" disabled={busy || working || !text.trim()} onClick={send}>
            Send
          </Button>
        </div>
      </div>
    </Card>
  );
}

function EventRow({
  event: e,
  decided,
  disabled,
  onDecide,
  onUndo,
}: {
  event: AgentEvent;
  decided: boolean;
  disabled: boolean;
  onDecide: (approvalId: string, decision: "approve" | "reject") => void;
  onUndo?: (checkpointId: string) => void;
}) {
  const p = e.payload;
  switch (e.kind) {
    case "user":
      return <div className="bubble user">{String(p.text)}</div>;
    case "assistant":
      return <div className="bubble assistant">{String(p.text)}</div>;
    case "tool_call":
      return (
        <div className="small">
          <Icon name="play" /> {String(p.tool)} <code>{JSON.stringify(p.arguments)}</code>
        </div>
      );
    case "tool_result": {
      const paths = (p.affected_paths as { path: string; change: string }[] | undefined) ?? [];
      const ok = p.status === "succeeded";
      return (
        <div className="small" style={{ color: ok ? "var(--success)" : "var(--error)" }}>
          <Icon name={ok ? "check" : "warning"} /> {String(p.tool)}: {ok ? "done" : String(p.error ?? p.status)}
          {paths.length > 0 && <span className="muted"> · {paths.map((x) => `${x.change} ${x.path}`).join(", ")}</span>}
          {ok && typeof p.checkpoint_id === "string" && onUndo && (
            <Button variant="text" onClick={() => onUndo(String(p.checkpoint_id))}>
              Undo
            </Button>
          )}
        </div>
      );
    }
    case "approval_requested":
      return (
        <div className="approval-card stack-8" style={{ border: "1px solid var(--warning)", borderRadius: 8, padding: 8 }}>
          <div>
            <Icon name="shield" /> <strong>Approve {String(p.tool)}?</strong> ({String(p.risk)})
          </div>
          <code className="small" style={{ whiteSpace: "pre-wrap", wordBreak: "break-all" }}>
            {JSON.stringify(p.arguments, null, 2)}
          </code>
          {!decided && (
            <div className="row">
              <Button disabled={disabled} onClick={() => onDecide(String(p.approval_id), "approve")}>
                Approve
              </Button>
              <Button variant="outlined" disabled={disabled} onClick={() => onDecide(String(p.approval_id), "reject")}>
                Reject
              </Button>
            </div>
          )}
        </div>
      );
    case "approval_decided":
      return <div className="small muted">Decision: {String(p.decision)}</div>;
    case "tool_denied":
      return <div className="small muted">Blocked {String(p.tool)} ({String(p.reason)})</div>;
    case "rollback": {
      const outcome = (p.outcome ?? {}) as { restored?: string[]; removed?: string[]; conflicts?: string[] };
      return (
        <div className="small muted">
          Undone: restored {outcome.restored?.length ?? 0}, removed {outcome.removed?.length ?? 0}
          {outcome.conflicts?.length ? `, kept your later edits in ${outcome.conflicts.join(", ")}` : ""}
        </div>
      );
    }
    case "error":
      return <p className="error-text">{String(p.message)}</p>;
    case "stopped":
      return <div className="small muted">Stopped.</div>;
    default:
      return null;
  }
}

function NewSessionDialog({ onClose }: { onClose: (created: AgentSession | null) => void }) {
  const accounts = useLlmAccounts();
  const nodes = useNodes();
  const usable = (accounts.data ?? []).filter((a) => a.usable && accountIsActive(a));
  const online = (nodes.data ?? []).filter((n) => n.status === "online");
  const [title, setTitle] = useState("Agent session");
  const [pickedAccount, setAccountId] = useState("");
  const [model, setModel] = useState("");
  const [pickedNode, setNodeId] = useState("");
  const [pickedWorkspace, setWorkspace] = useState("");
  const [mode, setMode] = useState<AgentMode>("agent");
  const [consent, setConsent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // sensible defaults until the user picks: first usable account and online computer
  const accountId = pickedAccount || usable[0]?.id || "";
  const nodeId = pickedNode || online[0]?.id || "";
  const account = usable.find((a) => a.id === accountId);
  const folders = useQuery({
    queryKey: ["agent", "workspaces", nodeId],
    queryFn: () => api.agentNodeWorkspaces(nodeId),
    enabled: !!nodeId,
    retry: false,
  });
  const allowed = folders.data?.workspaces ?? [];
  const workspace = allowed.includes(pickedWorkspace) ? pickedWorkspace : (allowed[0] ?? "");

  const needsConsent = account ? !account.is_local : false;
  const ready = accountId && model.trim() && nodeId && (mode === "chat" || workspace) && (!needsConsent || consent);

  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      const created = await api.createAgentSession({ title: title.trim(), mode, accountId, model: model.trim(), nodeId, workspace, cloudConsent: consent });
      onClose(created);
    } catch (e) {
      setError(friendly(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="New agent session"
      onClose={() => onClose(null)}
      width={560}
      actions={
        <>
          <Button variant="text" disabled={busy} onClick={() => onClose(null)}>
            Cancel
          </Button>
          <Button disabled={busy || !ready} onClick={() => void create()}>
            Create
          </Button>
        </>
      }
    >
      <div className="stack-12">
        <TextField label="Title" value={title} onChange={setTitle} maxLength={80} />
        <SelectField label="Model account" value={accountId} onChange={setAccountId} options={usable.map((a) => ({ value: a.id, label: `${a.provider_name} · ${a.label}` }))} />
        <TextField label="Model" value={model} onChange={setModel} placeholder="e.g. qwen2.5-coder:7b or gpt-6-sol" />
        <SelectField label="Computer (runs the tools)" value={nodeId} onChange={setNodeId} options={online.map((n) => ({ value: n.id, label: n.name }))} />
        {nodeId &&
          (folders.isPending ? (
            <Spinner />
          ) : folders.isError ? (
            <p className="error-text small">{friendly(folders.error)}</p>
          ) : (
            <SelectField label="Workspace folder" value={workspace} onChange={setWorkspace} options={folders.data.workspaces.map((w) => ({ value: w, label: w }))} />
          ))}
        <SelectField label="Mode" value={mode} onChange={(v) => setMode(v as AgentMode)} options={MODES.map((m) => ({ value: m.value, label: `${m.label}: ${m.help}` }))} />
        {needsConsent && (
          <label className="row small">
            <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
            This model runs in the cloud. Files the agent reads may be sent to the provider.
          </label>
        )}
        {error && <p className="error-text">{error}</p>}
      </div>
    </Dialog>
  );
}
