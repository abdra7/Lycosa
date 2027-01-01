import { useState } from "react";

import { friendly } from "../../api/errors";
import { CardGrid, NewCard } from "../../components/cards";
import { Icon } from "../../components/icons";
import { PageHeader, Tabs } from "../../components/page";
import { Button, Spinner } from "../../components/ui";
import { useNav } from "../../state/nav";
import { BotCard } from "./BotCard";
import { BotsPanel, fitsBot } from "./BotsPanel";
import { GroupDialog } from "./groups/GroupDialog";
import { GroupsTab } from "./groups/GroupsTab";
import { useGroups } from "./groups/useGroup";
import { NewBotDialog } from "./NewBotDialog";
import type { BotTemplate } from "./templates";
import { TemplatesTab } from "./TemplatesTab";
import { useBotActions, useBots } from "./useBots";

type Modal = "group" | "settings" | { new: BotTemplate | null } | null;
export type BotsTab = "bots" | "groups" | "templates";
const TABS: { value: BotsTab; label: string }[] = [{ value: "bots", label: "My Bots" }, { value: "groups", label: "Group Chat" }, { value: "templates", label: "Templates" }];

/** All bots, the open group chat, or the templates (mockup 09). */
export function BotsHome({ tab, onTab, group, onGroup }: { tab: BotsTab; onTab: (tab: BotsTab) => void; group: string | null; onGroup: (id: string | null) => void }) {
  const nav = useNav();
  const bots = useBots();
  const groups = useGroups();
  const open = groups.data?.find((g) => g.id === group) ?? groups.data?.[0] ?? null;
  const actions = useBotActions();
  const [words, setWords] = useState("");
  const [modal, setModal] = useState<Modal>(null);
  const create = (template: BotTemplate | null) => setModal({ new: template });
  const shown = (bots.data ?? []).filter(fitsBot(words));
  const inGroup = tab === "groups" && !!open;

  const mine = bots.isPending ? <Spinner />
    : bots.isError ? <div className="banner error" role="alert"><span className="grow">Could not load your bots: {friendly(bots.error)}</span><Button variant="text" onClick={() => void bots.refetch()}>Retry</Button></div>
    : !bots.data.length ? (
      <div className="card empty-card">
        <Icon name="bot" size={36} />
        <h3>You have no bots yet</h3>
        <p className="muted">A bot is a helper with a name and a job that it keeps. You say once what it should do, and which model, files and tools it may use. Then you write to it whenever you need it.</p>
        <div className="row wrap center"><Button icon="add" onClick={() => create(null)}>Create a bot</Button><Button variant="outlined" icon="copy" onClick={() => onTab("templates")}>Start from a template</Button></div>
      </div>
    ) : !shown.length ? (
      <div className="card empty-card" role="status"><p>No bot matches “{words.trim()}”. The search looks in names and descriptions.</p><Button variant="outlined" onClick={() => setWords("")}>Clear the search</Button></div>
    ) : <CardGrid>
      {shown.map((b) => <BotCard key={b.id} bot={b} actions={actions} onOpen={(to) => nav.push({ kind: "bot", botId: b.id, tab: to })} />)}
      {!words.trim() && <NewCard label="Create a bot" hint="empty, or from a template" onClick={() => create(null)} />}
    </CardGrid>;

  return <>
    <BotsPanel bots={bots.data ?? []} groups={groups.data ?? []} words={words} onWords={(next) => { setWords(next); if (next) onTab("bots"); }} group={inGroup ? open.id : null} templates={tab === "templates"}
      onBot={(id) => nav.push({ kind: "bot", botId: id })} onGroup={(id) => { onGroup(id); onTab("groups"); }} onNew={() => create(null)} onNewGroup={() => setModal("group")} onTemplates={() => onTab("templates")} />
    <div className={`bots-home ${inGroup ? "in-group" : "page-middle wide"}`}>
      {inGroup ? <h1 className="unseen">Bots</h1> : <PageHeader title="Bots" about="Helpers with a name and a job that they keep. Open one to write to it, or let several of them work in one chat." />}
      <Tabs label="Bots" tabs={TABS} value={tab} onChange={onTab} end={<div className="page-deeds">
        {tab === "groups" ? <><Button variant="outlined" icon="add" onClick={() => setModal("group")}>New Group Chat</Button>{open && <Button variant="text" icon="settings" onClick={() => setModal("settings")}>Group Settings</Button>}</>
          : bots.data?.length ? <Button variant="outlined" icon="add" onClick={() => create(null)}>Create a bot</Button> : null}
      </div>}>
        {tab === "templates" ? <TemplatesTab onUse={create} />
          : tab === "groups" ? <GroupsTab groups={groups} bots={bots} open={open?.id ?? null} onOpen={onGroup} onNewGroup={() => setModal("group")} onNewBot={() => create(null)} onTemplates={() => onTab("templates")} onSettings={() => setModal("settings")} />
          : mine}
      </Tabs>
    </div>
    {modal === "group" && <GroupDialog group={null} bots={bots.data ?? []} onClose={() => setModal(null)} onDone={(id) => { setModal(null); onGroup(id); onTab("groups"); }} />}
    {modal === "settings" && open && <GroupDialog key={open.id} group={open.id} bots={bots.data ?? []} onClose={() => setModal(null)} onDone={(id) => { setModal(null); if (!id) onGroup(null); }} />}
    {modal && typeof modal === "object" && <NewBotDialog template={modal.new} bots={bots.data ?? []} onClose={() => setModal(null)} onCreated={(id) => { setModal(null); nav.push({ kind: "bot", botId: id }); }} />}
    {actions.element}
  </>;
}
