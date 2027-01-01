// Running a code block of an answer (ADR-088). Only a chat that works in a folder of a
// computer with commands offers it (features/tasks/RunHere.tsx); a group of bots never does.

import { createContext, useContext } from "react";

export interface Runner { /** The shell of the computer. */ shell: string; disabled: boolean; /** Ask the user, then run it. */ ask: (command: string) => void }

export const RunContext = createContext<Runner | null>(null);

const POWERSHELL = ["powershell", "pwsh", "ps1"];
const SH = ["bash", "sh", "shell", "zsh"];

/** Null: this block can't be run here. */
export function useRun(language: string, text: string): { disabled: boolean; ask: () => void } | null {
  const runner = useContext(RunContext);
  if (!runner || !text.trim()) return null;
  const mine = runner.shell === "powershell" ? POWERSHELL : SH;
  return mine.includes(language.toLowerCase()) ? { disabled: runner.disabled, ask: () => runner.ask(text) } : null;
}
