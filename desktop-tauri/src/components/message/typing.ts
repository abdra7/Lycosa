// What is being typed at the cursor of a box: a name after an @, or a command after a /. The
// menu over the box shows what fits (ChoiceMenu).

export interface Typed {
  kind: "@" | "/";
  /** Where it starts: its sign. */
  from: number;
  /** What was typed after the sign. Of a command only its name. */
  search: string;
  /** What stands after a command's name and its space; null while the name is typed. */
  rest: string | null;
}

/** A / opens the commands only where a word begins: not inside a path or a date. */
export function typing(text: string, cursor: number): Typed | null {
  const before = text.slice(0, cursor);
  const command = /(?:^|\s)\/([^\s/]*)(?: ([^\n]*))?$/.exec(before);
  // after the name, only a command at the very beginning goes on: else it is a sentence
  if (command && (command[2] === undefined || command.index === 0 && before[0] === "/")) {
    return { kind: "/", from: command.index + command[0].indexOf("/"), search: command[1]!.toLowerCase(), rest: command[2] ?? null };
  }
  const at = before.lastIndexOf("@");
  if (at < 0 || (at > 0 && /[A-Za-z0-9._%+-]/.test(before[at - 1]!))) return null;
  const search = before.slice(at + 1);
  return search.length <= 60 && !/[\n@]/.test(search) ? { kind: "@", from: at, search: search.toLowerCase(), rest: null } : null;
}

/** A command isn't a message, also one that doesn't exist: no model gets it. With a space
 * before it, or another / in it like a path, it is text. */
export const isCommand = (text: string) => /^\/[^\s/]*(\s|$)/.test(text);

/** How well it fits: 0 begins with it, 1 has it, 2 has its letters in order, null not at all. */
export function fit(search: string, text: string): number | null {
  const [wanted, whole] = [search.trim().toLowerCase(), text.toLowerCase()];
  if (whole.startsWith(wanted)) return 0;
  if (whole.includes(wanted)) return 1;
  let at = -1;
  for (const letter of wanted.replace(/\s/g, "")) { at = whole.indexOf(letter, at + 1); if (at < 0) return null; }
  return 2;
}

/** Those that fit, the best first. */
export const fitting = <T,>(search: string, all: readonly T[], textOf: (one: T) => string): T[] =>
  all.flatMap((one) => { const how = fit(search, textOf(one)); return how === null ? [] : [{ one, how }]; }).sort((a, b) => a.how - b.how).map((f) => f.one);
