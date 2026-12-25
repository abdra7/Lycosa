/** As the controller takes them (backend/app/schemas/bots.py). */
export const MAX_DESCRIPTION = 300;
export const MAX_INSTRUCTIONS = 5000;

/** The message under a field with too much text in it. */
export const tooLong = (text: string, max: number) => (text.trim().length > max ? `Too long: ${text.trim().length} of ${max} characters.` : null);

/** A chat is named after its first message. */
export function chatName(message: string): string {
  const line = message.trim().split("\n")[0]!.replace(/\s+/g, " ").trim();
  const letters = [...line]; // whole characters, or an emoji could be cut in two
  return letters.length > 60 ? `${letters.slice(0, 57).join("").trimEnd()}…` : line;
}

/** The chat that doesn't exist yet: its first message makes it. */
export const NEW = "new";
