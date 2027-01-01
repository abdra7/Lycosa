import { useEffect, useState, type ReactNode } from "react";

import { Diagram } from "./Diagram";
import type { Piece } from "./highlight";
import { useRun } from "./run";
import { IconButton, useCopy } from "./ui";

const NAMES: Record<string, string> = {
  sh: "Shell", shell: "Shell", bash: "Bash", zsh: "Zsh", console: "Shell", powershell: "PowerShell", pwsh: "PowerShell", ps1: "PowerShell", bat: "Batch", cmd: "Batch", dos: "Batch",
  js: "JavaScript", javascript: "JavaScript", jsx: "JavaScript", ts: "TypeScript", typescript: "TypeScript", tsx: "TypeScript", py: "Python", python: "Python",
  json: "JSON", html: "HTML", xml: "XML", css: "CSS", sql: "SQL", yaml: "YAML", yml: "YAML", toml: "TOML", ini: "INI", md: "Markdown", markdown: "Markdown",
  c: "C", cpp: "C++", "c++": "C++", cs: "C#", csharp: "C#", java: "Java", kotlin: "Kotlin", kt: "Kotlin", go: "Go", rust: "Rust", rs: "Rust", php: "PHP", ruby: "Ruby", rb: "Ruby",
  swift: "Swift", dart: "Dart", lua: "Lua", r: "R", diff: "Diff", dockerfile: "Dockerfile", mermaid: "Diagram", text: "Text", txt: "Text", plaintext: "Text", plain: "Text",
};
// coloring a very long text would hold up the page
const MAX_COLORED = 50_000;

/** A code block: what language it is, its colors, and what can be done with it. */
export function AnswerCode({ language, text }: { language: string; text: string }) {
  if (language.toLowerCase() === "mermaid") return <Diagram text={text} />;
  return <Code language={language} text={text} />;
}

/** `note`: below the code, why it is shown as text. */
export function Code({ language, text, note }: { language: string; text: string; note?: ReactNode }) {
  const copy = useCopy();
  const [wrap, setWrap] = useState(false);
  const run = useRun(language, text);
  const colors = useColors(language.toLowerCase(), text);
  return <div className="answer-code" dir="ltr">
    <div className="answer-code-head">
      <span className="grow">{NAMES[language.toLowerCase()] ?? (language || "Code")}</span>
      <IconButton icon="lines" label="Wrap long lines" aria-pressed={wrap} onClick={() => setWrap(!wrap)} />
      {run && <IconButton icon="play" label="Run" disabled={run.disabled} onClick={run.ask} />}
      <IconButton icon="copy" label="Copy" onClick={() => void copy(text)} />
    </div>
    <pre className={`mono${wrap ? " wrap" : ""}`} tabIndex={0}>{colors ? draw(colors) : text}</pre>
    {note}
  </div>;
}

const draw = (pieces: Piece[]): ReactNode => pieces.map((p, i) => (typeof p === "string" ? p : <span key={i} className={p.className}>{draw(p.children)}</span>));

/** The colors come a moment after the text, and the text is there without them. */
function useColors(language: string, text: string): Piece[] | null {
  const [found, setFound] = useState<{ text: string; pieces: Piece[] | null } | null>(null);
  useEffect(() => {
    if (!language || text.length > MAX_COLORED) return;
    let on = true;
    void import("./highlight").then(({ colored }) => { if (on) setFound({ text, pieces: colored(text, language) }); }, () => {});
    return () => { on = false; };
  }, [language, text]);
  return found?.text === text ? found.pieces : null;
}
