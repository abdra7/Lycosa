// A message and the long texts that were pasted into it (ADR-088). In the message's text a
// pasted text has its name in brackets, at the place where it was pasted.

import { send } from "./send";

/** A pasted text that isn't sent yet. */
export interface PastedText { name: string; text: string }
/** One that is: its text is asked for only when somebody wants to read it. */
export interface AttachmentInfo { id: string; name: string; chars: number; lines: number }

export interface Message { text: string; pasted: PastedText[] }
export const EMPTY: Message = { text: "", pasted: [] };

// the controller's own limits (backend/app/schemas/attachments.py)
/** One message, its text and all its pasted texts together. */
export const MAX_MESSAGE_CHARS = 200_000;
export const MAX_ATTACHMENTS = 20;

export const attachmentText = async (id: string) =>
  (await send<{ text: string }>({ method: "GET", path: `/api/v1/cli/attachments/${encodeURIComponent(id)}` })).text;

/** A sent message, to send it again. */
export const again = async (text: string, kept: readonly AttachmentInfo[] = []): Promise<Message> =>
  ({ text, pasted: await Promise.all(kept.map(async ({ id, name }) => ({ name, text: await attachmentText(id) }))) });

export const inBrackets = (name: string) => `[${name}]`;

/** A message as the controller takes it, its text in a field of this name. */
export const asBody = <K extends string>(field: K, { text, pasted }: Message) =>
  ({ [field]: text, ...(pasted.length ? { attachments: pasted } : {}) }) as Record<K, string> & { attachments?: PastedText[] };

const NONE: AttachmentInfo[] = [];
/** What the controller says that a message has. */
export const attachmentsOf = (payload: Record<string, unknown> | null | undefined): AttachmentInfo[] =>
  Array.isArray(payload?.["attachments"]) ? (payload["attachments"] as AttachmentInfo[]) : NONE;
