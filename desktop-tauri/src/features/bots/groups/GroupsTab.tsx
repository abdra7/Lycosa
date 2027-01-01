import type { UseQueryResult } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { EMPTY, type Message } from "../../../api/attachments";
import type { Bot } from "../../../api/bots";
import { groupApi, groupWorks, type Group } from "../../../api/botGroups";
import { friendly } from "../../../api/errors";
import { Icon } from "../../../components/icons";
import { unless } from "../../../components/message/draft";
import { useReplace } from "../../../components/message/stash";
import { useWait } from "../../../components/message/WaitingList";
import { Button, Spinner } from "../../../components/ui";
import { AddBotDialog } from "./GroupDialog";
import { GroupComposer } from "./GroupComposer";
import { GroupHead } from "./GroupHead";
import { GroupSide } from "./GroupSide";
import { Transcript } from "./Transcript";
import { drafts, useGroup } from "./useGroup";

/** The open group, or the way to the first one. */
export function GroupsTab({ groups, bots, open, onOpen, onNewGroup, onNewBot, onTemplates, onSettings }: {
  groups: UseQueryResult<Group[]>; bots: UseQueryResult<Bot[]>; open: string | null; onOpen: (id: string) => void;
  onNewGroup: () => void; onNewBot: () => void; onTemplates: () => void; onSettings: () => void;
}) {
  if (groups.isPending || bots.isPending) return <Spinner />;
  const failed = groups.isError ? groups : bots.isError ? bots : null;
  if (failed && !open) return <div className="banner error" role="alert"><span className="grow">Could not load your groups: {friendly(failed.error)}</span><Button variant="text" onClick={() => void failed.refetch()}>Retry</Button></div>;
  if (!open) {
    const few = (bots.data?.length ?? 0) < 2;
    return (
      <div className="bots-empty">
        <span className="wf-avatar big"><Icon name="chat" size={24} /></span>
        <div className="grow">
          <h3>You have no group chat yet</h3>
          <p className="muted">In a group chat several of your bots read the same messages and answer one after the other, and nothing happens on your computer without your yes.{few ? " It needs at least two bots." : ""}</p>
        </div>
        {few ? <div className="row wrap"><Button variant="outlined" icon="grid" onClick={onTemplates}>Templates</Button><Button icon="add" onClick={onNewBot}>New Bot</Button></div>
          : <Button icon="add" onClick={onNewGroup}>New Group Chat</Button>}
      </div>
    );
  }
  return <GroupChat key={open} id={open} groups={groups.data ?? []} bots={bots.data ?? []} onOpen={onOpen} onNewGroup={onNewGroup} onSettings={onSettings} />;
}

function GroupChat({ id, groups, bots, onOpen, onNewGroup, onSettings }: { id: string; groups: Group[]; bots: Bot[]; onOpen: (id: string) => void; onNewGroup: () => void; onSettings: () => void }) {
  const { page, acting, act, older } = useGroup(id);
  const [draft, setDraft] = useState(drafts.get(id) ?? EMPTY);
  const [adding, setAdding] = useState(false);
  const [side, setSide] = useState(false); // on a narrow window it is a drawer
  useEffect(() => { drafts.set(id, draft); }, [id, draft]);
  const edit = useReplace(draft, setDraft);
  const wait = useWait({ group_id: id }, page.refetch, (message) => setDraft((now) => unless(now, message)));
  if (!page.data) return page.isError ? <div className="banner error" role="alert"><span className="grow">Could not open this group: {friendly(page.error)}</span><Button variant="text" onClick={() => void page.refetch()}>Retry</Button></div> : <Spinner />;
  const { group } = page.data;
  const works = groupWorks(group);
  const stop = () => void act(() => groupApi.stop(id));
  const send = async (message: Message, now: boolean) => {
    setDraft(EMPTY);
    if (works) return void wait(message, now);
    // it comes back when it was refused, unless something new was typed meanwhile
    if (!(await act(() => groupApi.say(id, message)))) setDraft((now) => unless(now, message));
  };
  return (
    <section className="group" aria-label={group.name}>
      <GroupHead group={group} groups={groups} works={works} acting={acting} onOpen={onOpen} onNewGroup={onNewGroup} onStop={stop} onInvite={() => setAdding(true)} onSide={() => setSide(!side)} side={side} />
      <div className="group-main">
        <Transcript page={page.data} works={works} acting={acting} act={act} onOlder={older} refresh={page.refetch} onEdit={edit} />
        <GroupComposer group={group} question={page.data.question} works={works} value={draft} onChange={setDraft} onSend={(message, now) => void send(message, now)} onStop={stop} onSettings={onSettings} />
      </div>
      <GroupSide page={page.data} open={side} onClose={() => setSide(false)} onAdd={() => setAdding(true)} />
      {adding && <AddBotDialog group={group} bots={bots} onClose={() => setAdding(false)} onAdd={async (participants) => { if (await act(() => groupApi.update(id, { participants }))) setAdding(false); }} />}
    </section>
  );
}
