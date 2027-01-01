// A long pasted text stands in the box as a small file, at its place in the sentence. The box
// is an ordinary text field: writing, undo, Arabic and the cursor stay the system's own. The
// file is a few characters in it that belong together, and MessageBox draws over them.

import { inBrackets, isPicture, isText, MAX_ATTACHMENTS, MAX_MESSAGE_CHARS, type Beside, type Message, type PastedText } from "../../api/attachments";

/** Longer than this, a pasted text becomes a file. */
export const LONG_PASTE = 4_000;

// the file is a piece of its own: it doesn't turn an Arabic line around, nor the line it
const OPEN = "\u2066";
const CLOSE = "\u2069";
/** Room for the file's icon. */
export const GAP = "\u00a0\u00a0\u00a0";

export const sizeOf = (chars: number) => `${Math.max(1, Math.round(chars / 1024)).toLocaleString("en-US")} KB`;
export const detailsOf = (chars: number, lines: number) => `${chars.toLocaleString("en-US")} characters · ${lines.toLocaleString("en-US")} line${lines === 1 ? "" : "s"}`;
export const linesOf = (text: string) => text.split("\n").length;

/** The name and the size as they stand in the box: they never break in two lines. */
export const nameIn = (p: PastedText) => p.name.replaceAll("-", "\u2011");
export const sizeIn = (p: PastedText) => `\u00a0${sizeOf(p.text.length).replace(" ", "\u00a0")}`;
const written = (p: PastedText) => OPEN + GAP + nameIn(p) + sizeIn(p) + CLOSE;

/** The message as the text of the box, and back. */
export const shown = ({ text, pasted }: Message) => pasted.filter(isText).reduce((all, p) => all.replaceAll(inBrackets(p.name), written(p)), text);
export const readBack = (box: string, pasted: Beside[]): Message => ({ text: pasted.filter(isText).reduce((all, p) => all.replaceAll(written(p), inBrackets(p.name)), box), pasted });

export interface Place { from: number; to: number; pasted: PastedText }

/** Where the files stand in the text of the box. */
export function places(box: string, pasted: readonly Beside[]): Place[] {
  const found: Place[] = [];
  for (const p of pasted.filter(isText)) {
    const word = written(p);
    for (let from = box.indexOf(word); from >= 0; from = box.indexOf(word, from + word.length)) found.push({ from, to: from + word.length, pasted: p });
  }
  return found.sort((a, b) => a.from - b.from);
}

const edges = (text: string) => text.split(OPEN).length + text.split(CLOSE).length;
const loose = (text: string, pasted: readonly Beside[]) => edges(pasted.filter(isText).reduce((all, p) => all.replaceAll(written(p), ""), text));

/** A file goes as a whole. When a change took only a part of it, the rest goes too: the new
 * text and its cursor. Null: nothing was broken. */
export function repaired(before: string, after: string, pasted: readonly Beside[]): { text: string; cursor: number } | null {
  if (loose(after, pasted) <= loose(before, pasted)) return null;
  const least = Math.min(before.length, after.length);
  let start = 0;
  while (start < least && before[start] === after[start]) start++;
  let same = 0;
  while (same < least - start && before[before.length - 1 - same] === after[after.length - 1 - same]) same++;
  const put = after.slice(start, after.length - same);
  let from = start;
  let to = before.length - same;
  for (const place of places(before, pasted)) {
    if (from === to && place.from < from && from < place.to) from = to = place.to; // written inside: it comes after
    else if (place.from < to && place.to > from) { from = Math.min(from, place.from); to = Math.max(to, place.to); }
  }
  return { text: before.slice(0, from) + put + before.slice(to), cursor: from + put.length };
}

/** The cursor is never inside a file: it jumps to the side it was going to. */
export function beside(at: number, last: number, files: readonly Place[]): number {
  const file = files.find((p) => p.from < at && at < p.to);
  return !file ? at : last <= file.from ? file.to : last >= file.to ? file.from : at - file.from < file.to - at ? file.from : file.to;
}

/** A pasted text that becomes a file, with the next free number. Null: it is text. */
export function asFile(text: string, before: readonly Beside[], named: number): PastedText | null {
  if (text.length <= LONG_PASTE || named >= MAX_ATTACHMENTS) return null;
  const last = Math.max(0, ...before.map((p) => Number(/^pasted-text-(\d+)\.txt$/.exec(p.name)?.[1] ?? 0)));
  return { name: `pasted-text-${last + 1}.txt`, text };
}

/** The pasted texts that the message still names: one that was deleted stays in the draft
 * only so that Ctrl + Z can bring it back. A picture is there until its X. */
export const named = ({ text, pasted }: Message) => pasted.filter((p) => isPicture(p) || text.includes(inBrackets(p.name)));
export const hasContent = (draft: Message) => !!draft.text.trim() || draft.pasted.some(isPicture);

/** What is sent. Null: there is nothing to send, or it is too long. */
export function ready(draft: Message): Message | null {
  const pasted = named(draft);
  // pictures without a word are a message too: then their names are its text
  const message = { text: draft.text.trim() || pasted.filter(isPicture).map((p) => inBrackets(p.name)).join(" "), pasted };
  return message.text && !tooLong(message) ? message : null;
}

/** Why it can't be sent, in words. Nothing is cut. */
export function tooLong(draft: Message): string | null {
  const files = named(draft).filter(isText);
  const size = draft.text.trim().length + files.reduce((sum, p) => sum + p.text.length, 0);
  if (size <= MAX_MESSAGE_CHARS) return null;
  return `Too long: ${size.toLocaleString("en-US")} of ${MAX_MESSAGE_CHARS.toLocaleString("en-US")} characters. ${files.length ? "Take a pasted text out." : "Make it shorter."}`;
}

/** What was written while something else was on its way is kept. */
export const unless = (now: Message, back: Message) => (hasContent(now) ? now : back);
