/** Prepares a model's text for the Markdown reader in `Answer`. */

// fenced code (closed, or still open at the end) and `inline code`
const CODE = /((?:^|\n)[ \t]*(`{3,}|~{3,})[\s\S]*?(?:\n[ \t]*\2[`~]*[ \t]*(?=\n|$)|$)|`+[^`\n]+`+)/;

const outsideCode = (text: string, change: (part: string) => string): string => {
  // split() with two groups gives: text, code, fence, text, code, fence, …
  const parts = text.split(CODE);
  return parts.map((part, i) => (i % 3 === 0 ? change(part) : i % 3 === 1 ? part : "")).join("");
};

// `$x^2$` is a formula; `$5 and $10` or `$HOME` is not
const isFormula = (body: string): boolean =>
  /\\[a-zA-Z]|\^|^[a-zA-Z]$/.test(body) || (/[-+*/=<>]/.test(body) && !/[a-zA-Z]{3}/.test(body));

/** Models write formulas as \( … \), \[ … \] and $ … $. The reader knows only
 * $$, because a single $ is money more often than not. */
const formulas = (part: string): string =>
  part
    .replace(/(^|\n)([ \t]*)\\\[([\s\S]+?)\\\][ \t]*(?=\n|$)/g, (_, start: string, indent: string, body: string) =>
      [`${start}${indent}$$`, ...body.trim().split("\n").map((line) => indent + line.trim()), `${indent}$$`].join("\n"))
    .replace(/\\\[([\s\S]+?)\\\]/g, (_, body: string) => inline(body.replace(/\s*\n\s*/g, " ")))
    .replace(/\\\((.+?)\\\)/g, (_, body: string) => inline(body))
    .replace(/(^|[^\\$\w])\$(?![\s$])([^$\n]*[^\s$\\])\$(?![\w$])/g, (all, before: string, body: string) => (isFormula(body) ? before + inline(body) : all));
const inline = (body: string): string => "$$" + body.trim() + "$$";

const CURSOR = "▍";

/** While an answer arrives, its last marks have no partner yet. They are closed
 * or left out until it comes, so that they don't flash up. */
function halfWritten(text: string): string {
  const fences = text.match(/^[ \t]*(`{3,}|~{3,})/gm)?.length ?? 0;
  if (fences % 2) return text + CURSOR; // inside code: as written
  const lastBlock = text.slice(text.lastIndexOf("\n\n") + 1);
  const waiting = /(^|\s)(\*{1,3}|_{1,3}|#{1,6}|`{1,2})$/;
  if (waiting.test(text)) return text.replace(waiting, "$1") + CURSOR;
  const bold = (lastBlock.replace(/`[^`\n]*`/g, "").match(/\*\*/g)?.length ?? 0) % 2 ? "**" : "";
  return bold ? `${text.trimEnd()}${bold}${CURSOR}` : text + CURSOR;
}

export const forReading = (text: string, streaming?: boolean): string => outsideCode(streaming ? halfWritten(text) : text, formulas);
