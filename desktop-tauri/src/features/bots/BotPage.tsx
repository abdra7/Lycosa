import { Fragment, useCallback, useState, type ReactNode } from "react";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";

import { botApi, botState } from "../../api/bots";
import { agentIsBusy } from "../../api/cli";
import { friendly } from "../../api/errors";
import { useNodes } from "../../api/queries";
import { Icon } from "../../components/icons";
import { MenuButton, type MenuItem } from "../../components/menu";
import { Tabs } from "../../components/page";
import { Button, Spinner } from "../../components/ui";
import { useNav } from "../../state/nav";
import { SideCards, TopTitle } from "../shell/slots";
import { AGENT_MODES } from "../tasks/AgentTimeline";
import { StateChip } from "../workflows/board/AgentCard";
import { colorStyle } from "../workflows/board/color";
import { botDeeds } from "./BotCard";
import { BotChatTab } from "./BotChatTab";
import { BotOverview } from "./BotOverview";
import { BotSettings } from "./BotSettings";
import { ChatsPanel } from "./ChatsPanel";
import { botIcon, modelText } from "./look";
import { NEW } from "./text";
import { BOTS, useBotActions, useBots } from "./useBots";
import { useSending } from "./useSending";

export type BotTab = "chat" | "overview" | "settings";
const TABS: { value: BotTab; label: string }[] = [{ value: "chat", label: "Chat" }, { value: "overview", label: "Overview" }, { value: "settings", label: "Settings" }];

/** One bot: its chats, what it is and may do, and its settings. */
export function BotPage({ botId, first, chatId = null }: { botId: string; first: BotTab; /** The chat that is open at first; else the newest. */ chatId?: string | null }) {
  const nav = useNav();
  const queries = useQueryClient();
  const actions = useBotActions();
  const bots = useBots();
  const [tab, setTab] = useState<BotTab>(first);
  const [chosen, setChosen] = useState<string | null>(chatId);
  const sending = useSending(botId, setChosen);
  const asked = chosen === NEW ? null : chosen;
  const page = useQuery({
    queryKey: [...BOTS, botId, asked],
    queryFn: () => botApi.page(botId, asked),
    placeholderData: keepPreviousData,
    // a client has 120 requests a minute, and the timeline of a bot that works
    // with tools takes 60 of them (useAgentEvents)
    refetchInterval: ({ state: { data } }) => (data?.chat && agentIsBusy(data.chat) ? 4_000 : sending.any || data?.chats.some((c) => c.working || c.waiting) ? 2_000 : 6_000),
  });
  const refresh = useCallback(() => queries.invalidateQueries({ queryKey: BOTS }), [queries]);
  const nodes = useNodes();

  if (!page.data) return <div className="bots-page">{page.isError ? <div className="banner error" role="alert"><span className="grow">Could not open this bot: {friendly(page.error)}</span><Button variant="text" onClick={nav.back}>All bots</Button><Button variant="text" onClick={() => void page.refetch()}>Retry</Button></div> : <div className="fill-center"><Spinner /></div>}</div>;
  const { bot, chats } = page.data;
  // the chat used last opens first
  const open = chosen ?? chats[0]?.id ?? NEW;
  if (chosen === null && open !== NEW) setChosen(open);
  const chat = page.data.chat?.id === open ? page.data.chat : null;
  const busy = actions.busy === bot.id;
  const show = (id: string) => { setChosen(id); setTab("chat"); };
  const { settings } = bot;
  const facts: [string, ReactNode][] = [
    ["State", <StateChip key="s" state={botState(bot)} />],
    ["Model", modelText(bot, nodes.data)],
    ["Mode", AGENT_MODES.find((m) => m.value === settings.agent.mode)?.label ?? "Chat"],
    ...(settings.knowledge_collection ? [["Knowledge", settings.knowledge_collection] as [string, ReactNode]] : []),
    ["Chats", chats.length],
  ];
  const ways: MenuItem[] = [{ icon: "chat", label: "Chat", run: () => setTab("chat") }, { icon: "info", label: "Overview", run: () => setTab("overview") }, { icon: "settings", label: "Bot settings", run: () => setTab("settings") }];
  const others = (bots.data ?? []).filter((b) => b.id !== bot.id);
  return (
    <div className="bots-page" style={colorStyle(bot.color)}>
      <ChatsPanel bot={bot} chats={chats} open={tab === "chat" ? open : null} onOpen={show} onBack={nav.back} />
      <TopTitle><MenuButton className="title-pill" label={`Bot: ${bot.name}`} title="Another chat or bot" groups={[
        { title: "Chats", items: [...chats.slice(0, 8).map((c) => ({ icon: "chat", label: c.name, chosen: c.id === open, run: () => show(c.id) })), { icon: "add", label: "New chat", run: () => show(NEW) }] },
        { title: "Bots", items: [...others.slice(0, 8).map((b) => ({ icon: botIcon(b), label: b.name, run: () => nav.open({ kind: "bot", place_id: b.id, session_id: null }) })), { icon: "back", label: "All bots", run: nav.back }] },
      ]}><Icon name={botIcon(bot)} size={15} /><strong className="ellipsis"><bdi>{bot.name}</bdi></strong><span className="muted">bot</span><Icon name="chevron" size={13} /></MenuButton></TopTitle>
      <SideCards><section className="side-card" aria-label="This bot">
        <h2><Icon name={botIcon(bot)} size={17} /><span className="ellipsis" title={bot.name}>{bot.name}</span></h2>
        <dl>{facts.map(([what, value]) => <div key={what}><dt>{what}</dt><dd title={typeof value === "string" ? value : undefined}>{typeof value === "string" ? <bdi className="ellipsis">{value}</bdi> : value}</dd></div>)}</dl>
        {([["Open", ways], ["Actions", botDeeds(bot, actions, { copied: nav.back, gone: nav.back })]] as const).map(([title, items]) => <Fragment key={title}><h3>{title}</h3>{items.map((i) => <button key={i.label} type="button" className={`side-row${i.danger ? " danger" : ""}`} disabled={i.disabled} onClick={i.run}><Icon name={i.icon} size={16} />{i.label}</button>)}</Fragment>)}
      </section></SideCards>
      <header className="bots-page-head">
        <span className="wf-avatar big"><Icon name={botIcon(bot)} size={24} /></span>
        <div className="grow">
          <div className="row"><h1 className="ellipsis" title={bot.name}>{bot.name}</h1><StateChip state={botState(bot)} /></div>
          {bot.description && <p className="small muted ellipsis" dir="auto" title={bot.description}>{bot.description}</p>}
        </div>
        {bot.stopped ? <Button icon="play" busy={busy} onClick={() => void actions.start(bot)}>Start</Button> : <Button variant="outlined" icon="stop" busy={busy} title="It takes no messages until you start it again" onClick={() => void actions.stop(bot)}>Stop bot</Button>}
      </header>
      <Tabs label={bot.name} tabs={TABS} value={tab} onChange={setTab}>
        {tab === "chat" && <BotChatTab bot={bot} chats={chats} chat={chat} open={open} loading={open !== NEW && !chat} sending={sending} starting={busy} onStart={() => void actions.start(bot)} onOpen={setChosen} refresh={refresh} />}
        {tab === "overview" && <BotOverview bot={bot} chats={chats} onSettings={() => setTab("settings")} onOpen={show} />}
        {tab === "settings" && <BotSettings key={bot.id} bot={bot} busy={busy} refresh={refresh}
          onDuplicate={async () => { const copy = await actions.duplicate(bot); if (copy) nav.back(); }}
          onDelete={async () => { if (await actions.remove(bot)) nav.back(); }} />}
      </Tabs>
      {actions.element}
    </div>
  );
}
