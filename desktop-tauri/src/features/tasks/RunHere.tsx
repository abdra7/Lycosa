import { useCallback, useMemo, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useQuery } from "@tanstack/react-query";

import { api } from "../../api/client";
import { cliApi, sessionIsRunning, usesTools, type CliSession } from "../../api/cli";
import { displayPath } from "../../api/format";
import { useNodes } from "../../api/queries";
import { Icon } from "../../components/icons";
import { RunContext } from "../../components/run";
import { Button, Dialog } from "../../components/ui";

/** In this part of the page a shell block of an answer has *Run*: the chat works in a folder,
 * and its computer allows commands. Nothing runs before the user's yes (ADR-088). `act` does
 * it and shows what went wrong. */
export function RunHere({ session, act, children }: { session: CliSession; act: (what: () => Promise<unknown>) => unknown; children: ReactNode }) {
  const { node_id: node, workspace: folder } = session.settings.agent;
  const can = usesTools(session) && !!node && !!folder && !session.archived;
  const offer = useQuery({ queryKey: ["agent", "workspaces", node], queryFn: () => api.agentNodeWorkspaces(node!), enabled: can, staleTime: 60_000, retry: false });
  const nodes = useNodes();
  const [command, setCommand] = useState<string | null>(null);
  const ask = useCallback((text: string) => setCommand(text), []);
  const shell = can && offer.data?.commands.available ? offer.data.commands.shell ?? null : null;
  const disabled = sessionIsRunning(session);
  const runner = useMemo(() => (shell ? { shell, disabled, ask } : null), [shell, disabled, ask]);
  return <RunContext.Provider value={runner}>
    {children}
    {command !== null && folder && createPortal(<Dialog title="Run this command?" onClose={() => setCommand(null)} width={640}
      actions={<><Button variant="outlined" onClick={() => setCommand(null)}>Don't run</Button><Button onClick={() => { setCommand(null); void act(() => cliApi.run(session.id, command)); }}>Run</Button></>}>
      <pre className="cli-command run-command mono" tabIndex={0}>{command}</pre>
      <p className="small muted row wrap"><Icon name="folder" size={15} />{displayPath(folder)}<Icon name="computer" size={15} />{nodes.data?.find((n) => n.id === node)?.name ?? "its computer"}</p>
      <p className="small muted">A model wrote it. Read it before you say yes. It runs with your account's permissions, and Lycosa can't undo it.</p>
    </Dialog>, document.body)}
  </RunContext.Provider>;
}
