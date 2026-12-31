/** The browser of an agent (ADR-075) in words: its tools, its rules, its steps. */

export const BROWSER_TOOLS: Record<string, string> = {
  browser_open: "open website", browser_read: "read website", browser_look: "look at website", browser_wait: "wait for website", browser_fill: "fill in",
  browser_click: "click", browser_download: "download", browser_picture: "picture of website", browser_point: "click", browser_scroll: "scroll",
};
const RULES: Record<string, string> = {
  browser_open: "opening pages on", browser_fill: "filling in fields on", browser_click: "clicks on", browser_download: "downloads from", browser_picture: "pictures of",
};

/** `browser_click@github.com` is the rule for one action on one website. */
export function ruleName(rule: string): string {
  const [, tool, site] = /^(browser_[a-z]+)@(.+)$/.exec(rule) ?? [];
  return tool && RULES[tool] ? `${RULES[tool]} ${site}` : rule;
}

/** The page's own roles, as a person says them: `textbox "Name"` is the field "Name". */
const ROLES: Record<string, string> = { textbox: "field", searchbox: "field", spinbutton: "number", combobox: "choice", listbox: "choice", radio: "option", generic: "text" };
export const inWords = (what: string) => what.replace(/^[a-z]+(?= (?:"|without a name))/, (role) => ROLES[role] ?? role);

export interface Field { name: string; text: string }
/** The fields of a `browser_fill` call: what the page calls them, and the text for each. */
export function fieldsOf(args: Record<string, unknown>): Field[] {
  const names = Array.isArray(args["what"]) ? args["what"] : [];
  const fields = Array.isArray(args["fields"]) ? args["fields"] as Record<string, unknown>[] : [];
  return fields.map((field, i) => ({ name: inWords(String(names[i] ?? field["ref"])), text: String(field["text"] ?? "") }));
}

/** One line for the timeline; null for every other tool. */
export function browserStep(tool: unknown, args: Record<string, unknown>): string | null {
  if (!(String(tool) in BROWSER_TOOLS)) return null;
  const at = args["site"] ? ` on ${String(args["site"])}` : "";
  switch (tool) {
    case "browser_open": return String(args["url"] ?? "");
    case "browser_read": return args["part"] ? `part ${String(args["part"])}` : "";
    case "browser_look": return "";
    case "browser_scroll": return String(args["way"] ?? "");
    case "browser_wait": return `“${String(args["text"] ?? "")}”`;
    case "browser_fill": return fieldsOf(args).map((f) => f.name).join(", ").slice(0, 200) + at;
    case "browser_picture": return at.trim();
    default: return `${inWords(String(args["what"] ?? ""))}${at}`;
  }
}
