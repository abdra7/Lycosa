// The @ in a message: finding names in a text, and the list while one is typed. The rule is
// the controller's (backend/app/services/group_turns.py): the longest name first, upper and
// lower case the same, and never inside a word or a mail address.

export interface Named { bot_id: string; name: string }
export type Piece = { text: string; bot: null } | { text: string; bot: string };

const escaped = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const pattern = (name: string) => name.normalize("NFC").trim().split(/\s+/).map(escaped).join("\\s+");
const same = (name: string) => name.normalize("NFC").trim().split(/\s+/).join(" ").toLowerCase();

/** The text in pieces: the names of bots after an @, and what stands between them. */
export function pieces(text: string, bots: readonly Named[]): Piece[] {
  const known = new Map(bots.filter((b) => b.name.trim()).map((b) => [same(b.name), b.bot_id]));
  if (!known.size) return [{ text, bot: null }];
  const names = bots.filter((b) => b.name.trim()).map((b) => b.name).sort((a, b) => b.length - a.length).map(pattern).join("|");
  const whole = text.normalize("NFC");
  const found: Piece[] = [];
  let last = 0;
  for (const match of whole.matchAll(new RegExp(`(?<![A-Za-z0-9._%+-])@(${names})(?![\\p{L}\\p{N}_])`, "giu"))) {
    if (match.index > last) found.push({ text: whole.slice(last, match.index), bot: null });
    found.push({ text: match[0], bot: known.get(same(match[1]!))! });
    last = match.index + match[0].length;
  }
  if (last < whole.length || !found.length) found.push({ text: whole.slice(last), bot: null });
  return found;
}

const RIGHT = /[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFC]/;

/** The way a text runs. An English bot name at its beginning doesn't turn an Arabic
 * message around, as the browser's own "auto" would. */
export function directionOf(text: string, bots: readonly Named[]): "rtl" | "ltr" | "auto" {
  const words = pieces(text, bots).filter((p) => p.bot === null).map((p) => p.text).join(" ");
  const first = /\p{L}/u.exec(words)?.[0];
  return first ? (RIGHT.test(first) ? "rtl" : "ltr") : "auto";
}

/** What is being typed at the cursor: a name after an @, or an action after a / at the
 * very beginning. `from`: where it starts. */
export function typing(text: string, cursor: number): { kind: "@" | "/"; from: number; search: string } | null {
  const before = text.slice(0, cursor);
  if (/^\/\S*$/.test(before)) return { kind: "/", from: 0, search: before.slice(1).toLowerCase() };
  const at = before.lastIndexOf("@");
  if (at < 0 || (at > 0 && /[A-Za-z0-9._%+-]/.test(before[at - 1]!))) return null;
  const search = before.slice(at + 1);
  return search.length <= 60 && !/[\n@]/.test(search) ? { kind: "@", from: at, search: search.toLowerCase() } : null;
}

/** The bots whose name begins with what was typed, or has a word that does. */
export function suggested<T extends Named>(search: string, bots: readonly T[]): T[] {
  const wanted = same(search);
  return bots.filter((b) => { const name = same(b.name); return name.startsWith(wanted) || name.split(" ").some((word) => word.startsWith(wanted)); })
    .filter((b) => same(b.name) !== wanted || search === search.trimEnd());
}

/** The text with the bot's name in the place of what was typed, and the new cursor. */
export function withName(text: string, from: number, to: number, name: string): { text: string; cursor: number } {
  const after = text.slice(to);
  const put = `@${name}${/^\s/.test(after) ? "" : " "}`;
  return { text: text.slice(0, from) + put + after, cursor: from + put.length + (/^\s/.test(after) ? 1 : 0) };
}
