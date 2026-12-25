// How token counts are written. A local program that gives no count gets an
// estimate from the controller, and an estimate always shows as one (ADR-066).

export interface TokenTotals {
  prompt: number;
  completion: number;
  total: number;
  /** Lycosa estimated a part of it. */
  estimated: boolean;
  /** Turns whose provider gave no count: they are not in the sum. */
  uncounted_turns: number;
}

export const tokenCount = (total: number, estimated: boolean) => `${estimated ? "≈ " : ""}${total.toLocaleString()}`;

/** The parts of a count, and how far to trust it, for a tooltip. */
export function tokenDetails({ prompt, completion, estimated, uncounted_turns }: TokenTotals): string {
  return [
    prompt + completion > 0 ? `Tokens: ${prompt.toLocaleString()} in, ${completion.toLocaleString()} out.` : "Tokens in and out together.",
    estimated && "≈ The model's program gave no count, so Lycosa estimated it from the text.",
    uncounted_turns > 0 && `${uncounted_turns === 1 ? "1 turn has" : `${uncounted_turns} turns have`} no count and ${uncounted_turns === 1 ? "isn't" : "aren't"} in this number.`,
  ].filter(Boolean).join(" ");
}
