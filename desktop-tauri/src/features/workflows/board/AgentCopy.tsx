import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { agentWorkflowApi, type AgentFields, type CopyFile, type WorkflowAgent } from "../../../api/agentWorkflows";
import { agentIsBusy, usesTools } from "../../../api/cli";
import { friendly } from "../../../api/errors";
import { displayPath } from "../../../api/format";
import { Icon } from "../../../components/icons";
import { Banner, Button, Spinner, useConfirm } from "../../../components/ui";
import { useToast } from "../../../state/toast";

/** The agents whose work is in this agent's copy too: all before it that have one. */
export function bringsAlong(agent: WorkflowAgent, agents: WorkflowAgent[]): WorkflowAgent[] {
  const found = new Map<string, WorkflowAgent>();
  const queue = [...agent.depends_on];
  while (queue.length) {
    const before = agents.find((a) => a.id === queue[0]);
    queue.shift();
    if (!before || before.id === agent.id || found.has(before.id)) continue;
    found.set(before.id, before);
    queue.push(...before.depends_on);
  }
  return [...found.values()].filter((a) => a.agent?.worktree);
}

const names = (agents: WorkflowAgent[]) => agents.map((a) => a.name).join(", ");

/** What an agent did in its own copy of the project (ADR-061), and the way
 * back into the user's folder. */
export function CopyFiles({ agent, agents, refresh }: { agent: WorkflowAgent; agents: WorkflowAgent[]; refresh: () => Promise<void> }) {
  const copy = useQuery({ queryKey: ["agent", "copy", agent.id, agent.agent?.status], queryFn: () => agentWorkflowApi.copy(agent.id), retry: false });
  const queries = useQueryClient();
  const toast = useToast();
  const { confirm, element } = useConfirm();
  const [acting, setActing] = useState(false);
  const busy = agentIsBusy(agent);
  const act = async (fn: () => Promise<void>) => {
    setActing(true);
    try { await fn(); } catch (e) { toast.show(friendly(e), "error"); } finally {
      setActing(false);
      void queries.invalidateQueries({ queryKey: ["agent", "copy", agent.id] });
      void refresh();
    }
  };
  if (copy.isPending) return <Spinner />;
  if (copy.isError) return <section className="stack-8"><p className="error-text small">Could not read the agent's copy: {friendly(copy.error)}</p><Button variant="outlined" icon="refresh" busy={copy.isFetching} onClick={() => void copy.refetch()}>Try again</Button></section>;
  const { branch, into, files, file_count: count, conflicts, uncommitted } = copy.data;
  const folder = displayPath(agent.settings.agent.workspace ?? "");
  const along = bringsAlong(agent, agents);
  const merge = async () => {
    const ok = await confirm({
      title: `Merge into ${into}?`,
      message: `${count} changed file${count === 1 ? "" : "s"} will go into ${folder}, as a commit on the branch ${into}.${along.length ? ` This also brings the work of ${names(along)}.` : ""} Nothing is pushed.`,
      confirmLabel: "Merge",
    });
    if (ok) await act(async () => {
      const done = await agentWorkflowApi.mergeCopy(agent.id);
      toast.show(done.merged ? `Merged into ${done.into}: ${done.files} file${done.files === 1 ? "" : "s"}` : "There was nothing new to merge");
    });
  };
  const discard = async () => {
    const ok = await confirm({
      title: "Throw this work away?",
      message: `All changes of "${agent.name}" that are not merged will be deleted, with its Git branch. Your folder stays as it is. This cannot be undone.`,
      confirmLabel: "Throw away",
      danger: true,
    });
    if (ok) await act(() => agentWorkflowApi.discardCopy(agent.id).then(() => toast.show(`The work of ${agent.name} was thrown away`)));
  };
  return (
    <>
      <section className="stack-8">
        <h3>Its own copy</h3>
        <p className="small muted">Git branch <code className="wf-path">{branch}</code> Your folder doesn't change until you merge.</p>
        {conflicts.length > 0 && <Banner kind="warning"><span>Both sides changed the same lines in {conflicts.join(", ")}. Ask the agent to solve the conflicts, then merge.</span></Banner>}
        {uncommitted > 0 && <p className="small muted">Your folder has {uncommitted} change{uncommitted === 1 ? "" : "s"} without a commit. The copy doesn't have {uncommitted === 1 ? "it" : "them"}.</p>}
        <div className="row wrap">
          <Button icon="route" busy={acting} disabled={busy || !count || !into || conflicts.length > 0} onClick={() => void merge()}>{into ? `Merge into ${into}` : "Merge"}</Button>
          <Button variant="text" className="error-text" disabled={busy || acting || !count} onClick={() => void discard()}>Throw away</Button>
        </div>
        {!into && <p className="small muted">Your folder is not on a branch, so nothing can be merged into it.</p>}
        {busy && <p className="small muted">You can merge when the agent has finished.</p>}
      </section>
      <section>
        <h3>Changed files ({count})</h3>
        {!count && <p className="small muted">Nothing that isn't in your folder already.</p>}
        <ul className="wf-list">{files.map((f) => <ChangedFile key={f.path} file={f} />)}</ul>
        {count > files.length && <p className="small muted">And {count - files.length} more.</p>}
      </section>
      {element}
    </>
  );
}

function ChangedFile({ file }: { file: CopyFile }) {
  const lines = file.diff ? file.diff.split("\n") : [];
  return (
    <li className="wf-file">
      <span className="wf-row"><Icon name="file" size={16} /><span className="grow"><span className="wf-path">{file.path}</span><span className="small muted">{file.change}</span></span></span>
      {lines.length > 0 && <details className="wf-diff">
        <summary aria-label={`What changed in ${file.path}`}>What changed <span className="wf-added">+{file.added}</span> <span className="wf-removed">-{file.removed}</span></summary>
        <pre>{lines.map((l, i) => <span key={i} className={l[0] === "+" ? "wf-added" : l[0] === "-" ? "wf-removed" : "muted"}>{l}{"\n"}</span>)}</pre>
      </details>}
    </li>
  );
}

/** Where the agent works: in the folder itself, or in a copy of its own. */
export function CopySetting({ agent, others, working, onUpdate, onForAll }: { agent: WorkflowAgent; others: number; working: boolean; onUpdate: (changes: Partial<AgentFields>) => Promise<boolean>; onForAll: () => void }) {
  const [saving, setSaving] = useState(false);
  if (!usesTools(agent)) return null;
  const own = !!agent.settings.agent.worktree;
  const change = async (worktree: boolean) => {
    setSaving(true);
    await onUpdate({ settings: { ...agent.settings, agent: { ...agent.settings.agent, worktree } } });
    setSaving(false);
  };
  return (
    <section className="stack-8">
      <h3>Where it works</h3>
      <label className="row small"><input type="checkbox" checked={own} disabled={working || saving} onChange={(e) => void change(e.target.checked)} />Its own copy of the project (Git worktree)</label>
      <p className="small muted">{own
        ? "It can't overwrite the work of other agents. It starts from your last commit and gets the work of the agents before it. You merge its work under Files. Files that Git ignores, such as .env or installed packages, are not in the copy."
        : "It works in the folder itself, together with every other agent that uses this folder. For a Git project you can give it its own copy."}</p>
      {own && others > 0 && <Button variant="outlined" icon="copy" className="wf-wide" disabled={saving} onClick={onForAll}>Also for the {others === 1 ? "other agent" : `other ${others} agents`} with tools</Button>}
    </section>
  );
}
