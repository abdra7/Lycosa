import { useLayoutEffect, useRef, useState, type ClipboardEvent, type ComponentProps, type KeyboardEvent, type ReactNode, type RefObject } from "react";

import { EMPTY, inBrackets, isText, type Message, type PastedText } from "../../api/attachments";
import { useToast } from "../../state/toast";
import { Icon } from "../icons";
import type { MenuApi, MenuKeys } from "./ChoiceMenu";
import { asFile, beside, GAP, hasContent, nameIn, named, places, readBack, repaired, shown, sizeIn, tooLong, type Place } from "./draft";
import { aboutFile, PastedDialog } from "./PastedFile";
import { DraftPictures, useDropped, usePictureNote } from "./Pictures";
import { MAX_STASHED, useReplace, useStash } from "./stash";
import { StashTab } from "./StashTab";
import { typing, type Typed } from "./typing";

type Own = "value" | "onChange" | "onSelect" | "ref";

/** The box of every message: CLI, bots, groups and workflows. It grows with its text, and a
 * long pasted text becomes a file in it (ADR-088). Pictures stand above the text: pasted,
 * dropped or from the `AttachButton` beside it (ADR-090). Enter sends where `onSend` is given, and
 * Ctrl + Enter too, with `now`. Ctrl + S puts the draft aside, or brings the last one back. */
export function MessageBox({ value, onChange, onSend, onCursor, box, place, menu, onKeyDown, ...rest }: {
  value: Message;
  onChange: (message: Message) => void;
  onSend?: (now: boolean) => void;
  /** Where the cursor is, in the text of the box (`shown`). */
  onCursor?: (at: number) => void;
  box?: RefObject<HTMLTextAreaElement | null>;
  /** The session, group or workflow that it writes to. */
  place?: string;
  /** The list while an @ or a / is typed, made of a `ChoiceMenu`. */
  menu?: (typed: Typed, api: MenuApi) => ReactNode;
} & Omit<ComponentProps<"textarea">, Own>) {
  const own = useRef<HTMLTextAreaElement>(null);
  const field = box ?? own;
  const text = shown(value);
  const files = places(text, value.pasted);
  const [open, setOpen] = useState<PastedText | null>(null);
  const last = useRef(text.length); // where the cursor was
  // a file is in the draft before its name is in the box
  const pasted = useRef(value.pasted);
  const jump = useRef<number | null>(null);
  const toast = useToast();
  const stash = useStash();
  const replace = useReplace(value, onChange);
  const { attach, over } = useDropped(field, value, onChange);
  const note = usePictureNote(place, value);
  const [cursor, setCursor] = useState(text.length);
  const [closed, setClosed] = useState<string | null>(null); // the text at which Esc closed the menu
  const keys = useRef<MenuKeys>(null);
  const typed = menu && closed !== text ? typing(text, cursor) : null;
  const put = (now: string, at: number) => {
    onChange(readBack(now, pasted.current));
    setCursor(at);
    onCursor?.(at);
    jump.current = at;
    field.current?.focus();
  };
  const done = () => { if (typed) put(text.slice(0, typed.from) + text.slice(cursor), typed.from); };
  const clip = () => field.current?.closest("form")?.querySelector<HTMLButtonElement>(".attach")?.click();
  const aside = async () => {
    const draft = { text: value.text, pasted: named(value) };
    if (!hasContent(draft)) { const last = stash.list[0]; if (last) onChange(stash.take(last.id)!.message); return; }
    onChange(EMPTY);
    if (await stash.add(draft)) return;
    onChange(draft);
    toast.show(stash.list.length >= MAX_STASHED ? `The stash holds ${MAX_STASHED} drafts. Delete one first.` : "Could not put the draft aside", "error");
  };
  useLayoutEffect(() => {
    pasted.current = value.pasted;
    if (jump.current === null) return;
    field.current?.setSelectionRange(jump.current, jump.current);
    jump.current = null;
  });

  const write = (now: string) => {
    const whole = repaired(text, now, pasted.current);
    if (whole) jump.current = whole.cursor;
    onChange(readBack(whole?.text ?? now, pasted.current));
    const at = whole?.cursor ?? field.current?.selectionStart ?? now.length;
    setCursor(at);
    onCursor?.(at);
  };
  const select = () => {
    const el = field.current!;
    const [from, to] = [el.selectionStart, el.selectionEnd];
    const [start, end] = [beside(from, last.current, files), beside(to, last.current, files)];
    if (start !== from || end !== to) el.setSelectionRange(from === to ? start : Math.min(start, end), from === to ? start : Math.max(start, end), el.selectionDirection);
    last.current = el.selectionDirection === "backward" ? start : end;
    setCursor(start);
    onCursor?.(start);
  };
  const paste = (e: ClipboardEvent<HTMLTextAreaElement>) => {
    const pictures = [...e.clipboardData.files].filter((f) => f.type.startsWith("image/"));
    // a table of a spreadsheet comes as text and as its picture: the text is meant
    if (pictures.length && !e.clipboardData.getData("text/plain")) { e.preventDefault(); void attach(pictures); return; }
    const file = asFile(e.clipboardData.getData("text/plain").replaceAll("\r\n", "\n"), pasted.current, named(value).filter(isText).length);
    if (!file) return; // a short one is text, and the system writes it
    e.preventDefault();
    pasted.current = [...pasted.current, file];
    insert(e.currentTarget, shown({ text: inBrackets(file.name), pasted: [file] }));
  };
  const key = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    onKeyDown?.(e);
    if (e.defaultPrevented || e.nativeEvent.isComposing) return;
    if (typed && keys.current) {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setClosed(text); return; }
      if (keys.current.onKey(e)) { e.preventDefault(); return; }
    }
    // the place of the key, not its letter: on an Arabic keyboard it writes another one
    if (e.code === "KeyS" && (e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey) { e.preventDefault(); void aside(); return; }
    const el = e.currentTarget;
    const here = el.selectionStart === el.selectionEnd ? el.selectionStart : null;
    // beside a file these keys take all of it, and Ctrl + Z brings all of it back
    const gone = files.find((p) => (e.key === "Backspace" ? p.to === here : e.key === "Delete" && p.from === here));
    if (gone) el.setSelectionRange(gone.from, gone.to);
    else if (e.key === "Enter" && !e.shiftKey && onSend) { e.preventDefault(); onSend(e.ctrlKey || e.metaKey); }
  };
  const problem = tooLong(value);
  return <>{typed && <Menu of={menu!} typed={typed} field={field} keys={keys} put={put} done={done} clip={clip} />}<div className="message-box">
    {over && <p className="message-drop"><Icon name="gallery" size={18} />Drop the picture here</p>}
    <DraftPictures value={value} onChange={onChange} onClose={() => field.current?.focus()} />
    <div className="message-field">
      <textarea dir="auto" {...(menu ? { role: "combobox", "aria-expanded": false, "aria-autocomplete": "list" as const } : {})} {...rest} ref={field} className={files.length ? "has-files" : undefined} value={text} aria-invalid={problem ? true : undefined}
        onChange={(e) => write(e.target.value)} onSelect={select} onPaste={paste} onKeyDown={key} />
      {files.length > 0 && <Over text={text} files={files} dir={rest.dir ?? "auto"} onOpen={setOpen} />}
    </div>
    {problem && <p className="message-long" role="alert"><Icon name="warning" size={15} />{problem}</p>}
    {!problem && note && <p className={`message-long${note.blocked ? "" : " muted"}`} role={note.blocked ? "alert" : "status"}><Icon name={note.blocked ? "warning" : "info"} size={15} />{note.text}</p>}
    {open && <PastedDialog file={open} onClose={() => { setOpen(null); field.current?.focus(); }} />}
  </div><StashTab stash={stash} onTake={(message) => { replace(message); field.current?.focus(); }} /></>;
}

const Menu = ({ of, typed, ...api }: { of: (typed: Typed, api: MenuApi) => ReactNode; typed: Typed } & MenuApi) => <>{of(typed, api)}</>;

/** The same text, letter for letter on the field's own, with the files drawn as files. */
function Over({ text, files, dir, onOpen }: { text: string; files: Place[]; dir: string; onOpen: (file: PastedText) => void }) {
  return <div className="message-over" dir={dir} aria-hidden="true">
    {files.map((p, i) => <span key={p.from}>{text.slice(files[i - 1]?.to ?? 0, p.from)}{text[p.from]}<span className="message-file" title={`${p.pasted.name}\n${aboutFile(p.pasted)}`} onMouseDown={(e) => e.preventDefault()} onClick={() => onOpen(p.pasted)}>
      <span className="message-gap">{GAP}<Icon name="file" size={12} /></span><u>{nameIn(p.pasted)}</u><span className="muted">{sizeIn(p.pasted)}</span>
    </span>{text[p.to - 1]}</span>)}
    {text.slice(files[files.length - 1]!.to)}{"\u200b"}
  </div>;
}

/** Write at the cursor as if it were typed, so that Ctrl + Z knows it. */
function insert(el: HTMLTextAreaElement, text: string) {
  // no other way keeps the field's own undo; every browser has it
  if (typeof document.execCommand === "function" && document.execCommand("insertText", false, text)) return;
  el.setRangeText(text, el.selectionStart, el.selectionEnd, "end");
  el.dispatchEvent(new Event("input", { bubbles: true }));
}
