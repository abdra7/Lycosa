import { useState } from "react";

import { useNav } from "../../state/nav";
import { BotPage } from "./BotPage";
import { BotsHome } from "./BotsHome";
import "../../styles/cli.css";
import "../../styles/workflows.css";
import "../../styles/bots.css";

/** Bots (ADR-070): all of them, or the one that is open. */
export function BotsScreen() {
  const nav = useNav();
  const [all, setAll] = useState(false);
  return (
    <div className="bots">
      {nav.view?.kind === "bot" ? <BotPage key={nav.view.botId} botId={nav.view.botId} first={nav.view.tab ?? "chat"} /> : <BotsHome all={all} onAll={setAll} />}
    </div>
  );
}
