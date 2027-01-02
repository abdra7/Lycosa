import { modelLabel } from "../../api/agentWorkflows";
import { botState, type Bot } from "../../api/bots";
import { Chip, PickCard } from "../../components/cards";
import { MenuButton, type MenuItem } from "../../components/menu";
import { Button } from "../../components/ui";
import { StateChip } from "../workflows/board/AgentCard";
import { colorStyle } from "../workflows/board/color";
import { botAbout, botIcon } from "./look";
import type { BotTab } from "./BotPage";
import type { BotActions } from "./useBots";

/** What can be done with a bot, on its card and on its page. */
export function botDeeds(bot: Bot, actions: BotActions, after: { copied?: () => void; gone?: () => void } = {}): MenuItem[] {
  const busy = actions.busy === bot.id;
  return [
    bot.stopped ? { icon: "play", label: "Start", disabled: busy, run: () => void actions.start(bot) } : { icon: "stop", label: "Stop", disabled: busy, run: () => void actions.stop(bot) },
    { icon: "copy", label: "Duplicate", disabled: busy, run: () => void actions.duplicate(bot).then((copy) => { if (copy) after.copied?.(); }) },
    { icon: "delete", label: "Delete…", danger: true, disabled: busy, run: () => void actions.remove(bot).then((gone) => { if (gone) after.gone?.(); }) },
  ];
}

export function BotCard({ bot, actions, onOpen }: { bot: Bot; actions: BotActions; onOpen: (tab: BotTab) => void }) {
  const open: MenuItem[] = [{ icon: "chat", label: "Open", run: () => onOpen("chat") }, { icon: "info", label: "Overview", run: () => onOpen("overview") }, { icon: "settings", label: "Settings", run: () => onOpen("settings") }];
  return <PickCard name={bot.name} icon={botIcon(bot)} about={botAbout(bot) || "No description yet."} style={colorStyle(bot.color)} onOpen={() => onOpen("chat")}
    menu={<>{bot.stopped && <Button variant="tonal" icon="play" busy={actions.busy === bot.id} aria-label={`Start ${bot.name}`} onClick={() => void actions.start(bot)}>Start</Button>}<MenuButton label={`Actions for ${bot.name}`} title="More" busy={actions.busy === bot.id} groups={[open, botDeeds(bot, actions)]} /></>}
    chips={<><Chip title="Its model">{modelLabel(bot.settings)}</Chip><StateChip state={botState(bot)} /></>} />;
}
