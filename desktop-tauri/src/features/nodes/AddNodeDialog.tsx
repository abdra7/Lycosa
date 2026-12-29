import { useState } from "react";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { useControllerVersion } from "../../api/queries";
import type { MintedApiKey } from "../../api/types";
import { Icon } from "../../components/icons";
import { Banner, Button, CodeBlock, Dialog, SelectField, Spinner, TextField } from "../../components/ui";
import { transport } from "../../ipc/transport";
import { useStandalone } from "../../state/standalone";
import { FirewallNote } from "./FirewallNote";
import { useControllerAddress } from "./useControllerAddress";

/** The installer of a version installs the agent of that version, so the new
 * computer fits this controller. Without a known version: the newest one. */
export function agentCommands(baseUrl: string, apiKey: string, windows: boolean, version: string | null = null) {
  const scripts = `https://raw.githubusercontent.com/abdra7/Lycosa/${version && /^\d+\.\d+\.\d+$/.test(version) ? `v${version}` : "main"}/scripts`;
  return {
    install: windows ? `irm ${scripts}/install-agent.ps1 | iex` : `curl -fsSL ${scripts}/install-agent.sh | bash`,
    // the agent remembers both once the controller took it, so the next time
    // `lycosa-agent run` is enough
    run: `lycosa-agent run --controller-url ${baseUrl} --api-key ${apiKey}`,
  };
}

/** Admin flow: mint a node API key and show the exact commands to run on
 * the new machine. The key is shown exactly once, so there is none before other
 * computers can reach this controller. */
export function AddNodeDialog({ onClose }: { onClose: () => void }) {
  const { info, status } = useStandalone();
  const { forOthers, isLocal, localExposed } = useControllerAddress();
  const [targetOs, setTargetOs] = useState<"windows" | "unix" | null>(null);
  const windows = (targetOs ?? (info?.os === "windows" ? "windows" : "unix")) === "windows";
  const [name, setName] = useState("");
  const [minted, setMinted] = useState<MintedApiKey | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const networkOff = isLocal && !localExposed;
  const restarting = isLocal && !!status && status.phase !== "running";

  const mint = async () => {
    if (!name.trim() || !forOthers) return;
    setBusy(true);
    setError(null);
    try {
      setMinted(await api.createNodeApiKey(name.trim()));
    } catch (e) {
      setError(friendly(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="Add a node"
      onClose={onClose}
      width={600}
      actions={
        <>
          <Button variant="text" onClick={onClose}>
            {minted ? "Done" : "Cancel"}
          </Button>
          {!minted && forOthers && !restarting && (
            <Button busy={busy} onClick={() => void mint()}>
              Create key
            </Button>
          )}
        </>
      }
    >
      {minted && forOthers ? (
        <Connect apiKey={minted.api_key} address={forOthers} windows={windows} onOs={setTargetOs} />
      ) : networkOff || restarting ? (
        <TurnOnNetwork port={status?.lanPort ?? 8000} restarting={!networkOff} problem={status?.phase === "error" ? status.message : null} />
      ) : !forOthers ? (
        <Banner kind="warning">
          Lycosa found no network address of this computer that others can use. Connect it to your network, then open this
          window again.
        </Banner>
      ) : (
        <div className="stack-12">
          <p>A node is another computer whose models Lycosa can use. Give it a name, and Lycosa makes a key for it.</p>
          <TextField label="Key name" value={name} onChange={setName} placeholder="garage-workstation" onEnter={() => void mint()} autoFocus />
          {error && <p className="error-text">{error}</p>}
          {isLocal && <FirewallNote port={status!.lanPort} />}
        </div>
      )}
    </Dialog>
  );
}

/** Other computers can't reach a controller that listens only here. */
function TurnOnNetwork({ port, restarting, problem }: { port: number; restarting: boolean; problem?: string | null }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const turnOn = async () => {
    setBusy(true);
    setError(null);
    try {
      await transport().invoke("standalone_set_network", { exposeOnLan: true, lanPort: port });
    } catch (e) {
      setError(friendly(e));
    } finally {
      setBusy(false);
    }
  };
  if (problem) return <Banner kind="error">Lycosa didn't start again. {problem}</Banner>;
  if (busy || restarting)
    return (
      <div className="row" role="status">
        <Spinner small /> Lycosa restarts with Network on. This takes a few seconds.
      </div>
    );
  return (
    <div className="stack-12">
      <p>
        Other computers can't reach this Lycosa yet, because Network is off. Turn it on, and Lycosa listens on port {port}{" "}
        of this computer. Every request still needs a sign-in or a key. Only do this on a network you trust.
      </p>
      <p className="small muted">Lycosa restarts for a few seconds. You can turn it off again under Settings → This computer → Network.</p>
      {error && <p className="error-text">{error}</p>}
      <div>
        <Button icon="link" onClick={() => void turnOn()}>
          Turn on Network
        </Button>
      </div>
    </div>
  );
}

/** What to run on the other computer. */
function Connect({ apiKey, address, windows, onOs }: { apiKey: string; address: string; windows: boolean; onOs: (os: "windows" | "unix") => void }) {
  const version = useControllerVersion();
  const commands = agentCommands(address, apiKey, windows, version.data ?? null);
  return (
    <div className="stack-8">
      <div className="row">
        <span style={{ color: "var(--warning)" }}>
          <Icon name="warning" />
        </span>
        <span>Copy this key now — it will not be shown again.</span>
      </div>
      <CodeBlock text={apiKey} copyable />
      <p className="small muted">
        Chat apps can remove the _ signs in it, and then it doesn't work. A file or an e-mail to yourself keeps them.
      </p>
      <SelectField
        label="New device operating system"
        value={windows ? "windows" : "unix"}
        onChange={onOs}
        options={[
          { value: "windows", label: "Windows (PowerShell)" },
          { value: "unix", label: "macOS / Linux (Bash)" },
        ]}
      />
      <p>1. On the other computer, install the agent (once):</p>
      <CodeBlock text={commands.install} copyable />
      <p>2. Open a new terminal there and connect it:</p>
      <CodeBlock text={commands.run} copyable />
      <p className="small muted">
        Both computers must be on the same network. It remembers this, so the next time you only run{" "}
        <span className="mono">lycosa-agent run</span>.
      </p>
    </div>
  );
}
