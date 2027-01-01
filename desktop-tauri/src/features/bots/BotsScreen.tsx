import { useState } from "react";

import { useArrival, useNav } from "../../state/nav";
import { BotPage } from "./BotPage";
import { BotsHome, type BotsTab } from "./BotsHome";
import "../../styles/cli.css";
import "../../styles/workflows.css";
import "../../styles/bots.css";
import "../../styles/bot-groups.css";

/** Bots (ADR-070) and their groups (ADR-087): all of them, or the one bot that is open. The
 * tab and the open group stay when a bot is opened and closed. */
export function BotsScreen() {
  const nav = useNav();
  const [all, setAll] = useState(false);
  const [tab, setTab] = useState<BotsTab>("bots");
  const [group, setGroup] = useState<string | null>(null);
  useArrival("group", (chat) => { setTab("groups"); setGroup(chat.place_id); });
  return (
    <div className="bots">
      {nav.view?.kind === "bot" ? <BotPage key={`${nav.view.botId} ${nav.view.chatId ?? ""}`} botId={nav.view.botId} first={nav.view.tab ?? "chat"} chatId={nav.view.chatId} /> : <BotsHome all={all} onAll={setAll} tab={tab} onTab={setTab} group={group} onGroup={setGroup} />}
    </div>
  );
}
