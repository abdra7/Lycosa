import { displayPath } from "../../api/format";
import { SettingsGroup, SettingsRow, SettingsSwitch } from "../../components/settings";
import { Banner, Button } from "../../components/ui";
import type { StandaloneStatus } from "../../state/standalone";
import { BrowserSwitch } from "./BrowserSwitch";
import { useRun } from "./useRun";
import { WebSearch } from "./WebSearch";

const MOST_FOLDERS = 10;

/** The node on this computer, and what agents, bots and the voice assistant may use here. */
export function NodeSettings({ status, me }: { status: StandaloneStatus; me: string | null }) {
  const { busy, run } = useRun();
  const stopped = status.services.find((s) => s.name === "agent")?.detail;
  const owner = status.claudeOwner ?? null;
  return <>
    <SettingsGroup title="Node">
      <SettingsSwitch title="Run a Lycosa node on this computer" on={status.localNode} disabled={busy} onChange={(enabled) => void run("standalone_set_local_node", { enabled })}
        help="It tells the controller what this computer has, and runs models and agents here. It listens on this computer only." />
      {/* why the node switched itself off: removed from Lycosa, or its key was revoked */}
      {!status.localNode && stopped && <div className="set-row wide"><Banner>{stopped}</Banner></div>}
      {/* the owner's own Claude Code, for one Lycosa user (ADR-032, ADR-068) */}
      <SettingsSwitch title={`Use the Claude plan of this computer${owner ? ` for ${owner}` : ""}`} on={!!owner} disabled={busy || (!owner && !me)} onChange={(on) => void run("standalone_set_claude_owner", { owner: on ? me : null })}
        help="The node runs the Claude Code that you installed and signed in to here, for that one Lycosa user only. Lycosa never sees your Claude sign-in. Then connect it under Settings → Providers → Claude subscription." />
    </SettingsGroup>
    <Folders status={status} />
    <WebSearch status={status} />
    <BrowserSwitch status={status} />
  </>;
}

/** Folders the file agent may read and change on this computer (ADR-046). Nothing outside them is
 * reachable; none = tools off. Terminal commands (ADR-049) work only in them. */
function Folders({ status }: { status: StandaloneStatus }) {
  const { busy, run } = useRun();
  const folders = status.workspaceFolders ?? [];
  const save = (next: string[]) => run("standalone_set_workspace_folders", { folders: next });
  const add = async () => { const picked = (await run<string | null>("pick_folder"))?.value; if (picked && !folders.includes(picked)) await save([...folders, picked]); };
  return <SettingsGroup title="Files and commands">
    <SettingsRow title="Folders for agents" help={`Agents read and change files only inside these folders. Deletes and overwrites always ask you first, and every change can be undone.${folders.length ? "" : " There is none yet, so file tools are off."}`}>
      <Button variant="outlined" icon="folder" disabled={busy || folders.length >= MOST_FOLDERS} onClick={() => void add()}>Add folder</Button>
    </SettingsRow>
    {folders.map((f) => <div key={f} className="set-row set-item"><span className="set-what small">{displayPath(f)}</span><Button variant="text" disabled={busy} onClick={() => void save(folders.filter((x) => x !== f))}>Remove</Button></div>)}
    <SettingsSwitch title="Let agents run terminal commands in these folders" on={!!status.agentCommands} disabled={busy || !folders.length} onChange={(enabled) => void run("standalone_set_agent_commands", { enabled })}
      help="Commands that only read (ls, cat, git status…) run directly; every other command asks you first, and you can allow one for next time. They run in Git Bash or PowerShell with your account's permissions: this is not a sandbox, and a command can't be undone." />
  </SettingsGroup>;
}
