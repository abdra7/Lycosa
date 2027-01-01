import { useState, type KeyboardEvent, type ReactNode } from "react";

import { friendly } from "../../api/errors";
import { Icon } from "../../components/icons";
import { Button, IconButton, Spinner } from "../../components/ui";
import { useNav } from "../../state/nav";
import { colorStyle } from "../workflows/board/color";
import banner from "./banner.webp";
import { BotCard } from "./BotCard";
import { GroupDialog } from "./groups/GroupDialog";
import { GroupsTab } from "./groups/GroupsTab";
import { useGroups } from "./groups/useGroup";
import { NewBotDialog } from "./NewBotDialog";
import { TEMPLATES, type BotTemplate } from "./templates";
import { TemplatesTab } from "./TemplatesTab";
import { useBotActions, useBots } from "./useBots";

/** One row on a wide window; "View all" shows the others. */
const FIRST = 4;
type Modal = "group" | "settings" | { new: BotTemplate | null } | null;
export type BotsTab = "bots" | "groups" | "templates";
const TABS: { value: BotsTab; label: string; icon: string }[] = [{ value: "bots", label: "My Bots", icon: "bot" }, { value: "groups", label: "Group Chat", icon: "chat" }, { value: "templates", label: "Templates", icon: "copy" }];

export function BotsHome({ all, onAll, tab, onTab, group, onGroup }: { all: boolean; onAll: (all: boolean) => void; tab: BotsTab; onTab: (tab: BotsTab) => void; group: string | null; onGroup: (id: string | null) => void }) {
  const nav = useNav();
  const bots = useBots();
  const groups = useGroups();
  const open = groups.data?.find((g) => g.id === group) ?? groups.data?.[0] ?? null;
  const actions = useBotActions();
  const [search, setSearch] = useState("");
  const [modal, setModal] = useState<Modal>(null);
  const create = (template: BotTemplate | null) => setModal({ new: template });
  const wanted = search.trim().toLocaleLowerCase();
  const found = (bots.data ?? []).filter((b) => `${b.name}\n${b.description}`.toLocaleLowerCase().includes(wanted));
  const none = groups.data?.length === 0;
  const onKey = (e: KeyboardEvent) => {
    const move = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!move) return;
    const next = TABS[(TABS.findIndex((t) => t.value === tab) + move + TABS.length) % TABS.length]!.value;
    onTab(next);
    document.getElementById(`bots-tab-${next}`)?.focus();
  };
  const shown = all || wanted ? found : found.slice(0, FIRST);

  const cards = bots.isPending ? <Spinner />
    : bots.isError ? <div className="banner error" role="alert"><span className="grow">Could not load your bots: {friendly(bots.error)}</span><Button variant="text" onClick={() => void bots.refetch()}>Retry</Button></div>
    : !bots.data.length ? (
      <div className="bots-empty">
        <span className="wf-avatar big"><Icon name="bot" size={24} /></span>
        <div className="grow">
          <h3>You have no bots yet</h3>
          <p className="muted">A bot is a helper with a name and a job that it keeps. You say once what it should do, and which model, files and tools it may use. Then you write to it whenever you need it.</p>
        </div>
        <Button icon="add" onClick={() => create(null)}>New Bot</Button>
      </div>
    ) : !shown.length ? (
      <div className="bots-empty" role="status">
        <p className="grow">No bot matches “{search.trim()}”. The search looks in names and descriptions.</p>
        <Button variant="outlined" onClick={() => setSearch("")}>Clear the search</Button>
      </div>
    ) : <div className="bots-cards">{shown.map((b) => <BotCard key={b.id} bot={b} actions={actions} onOpen={(tab) => nav.push({ kind: "bot", botId: b.id, tab })} />)}</div>;

  return (
    <div className={`bots-home is-${tab}`}>
      <header className="bots-head">
        {all && tab === "bots" && <IconButton icon="back" label="Back" onClick={() => onAll(false)} />}
        <span className="wf-avatar bots-tile"><Icon name="bot" size={28} /></span>
        <div className="bots-title">
          <h1>Bots</h1>
          <p>Create, manage and run powerful AI bots with ease</p>
        </div>
        <div className="bots-tools">
          <label className="bots-search"><Icon name="search" size={18} /><input type="search" aria-label="Search bots" placeholder="Search bots…" value={search} maxLength={100} onChange={(e) => { setSearch(e.target.value); if (e.target.value) onTab("bots"); }} onKeyDown={(e) => { if (e.key === "Escape") setSearch(""); }} /></label>
          <Button variant="outlined" icon="grid" onClick={() => onTab("templates")}>Templates</Button>
          <Button icon="add" onClick={() => create(null)}>New Bot</Button>
        </div>
      </header>

      <div className="bots-tabs">
        <div className="bots-tablist" role="tablist" aria-label="Bots" onKeyDown={onKey}>
          {TABS.map((t) => <button key={t.value} type="button" role="tab" id={`bots-tab-${t.value}`} aria-selected={tab === t.value} aria-controls="bots-tab-panel" tabIndex={tab === t.value ? 0 : -1} onClick={() => onTab(t.value)}><Icon name={t.icon} size={18} />{t.label}{t.value === "groups" && none && <>{" "}<span className="bots-new">New</span></>}</button>)}
        </div>
        <span className="spacer" />
        <Button variant="outlined" icon="add" onClick={() => { onTab("groups"); setModal("group"); }}>New Group Chat</Button>
        {tab === "groups" && open && <Button variant="text" icon="settings" onClick={() => setModal("settings")}>Group Settings</Button>}
      </div>

      <div className="bots-panel" role="tabpanel" id="bots-tab-panel" aria-labelledby={`bots-tab-${tab}`}>
      {tab === "templates" && <TemplatesTab onUse={create} />}
      {tab === "groups" && <GroupsTab groups={groups} bots={bots} open={open?.id ?? null} onOpen={onGroup} onNewGroup={() => setModal("group")} onNewBot={() => create(null)} onTemplates={() => onTab("templates")} onSettings={() => setModal("settings")} />}
      {tab === "bots" && <div className={all ? "" : "bots-body"}>
        <div className="bots-left">
          {!all && (
            <section className="bots-banner" aria-labelledby="bots-banner">
              <img src={banner} alt="" />
              <div>
                <p className="bots-label"><Icon name="sparkle" size={14} />Lycosa Bot Platform</p>
                <h2 id="bots-banner">Build Your AI Bot</h2>
                <p>Turn your ideas into smart bots that can chat, search, and automate tasks.</p>
                <button type="button" className="btn" onClick={() => onTab("templates")}>Explore Templates<Icon name="arrow" size={16} /></button>
              </div>
            </section>
          )}
          <Section id="bots-mine" icon="bot" title="My Bots" more={!all && bots.data?.length ? <More onClick={() => onAll(true)}>View all</More> : null}>
            {cards}
          </Section>
          {!all && (
            <Section id="bots-templates" icon="sparkle" title="Templates" more={<More onClick={() => onTab("templates")}>View all templates</More>}>
              <div className="bots-cards bots-five">
                {TEMPLATES.map((t) => (
                  <article key={t.id} className="bots-card bots-template" aria-label={t.name} style={colorStyle(t.color)}>
                    <span className="wf-avatar"><Icon name={t.icon} size={20} /></span>
                    <h3 title={t.name}>{t.name}</h3>
                    <p className="bots-about">{t.description}</p>
                    <Button variant="tonal" aria-label={`Use Template: ${t.name}`} onClick={() => create(t)}>Use Template</Button>
                  </article>
                ))}
              </div>
            </Section>
          )}
        </div>
        {!all && (
          <section className="bots-create" aria-labelledby="bots-create">
            <span className="bots-spark"><Icon name="sparkle" size={36} /></span>
            <h2 id="bots-create">Create Bot</h2>
            <p>Start building your own bot with a simple and powerful interface.</p>
            <ul>{["Add instructions", "Choose tools", "Set permissions", "Run it any time"].map((line) => <li key={line}><Icon name="check" size={18} />{line}</li>)}</ul>
            <button type="button" className="btn bots-go" onClick={() => create(null)}>Create New Bot<Icon name="arrow" size={16} /></button>
          </section>
        )}
      </div>}
      </div>
      {modal === "group" && <GroupDialog group={null} bots={bots.data ?? []} onClose={() => setModal(null)} onDone={(id) => { setModal(null); onGroup(id); onTab("groups"); }} />}
      {modal === "settings" && open && <GroupDialog key={open.id} group={open.id} bots={bots.data ?? []} onClose={() => setModal(null)} onDone={(id) => { setModal(null); if (!id) onGroup(null); }} />}
      {modal && typeof modal === "object" && <NewBotDialog template={modal.new} bots={bots.data ?? []} onClose={() => setModal(null)} onCreated={(id) => { setModal(null); nav.push({ kind: "bot", botId: id }); }} />}
      {actions.element}
    </div>
  );
}

function Section({ id, icon, title, more, children }: { id: string; icon: string; title: string; more: ReactNode; children: ReactNode }) {
  return (
    <section className="bots-section" aria-labelledby={id}>
      <header><Icon name={icon} size={20} /><h2 id={id}>{title}</h2><span className="spacer" />{more}</header>
      {children}
    </section>
  );
}
const More = ({ onClick, children }: { onClick: () => void; children: string }) => <button type="button" className="bots-more" onClick={onClick}>{children}<Icon name="arrow" size={16} /></button>;
