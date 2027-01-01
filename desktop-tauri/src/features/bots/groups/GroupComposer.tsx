import { useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";

import { EMPTY, type Message } from "../../../api/attachments";
import type { Group, GroupQuestion } from "../../../api/botGroups";
import { Icon } from "../../../components/icons";
import { BoxHint } from "../../../components/message/BoxHint";
import { readBack, shown } from "../../../components/message/draft";
import { MessageBox } from "../../../components/message/MessageBox";
import { AttachButton, useReady } from "../../../components/message/Pictures";
import { Spinner } from "../../../components/ui";
import { colorStyle } from "../../workflows/board/color";
import { botIcon } from "../look";
import { directionOf, suggested, typing, withName } from "./mentions";

interface Choice { key: string; icon: string; color?: string | null; label: string; hint?: string; pick: () => void }

/** The box: a chip for each bot, a list after @, and actions after / . Enter sends. */
export function GroupComposer({ group, question, works, value: draft, onChange, onSend, onStop, onSettings }: {
  group: Group; question: GroupQuestion | null; works: boolean; value: Message; onChange: (message: Message) => void;
  /** `now`: the bots still answer, and the next one reads it. */
  onSend: (message: Message, now: boolean) => void; onStop: () => void; onSettings: () => void;
}) {
  const box = useRef<HTMLTextAreaElement>(null);
  const value = shown(draft); // as it stands in the box: names and the cursor are looked for there
  const [cursor, setCursor] = useState(value.length);
  const [closed, setClosed] = useState<string | null>(null); // the text at which Escape closed the list
  const [at, setAt] = useState(0);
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
  const actions = [
    { name: "stop", icon: "stop", hint: "End what the bots are doing", when: works, act: onStop },
    { name: "summary", icon: "list", hint: summer ? `${summer.name} sums up this chat` : "", when: !works && !!summer, act: () => onSend({ text: `@${summer!.name} Sum up what was said in this chat.`, pasted: [] }, false) },
    { name: "settings", icon: "settings", hint: "Bots, order and permissions of this group", when: true, act: onSettings },
  ].filter((a) => a.when);
  const typed = closed === value ? null : typing(value, cursor);
  const run = (action: (typeof actions)[number]) => { onChange(EMPTY); setCursor(0); action.act(); };
  const choices: Choice[] = !typed ? []
    : typed.kind === "/" ? actions.filter((a) => a.name.startsWith(typed.search)).map((a) => ({ key: a.name, icon: a.icon, label: `/${a.name}`, hint: a.hint, pick: () => run(a) }))
      : suggested(typed.search, bots).map((b) => ({ key: b.bot_id, icon: botIcon(b), color: b.color, label: b.name, hint: b.state === "stopped" ? "Switched off" : b.description, pick: () => { const next = withName(value, typed.from, cursor, b.name); put(next.text, next.cursor); } }));
  const chosen = Math.min(at, choices.length - 1);
  const message = useReady(group.id, draft);
  const submit = (now: boolean) => {
    const action = actions.find((a) => `/${a.name}` === value.trim().toLowerCase());
    if (action) run(action);
    else if (message) onSend(message, now);
  };
  const onKey = (e: KeyboardEvent) => {
    if (e.nativeEvent.isComposing) return;
    const move = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (choices.length && move) { e.preventDefault(); setAt((chosen + move + choices.length) % choices.length); }
    else if (choices.length && (e.key === "Enter" || e.key === "Tab") && !e.shiftKey) { e.preventDefault(); choices[chosen]!.pick(); setAt(0); }
    else if (choices.length && e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setClosed(value); }
  };
  const asker = question && bots.find((b) => b.bot_id === question.bot_id);
  const worker = bots.find((b) => b.state === "working");
  const hint = asker ? `${asker.name} waits for your answer above` : worker ? `${worker.name} is working…` : works ? "The bots are working… Write the next message" : "Message the group… Use @ for one bot, / for actions";
  const direction = directionOf(value, bots);
  return (
    <form className="group-box" onSubmit={(e) => { e.preventDefault(); submit(false); }}>
      {choices.length > 0 && (
        <ul className="group-choices" role="listbox" id="group-choices" aria-label={typed!.kind === "@" ? "Bots in this chat" : "Actions"}>
          {choices.map((c, n) => <li key={c.key} id={`group-choice-${n}`} role="option" aria-selected={n === chosen} style={colorStyle(c.color ?? null)} onMouseDown={(e) => { e.preventDefault(); c.pick(); setAt(0); }} onMouseEnter={() => setAt(n)}>
            <Icon name={c.icon} size={16} /><strong className="own-direction">{c.label}</strong>{c.hint && <span className="small muted ellipsis own-direction">{c.hint}</span>}
          </li>)}
        </ul>
      )}
      <MessageBox box={box} place={group.id} aria-label={`Message to ${group.name}`} rows={1} dir={direction} value={draft} placeholder={hint} autoFocus
        role="combobox" aria-expanded={choices.length > 0} aria-controls="group-choices" aria-autocomplete="list" aria-activedescendant={choices.length ? `group-choice-${chosen}` : undefined}
        onChange={(next) => { onChange(next); setClosed(null); setAt(0); }} onCursor={setCursor} onKeyDown={onKey} onSend={submit} />
      {works && !!message && <BoxHint busy steers />}
      <div className="group-box-row">
        <AttachButton value={draft} onChange={onChange} />
        <div className="group-chips" role="group" aria-label="Ask one bot">
          {bots.map((b) => <button key={b.bot_id} type="button" className="own-direction" title={`Ask only ${b.name}`} onClick={() => { const next = withName(value, cursor, cursor, b.name); const space = cursor > 0 && !/\s/.test(value[cursor - 1]!) ? " " : ""; put(value.slice(0, cursor) + space + next.text.slice(cursor), next.cursor + space.length); }}>@{b.name}</button>)}
        </div>
        <button type="submit" className="wf-send" aria-label="Send" title={works ? "Send it when they are done. Ctrl + Enter: the next bot reads it" : "Send. Shift + Enter makes a new line"} disabled={!message}>{works && !question && !message ? <Spinner small /> : <Icon name="send" size={18} />}</button>
      </div>
    </form>
  );
}
