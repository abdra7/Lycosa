import { useState } from "react";
import { useIsMutating, useMutationState, useQuery, useQueryClient } from "@tanstack/react-query";

import { EMPTY } from "../../api/attachments";
import { agentIsBusy, cliApi, DEFAULT_CLI_SETTINGS, type CliSession } from "../../api/cli";
import { friendly } from "../../api/errors";
import { useLlmRouting } from "../../api/queries";
import { routeFor } from "../../api/types";
import { Icon } from "../../components/icons";
import { MenuButton } from "../../components/menu";
import { useWriteUnsent } from "../../components/message/unsent";
import { Button, Spinner } from "../../components/ui";
import { useArrival } from "../../state/nav";
import { activeProfile, usePrincipal, useSession } from "../../state/session";
import { useToast } from "../../state/toast";
import { TopTitle } from "../shell/slots";
import { PhantomDialog } from "./PhantomDialog";
import { SessionCard } from "./SessionCard";
import { sendKey, SessionChat } from "./SessionChat";
import { ArchiveDialog, DeleteDialog, HistoryDialog, NameDialog } from "./SessionDialogs";
import { SessionSettings } from "./SessionSettings";
import { newestFirst, SessionsPanel, type SessionDeeds } from "./SessionsPanel";
import "../../styles/cli.css";
import "../../styles/talk.css";

type Modal = "workspace" | "session" | "archive" | "restore" | "history" | "phantom" | { settings: CliSession } | { delete: CliSession } | null;

/** The page CLI: one session at a time, the others in the list. */
export function TasksScreen() {
  const auth = useSession();
  const principal = usePrincipal();
  const scope = `${activeProfile(auth.status)?.id}:${principal.type}:${principal.id}`;
  return <Cli key={scope} scope={scope} />;
}

/** What was open the last time, so that one comes back to where one wrote. */
function useLast(key: string) {
  const [value, set] = useState(() => { try { return localStorage.getItem(key); } catch { return null; } });
  return [value, (next: string) => { set(next); try { localStorage.setItem(key, next); } catch { /* only the memory of it is lost */ } }] as const;
}

function Cli({ scope }: { scope: string }) {
  const queries = useQueryClient();
  const toast = useToast();
  const write = useWriteUnsent();
  const workspacesKey = ["cli", scope, "workspaces"];
  const workspaces = useQuery({ queryKey: workspacesKey, queryFn: cliApi.workspaces });
  const routing = useLlmRouting();
  const [workspaceId, setWorkspaceId] = useLast(`lycosa-cli-workspace:${scope}`);
  const [openId, setOpenId] = useLast(`lycosa-cli-session:${scope}`);
  const workspace = workspaces.data?.find((w) => w.id === workspaceId) ?? workspaces.data?.[0];
  const sessionsKey = ["cli", scope, "sessions", workspace?.id];
  const sessions = useQuery({ queryKey: sessionsKey, queryFn: () => cliApi.sessions(workspace!.id), enabled: !!workspace, refetchInterval: (query) => (query.state.data?.some(agentIsBusy) ? 4_000 : 2_000) }); // as on the page Bots
  const [modal, setModal] = useState<Modal>(null);
  const all = sessions.data ?? [];
  const open = all.find((s) => s.id === openId) ?? newestFirst(all.filter((s) => !s.archived))[0];
  const sending = useMutationState({ filters: { mutationKey: ["cli", scope, "send"], status: "pending" }, select: (m) => m.options.mutationKey?.[3] });
  const openSending = useIsMutating({ mutationKey: sendKey(scope, open?.id ?? "") }) > 0;
  useArrival("session", (chat) => { setWorkspaceId(chat.place_id); if (chat.session_id) setOpenId(chat.session_id); });

  const close = () => setModal(null);
  const refresh = () => queries.invalidateQueries({ queryKey: sessionsKey });
  const update = async (s: CliSession, changes: Parameters<typeof cliApi.updateSession>[1]) => {
    const updated = await cliApi.updateSession(s.id, changes);
    queries.setQueryData<CliSession[]>(sessionsKey, (old) => old?.map((item) => (item.id === updated.id ? updated : item)));
    await refresh();
  };
  const archive = (s: CliSession) => void update(s, { archived: !s.archived }).catch((e: unknown) => toast.show(friendly(e), "error"));
  const archiveMany = (archived: boolean) => async (ids: string[]) => {
    const results = await Promise.allSettled(ids.map((id) => cliApi.updateSession(id, { archived })));
    await refresh();
    const failures = results.filter((r): r is PromiseRejectedResult => r.status === "rejected");
    if (failures.length) throw new Error(`${failures.length} session(s) could not be ${archived ? "archived" : "restored"}: ${friendly(failures[0]!.reason)}`);
    close();
  };
  const deeds: SessionDeeds = {
    onSettings: (s) => setModal({ settings: s }), onArchive: archive, onDelete: (s) => setModal({ delete: s }),
    sending: (s) => sending.includes(s.id) || (openSending && s.id === open?.id),
  };
  const fault = workspaces.isError ? { what: "workspaces", of: workspaces } : sessions.isError ? { what: "sessions", of: sessions } : null;

  return <div className="cli-screen">
    <TopTitle><MenuButton className="title-pill" label={`Open: ${open?.name ?? "no session"}, workspace: ${workspace?.name ?? "none"}`} title="Another session or workspace" groups={[
      ...(all.length ? [{ title: "Sessions", items: newestFirst(all.filter((s) => !s.archived)).slice(0, 8).map((s) => ({ icon: "terminal", label: s.name, chosen: s.id === open?.id, run: () => setOpenId(s.id) })) }] : []),
      { title: "Workspaces", items: [...(workspaces.data ?? []).map((w) => ({ icon: "folder", label: w.name, chosen: w.id === workspace?.id, run: () => setWorkspaceId(w.id) })), { icon: "add", label: "Add workspace…", run: () => setModal("workspace") }] },
    ]}><Icon name="terminal" size={15} /><strong className="ellipsis">{open?.name ?? "CLI"}</strong>{workspace && <span className="muted ellipsis">{workspace.name}</span>}<Icon name="chevron" size={13} /></MenuButton></TopTitle>
    <SessionsPanel workspace={workspace} sessions={all} open={open} onOpen={setOpenId} onNew={() => setModal("session")} deeds={deeds}
      more={{ onWorkspace: () => setModal("workspace"), onArchiveMany: () => setModal("archive"), onRestoreMany: () => setModal("restore"), onHistory: () => setModal("history"), onPhantom: () => setModal("phantom") }} />
    {open && <SessionCard session={open} workspace={workspace} deeds={deeds} />}
    {fault && <div className="banner error cli-error" role="alert"><span className="grow">Could not load {fault.what}: {friendly(fault.of.error)}</span><Button variant="text" onClick={() => void fault.of.refetch()}>Retry</Button></div>}
    {open ? <SessionChat key={open.id} session={open} scope={scope} sessionsKey={sessionsKey} onSettings={() => setModal({ settings: open })} onNew={() => setModal("session")} onRestore={() => archive(open)} />
      : !fault && <div className="cli-empty">{workspaces.isPending || (workspace && sessions.isPending) ? <><Spinner /><p>Loading your workspace…</p></>
        : !workspace ? <><Icon name="folder" size={38} /><h1>Make your first workspace</h1><p>A workspace holds sessions that belong together.</p><Button icon="folder" onClick={() => setModal("workspace")}>Add workspace</Button></>
        : <><Icon name="terminal" size={38} /><h1>Start your first session</h1><p>Each session keeps its own conversation, model and folder.</p><Button icon="add" onClick={() => setModal("session")}>New session</Button></>}</div>}

    {modal === "workspace" && <NameDialog kind="Workspace" onClose={close} onSave={async (name) => { const w = await cliApi.createWorkspace(name); await queries.invalidateQueries({ queryKey: workspacesKey }); setWorkspaceId(w.id); close(); }} />}
    {modal === "session" && workspace && <NameDialog kind="Session" onClose={close} onSave={async (name) => {
      const current = routing.isSuccess ? routing.data : (await routing.refetch({ throwOnError: true })).data;
      const hasDefault = [routeFor(current, "default", "personal"), routeFor(current, "default", "deployment")].some((r) => r && r.chain.length > 0);
      const s = await cliApi.createSession(workspace.id, name, { ...DEFAULT_CLI_SETTINGS, route: hasDefault ? "default" : null });
      await refresh(); setOpenId(s.id); close();
    }} />}
    {(modal === "archive" || modal === "restore") && <ArchiveDialog sessions={all.filter((s) => s.archived === (modal === "restore"))} archived={modal === "restore"} scope={scope} onClose={close} onSave={archiveMany(modal === "archive")} />}
    {modal && typeof modal === "object" && "settings" in modal && <SessionSettings session={modal.settings} onClose={close} onSave={async (changes) => { await update(modal.settings, changes); close(); }} />}
    {modal && typeof modal === "object" && "delete" in modal && <DeleteDialog session={modal.delete} onClose={close} onDelete={async () => { await cliApi.deleteSession(modal.delete.id); write(modal.delete.id, EMPTY); await refresh(); close(); }} />}
    {modal === "history" && <HistoryDialog onClose={close} />}
    {modal === "phantom" && <PhantomDialog onClose={close} />}
  </div>;
}
