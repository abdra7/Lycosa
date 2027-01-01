import { useCallback, useState } from "react";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";

import { botApi, botState } from "../../api/bots";
import { agentIsBusy } from "../../api/cli";
import { friendly } from "../../api/errors";
import { Icon } from "../../components/icons";
import { Button, IconButton, Spinner } from "../../components/ui";
import { useNav } from "../../state/nav";
import { StateChip } from "../workflows/board/AgentCard";
import { colorStyle } from "../workflows/board/color";
import { BotChatTab } from "./BotChatTab";
import { BotOverview } from "./BotOverview";
import { BotSettings } from "./BotSettings";
import { botIcon } from "./look";
import { NEW } from "./text";
import { BOTS, useBotActions } from "./useBots";
import { useSending } from "./useSending";

export type BotTab = "chat" | "overview" | "settings";
const TABS: { value: BotTab; label: string }[] = [{ value: "chat", label: "Chat" }, { value: "overview", label: "Overview" }, { value: "settings", label: "Settings" }];

/** One bot: its chats, what it is and may do, and its settings. */
export function BotPage({ botId, first, chatId = null }: { botId: string; first: BotTab; /** The chat that is open at first; else the newest. */ chatId?: string | null }) {
  const nav = useNav();
  const queries = useQueryClient();
  const actions = useBotActions();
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
  const back = <IconButton icon="back" label="All bots" onClick={nav.back} />;

  if (!page.data) return <div className="bots-page"><header className="bots-page-head">{back}<h1>Bot</h1></header>{page.isError ? <div className="banner error" role="alert"><span className="grow">Could not open this bot: {friendly(page.error)}</span><Button variant="text" onClick={() => void page.refetch()}>Retry</Button></div> : <Spinner />}</div>;
  const { bot, chats } = page.data;
  // the chat used last opens first
  const open = chosen ?? chats[0]?.id ?? NEW;
  if (chosen === null && open !== NEW) setChosen(open);
  const chat = page.data.chat?.id === open ? page.data.chat : null;
  const busy = actions.busy === bot.id;
  return (
    <div className="bots-page" style={colorStyle(bot.color)}>
      <header className="bots-page-head">
        {back}
        <span className="wf-avatar big"><Icon name={botIcon(bot)} size={24} /></span>
        <div className="grow">
          <div className="row"><h1 className="ellipsis" title={bot.name}>{bot.name}</h1><StateChip state={botState(bot)} /></div>
          {bot.description && <p className="small muted ellipsis" dir="auto" title={bot.description}>{bot.description}</p>}
        </div>
        {bot.stopped ? <Button icon="play" busy={busy} onClick={() => void actions.start(bot)}>Start</Button> : <Button variant="outlined" icon="stop" busy={busy} title="It takes no messages until you start it again" onClick={() => void actions.stop(bot)}>Stop bot</Button>}
      </header>
      <div className="wf-tabs" role="tablist" aria-label={bot.name} onKeyDown={(e) => {
        const move = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
        if (!move) return;
        const next = TABS[(TABS.findIndex((t) => t.value === tab) + move + TABS.length) % TABS.length]!.value;
        setTab(next);
        document.getElementById(`bots-tab-${next}`)?.focus();
      }}>
        {TABS.map((t) => <button key={t.value} type="button" role="tab" id={`bots-tab-${t.value}`} aria-selected={tab === t.value} aria-controls="bots-tab-body" tabIndex={tab === t.value ? 0 : -1} onClick={() => setTab(t.value)}>{t.label}</button>)}
      </div>
      <div className={`bots-tab-body is-${tab}`} role="tabpanel" id="bots-tab-body" aria-labelledby={`bots-tab-${tab}`}>
        {tab === "chat" && <BotChatTab bot={bot} chats={chats} chat={chat} open={open} loading={open !== NEW && !chat} sending={sending} starting={busy} onStart={() => void actions.start(bot)} onOpen={setChosen} refresh={refresh} />}
        {tab === "overview" && <BotOverview bot={bot} chats={chats} onSettings={() => setTab("settings")} onOpen={(id) => { setChosen(id); setTab("chat"); }} />}
        {tab === "settings" && <BotSettings key={bot.id} bot={bot} busy={busy} refresh={refresh}
          onDuplicate={async () => { const copy = await actions.duplicate(bot); if (copy) nav.back(); }}
          onDelete={async () => { if (await actions.remove(bot)) nav.back(); }} />}
      </div>
      {actions.element}
    </div>
  );
}
