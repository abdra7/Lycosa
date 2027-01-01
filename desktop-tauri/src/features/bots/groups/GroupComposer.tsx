import { useLayoutEffect, useRef, useState } from "react";

import type { Message } from "../../../api/attachments";
import type { Group, GroupQuestion } from "../../../api/botGroups";
import { Icon } from "../../../components/icons";
import { BoxHint } from "../../../components/message/BoxHint";
import { ChoiceMenu, type MenuApi } from "../../../components/message/ChoiceMenu";
import { readBack, shown } from "../../../components/message/draft";
import { MessageBox } from "../../../components/message/MessageBox";
import { AttachButton, useReady } from "../../../components/message/Pictures";
import type { Typed } from "../../../components/message/typing";
import { Spinner } from "../../../components/ui";
import { useCommands } from "../../commands/useCommands";
import { colorStyle } from "../../workflows/board/color";
import { botIcon } from "../look";
import { directionOf, suggested, withName } from "./mentions";

/** The box: a chip for each bot, a list after @, and the commands after / . Enter sends. */
export function GroupComposer({ group, question, works, value: draft, onChange, onSend, onStop, onSettings }: {
  group: Group; question: GroupQuestion | null; works: boolean; value: Message; onChange: (message: Message) => void;
  /** `now`: the bots still answer, and the next one reads it. */
  onSend: (message: Message, now: boolean) => void; onStop: () => void; onSettings: () => void;
}) {
  const box = useRef<HTMLTextAreaElement>(null);
  const value = shown(draft); // as it stands in the box: names and the cursor are looked for there
  const [cursor, setCursor] = useState(value.length);
  const bots = group.members;
  const put = (text: string, place: number) => {
    onChange(readBack(text, draft.pasted));
    setCursor(place);
    jump.current = place;
  };
  // where the cursor goes once the new text is in the box
  const jump = useRef<number | null>(null);
  useLayoutEffect(() => {
    if (jump.current === null) return;
    box.current?.focus();
    box.current?.setSelectionRange(jump.current, jump.current);
    jump.current = null;
  });
  const summer = bots.find((b) => b.sums_up && b.state !== "stopped");
  const commands = useCommands({ session: null, refresh: () => {}, place: { more: [
    ...(works ? [{ name: "stop", icon: "stop", hint: "End what the bots are doing", act: onStop }] : []),
    ...(!works && summer ? [{ name: "summary", icon: "list", hint: `${summer.name} sums up this chat`, act: () => onSend({ text: `@${summer.name} Sum up what was said in this chat.`, pasted: [] }, false) }] : []),
    { name: "settings", icon: "settings", hint: "Bots, order and permissions of this group", act: onSettings },
  ] } });
  const names = (typed: Typed, api: MenuApi) => <ChoiceMenu api={api} name="Bots in this chat" groups={[{ choices: suggested(typed.search, bots).map((b) => ({
    key: b.bot_id, icon: botIcon(b), look: colorStyle(b.color), label: b.name, hint: b.state === "stopped" ? "Switched off" : b.description,
    pick: () => { const next = withName(value, typed.from, cursor, b.name); api.put(next.text, next.cursor); },
  })) }]} />;
  const message = useReady(group.id, draft);
  const submit = (now: boolean) => { if (message) onSend(message, now); };
  const asker = question && bots.find((b) => b.bot_id === question.bot_id);
  const worker = bots.find((b) => b.state === "working");
  const hint = asker ? `${asker.name} waits for your answer above` : worker ? `${worker.name} is working…` : works ? "The bots are working… Write the next message" : "Message the group… Use @ for one bot, / for commands";
  const direction = directionOf(value, bots);
  return (<>
    <form className="group-box" onSubmit={(e) => { e.preventDefault(); submit(false); }}>
      <MessageBox box={box} place={group.id} aria-label={`Message to ${group.name}`} rows={1} dir={direction} value={draft} placeholder={hint} autoFocus
        menu={(typed, api) => (typed.kind === "@" ? names(typed, api) : commands.menu(typed, api))} onChange={onChange} onCursor={setCursor} onSend={submit} />
      {works && !!message && <BoxHint busy steers />}
      <div className="group-box-row">
        <AttachButton value={draft} onChange={onChange} />
        <div className="group-chips" role="group" aria-label="Ask one bot">
          {bots.map((b) => <button key={b.bot_id} type="button" className="own-direction" title={`Ask only ${b.name}`} onClick={() => { const next = withName(value, cursor, cursor, b.name); const space = cursor > 0 && !/\s/.test(value[cursor - 1]!) ? " " : ""; put(value.slice(0, cursor) + space + next.text.slice(cursor), next.cursor + space.length); }}>@{b.name}</button>)}
        </div>
        <button type="submit" className="wf-send" aria-label="Send" title={works ? "Send it when they are done. Ctrl + Enter: the next bot reads it" : "Send. Shift + Enter makes a new line"} disabled={!message}>{works && !question && !message ? <Spinner small /> : <Icon name="send" size={18} />}</button>
      </div>
    </form>
    {commands.windows}
  </>);
}
