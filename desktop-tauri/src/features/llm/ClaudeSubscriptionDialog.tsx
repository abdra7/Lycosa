import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { capitalize } from "../../api/format";
import { claudeNodeReady, planWindowLabel, type ClaudeNode, type LlmProvider } from "../../api/types";
import { Icon } from "../../components/icons";
import { Button, Dialog, IconButton, LinearProgress, Spinner, StatusDot, TextField, useCopy } from "../../components/ui";
import { transport } from "../../ipc/transport";
import { activeProfile, usePrincipal, useSession } from "../../state/session";
import { useStandalone } from "../../state/standalone";

export const CLAUDE_SIGN_IN_COMMAND = "claude auth login";
const CLAUDE_INSTALL_PAGE = "https://code.claude.com/docs/en/setup";
/** How long the local node may take to come back with Claude on. */
const RESTART_WAIT_MS = 45_000;

/** Connect your Claude plan through a node's own Claude Code (ADR-032).
 * Lycosa never signs in to Claude and never sees a Claude credential: you
 * sign in on the node with Anthropic's own flow, and the node runs Claude
 * Code for you only. */
export function ClaudeSubscriptionDialog({ provider, onClose }: { provider: LlmProvider; onClose: (added: boolean) => void }) {
  const [label, setLabel] = useState("My Claude");
  const [nodes, setNodes] = useState<ClaudeNode[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const node = nodes?.find((n) => n.node_id === selected) ?? null;
  const session = useSession();
  const me = usePrincipal().email;
  const { status: local } = useStandalone();
  // the switch belongs to the controller this app runs, and to its signed-in user
  const canUseThisComputer =
    !!me && local?.phase === "running" && activeProfile(session.status)?.kind === "local" && local.claudeOwner?.toLowerCase() !== me.toLowerCase();
  const [turningOn, setTurningOn] = useState(false);
  const open = useRef(true);
  useEffect(() => {
    open.current = true;
    return () => {
      open.current = false;
    };
  }, []);

  /** Ask every capable node, live, whether Claude Code is ready for you. */
  const fetchNodes = useCallback(
    () =>
      api
        .listClaudeSubscriptionNodes()
        .then((list) => {
          setNodes(list);
          setSelected((current) =>
            list.some((n) => n.node_id === current) ? current : (list.find(claudeNodeReady) ?? list[0])?.node_id ?? null,
          );
        })
        .catch((e) => setError(friendly(e)))
        .finally(() => setLoading(false)),
    [],
  );

  const load = () => {
    setLoading(true);
    setError(null);
    void fetchNodes();
  };

  useEffect(() => {
    void fetchNodes();
  }, [fetchNodes]);

  /** The local node restarts to pick the switch up, so ask until it answers. */
  const turnOnHere = async () => {
    setTurningOn(true);
    setError(null);
    try {
      await transport().invoke("standalone_set_claude_owner", { owner: me });
      const until = Date.now() + RESTART_WAIT_MS;
      while (open.current) {
        const list = await api.listClaudeSubscriptionNodes().catch(() => []);
        const mine = list.find((n) => n.reachable && n.owner_matches);
        if (mine) {
          setNodes(list);
          setSelected(mine.node_id);
          return;
        }
        if (Date.now() > until) {
          setError("This computer's node didn't come back in time. Press Re-check in a moment.");
          return;
        }
        await new Promise((resolve) => setTimeout(resolve, 2000));
      }
    } catch (e) {
      setError(friendly(e));
    } finally {
      setTurningOn(false);
    }
  };

  const connect = async () => {
    if (!node) return;
    setBusy(true);
    setError(null);
    try {
      await api.connectLlmAccount({ provider: provider.id, label: label.trim(), nodeId: node.node_id });
      onClose(true);
    } catch (e) {
      setError(friendly(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="Connect your Claude plan"
      onClose={() => onClose(false)}
      width={580}
      actions={
        <>
          <Button variant="text" disabled={busy} onClick={() => onClose(false)}>
            Cancel
          </Button>
          <Button busy={busy} disabled={!node || !claudeNodeReady(node)} onClick={() => void connect()}>
            Connect
          </Button>
        </>
      }
    >
      <div className="stack-12">
        <p>
          A node runs Claude Code, signed in with your own Claude plan. Lycosa never sees your Claude sign-in, and only you
          can use this connection. Calls count toward your plan's usage limits.
        </p>
        {(canUseThisComputer || turningOn) && (
          <div className="card surface-2 stack-8">
            <h3>Use this computer</h3>
            <p>
              Lycosa runs the Claude Code that is installed here, signed in by you, for {me} only.
              {local?.localNode ? "" : " This also turns on the Lycosa node on this computer."} You can turn it off again under Settings → This computer.
            </p>
            <div>
              <Button icon="computer" busy={turningOn} onClick={() => void turnOnHere()}>
                Use this computer
              </Button>
            </div>
          </div>
        )}
        <div className="row">
          <h3>Computers that offer Claude</h3>
          <span className="spacer" />
          <Button variant="text" icon="refresh" disabled={loading} onClick={load}>
            Re-check
          </Button>
        </div>
        {loading && nodes === null ? (
          <div className="center">
            <Spinner />
          </div>
        ) : nodes && nodes.length === 0 ? (
          <EnableHelp thisComputer={canUseThisComputer || turningOn} />
        ) : (
          (nodes ?? []).map((n) => <NodeTile key={n.node_id} node={n} selected={n.node_id === selected} onSelect={() => setSelected(n.node_id)} />)
        )}
        {loading && nodes !== null && <LinearProgress />}
        {node && node.reachable && !node.installed && <InstallHelp nodeName={node.node_name} />}
        {node && node.reachable && node.installed !== false && !node.signed_in && <SignInHelp nodeName={node.node_name} />}
        <TextField label="Name" value={label} onChange={setLabel} />
        <p className="small muted">Personal connection: it cannot be shared or used in deployment routes.</p>
        {error && <p className="error-text">{error}</p>}
      </div>
    </Dialog>
  );
}

function nodeState(n: ClaudeNode): [string, string] {
  if (!n.reachable) return ["var(--error)", n.detail || "Unreachable"];
  if (!n.installed) return ["var(--error)", "Claude Code is not installed"];
  if (!n.owner_matches) return ["var(--error)", "Serves another Lycosa user"];
  if (!n.signed_in) return ["var(--warning)", "Not signed in"];
  const plan = n.plan ? ` · ${capitalize(n.plan)} plan` : "";
  const how = n.auth_method === "api_key" ? " (API key)" : "";
  return ["var(--success)", `Signed in${plan}${how}`];
}

function NodeTile({ node, selected, onSelect }: { node: ClaudeNode; selected: boolean; onSelect: () => void }) {
  const [color, text] = nodeState(node);
  const usage = Object.entries(node.plan_usage ?? {})
    .filter(([, w]) => typeof w?.utilization === "number")
    .map(([name, w]) => `${planWindowLabel(name)}: ${Math.round((w.utilization as number) * 100)}% used`);
  return (
    <div
      className="list-item clickable"
      role="radio"
      aria-checked={selected}
      tabIndex={0}
      onClick={onSelect}
      style={{ border: `2px solid ${selected ? "var(--primary)" : "var(--border)"}` }}
    >
      <Icon name={selected ? "check" : "circle"} />
      <div className="grow">
        <div>{node.node_name}</div>
        <div className="small muted pre-wrap">
          {[text, node.version ? `Claude Code ${node.version}` : null, usage.length ? `Plan usage · ${usage.join(" · ")}` : null]
            .filter(Boolean)
            .join("\n")}
        </div>
      </div>
      <StatusDot color={color} />
    </div>
  );
}

function SignInHelp({ nodeName }: { nodeName: string }) {
  return (
    <div className="card surface-2 stack-8">
      <h3>Sign in on {nodeName}</h3>
      <p>
        Open a terminal on that machine and run the command below. Anthropic's own sign-in opens in the browser; Lycosa
        is not involved. Then press Re-check.
      </p>
      <CopyableCommand command={CLAUDE_SIGN_IN_COMMAND} />
    </div>
  );
}

function InstallHelp({ nodeName }: { nodeName: string }) {
  return (
    <div className="card surface-2 stack-8">
      <h3>Install Claude Code on {nodeName}</h3>
      <p>Lycosa doesn't install it for you. Follow Anthropic's own page on that computer, then press Re-check.</p>
      <div>
        <Button variant="outlined" icon="link" onClick={() => void transport().invoke("open_provider_page", { url: CLAUDE_INSTALL_PAGE }).catch(() => {})}>
          Open the install page
        </Button>
      </div>
    </div>
  );
}

function EnableHelp({ thisComputer }: { thisComputer: boolean }) {
  return (
    <div className="stack-8">
      <p>{thisComputer ? "None yet. To use another computer instead of this one, on that computer:" : "No computer offers Claude yet. On the one that should run it:"}</p>
      <p>1. Install Claude Code and sign in:</p>
      <CopyableCommand command={CLAUDE_SIGN_IN_COMMAND} />
      <p>2. Set these for its Lycosa agent, then restart the agent:</p>
      <CopyableCommand command={"LYCOSA_CLAUDE_SUBSCRIPTION=true\nLYCOSA_CLAUDE_SUBSCRIPTION_OWNER=<your Lycosa email>"} />
    </div>
  );
}

function CopyableCommand({ command }: { command: string }) {
  const copy = useCopy();
  return (
    <div className="row">
      <pre className="code mono grow" style={{ margin: 0 }}>
        {command}
      </pre>
      <IconButton icon="copy" label="Copy" onClick={() => void copy(command)} />
    </div>
  );
}
