// A message and what belongs to it: long texts that were pasted into it (ADR-088), and
// pictures (ADR-090). In the message's text a pasted text has its name in brackets, at the
// place where it was pasted. A picture belongs to the whole message.

import { send } from "./send";

/** A pasted text that isn't sent yet. */
export interface PastedText { name: string; text: string }
/** A picture that isn't sent yet, in base64. */
export interface Picture {
  name: string; data: string;
  /** What was drawn on it, and how it was before: both stay until it is sent. */
  drawn?: { on: string; marks: Mark[] };
}
/** One stroke, arrow, circle or box, in the pixels of its picture. */
export interface Mark { tool: "draw" | "arrow" | "circle" | "box" | "erase"; color: string; points: [x: number, y: number][] }
export type Beside = PastedText | Picture;
/** One that is sent: its text or picture is asked for only when somebody wants to see it. */
export interface AttachmentInfo { id: string; name: string; chars: number; lines: number; media_type?: string | null; size?: number | null }

export interface Message { text: string; pasted: Beside[] }
export const EMPTY: Message = { text: "", pasted: [] };

// the controller's own limits (backend/app/schemas/attachments.py)
/** One message, its text and all its pasted texts together. */
export const MAX_MESSAGE_CHARS = 200_000;
export const MAX_ATTACHMENTS = 20;
export const MAX_PICTURES = 8;

export const isPicture = (p: Beside): p is Picture => "data" in p;
export const isText = (p: Beside): p is PastedText => "text" in p;

const kept = (id: string) => send<{ text: string; data: string | null }>({ method: "GET", path: `/api/v1/cli/attachments/${encodeURIComponent(id)}` });
export const attachmentText = async (id: string) => (await kept(id)).text;
export const attachmentPicture = async (id: string) => (await kept(id)).data!;

/** One model that a picture would go to. `sees` null: nobody said whether it can. */
export interface PictureReader { name: string; sees: boolean | null; goes_to: string | null }
/** Who gets a picture that is sent in this chat, group or workflow. */
export const pictureReaders = (place: string) => send<PictureReader[]>({ method: "GET", path: `/api/v1/cli/picture-readers/${encodeURIComponent(place)}` });

/** A sent message, to send it again. */
export const again = async (text: string, kept: readonly AttachmentInfo[] = []): Promise<Message> =>
  ({ text, pasted: await Promise.all(kept.map(async ({ id, name, media_type }) => (media_type ? { name, data: await attachmentPicture(id) } : { name, text: await attachmentText(id) }))) });

export const inBrackets = (name: string) => `[${name}]`;

/** A message as the controller takes it, its text in a field of this name. */
export const asBody = <K extends string>(field: K, { text, pasted }: Message) =>
  ({ [field]: text, ...(pasted.length ? { attachments: pasted.map((p) => (isPicture(p) ? { name: p.name, data: p.data } : p)) } : {}) }) as Record<K, string> & { attachments?: unknown[] };

const NONE: AttachmentInfo[] = [];
/** What the controller says that a message has. */
export const attachmentsOf = (payload: Record<string, unknown> | null | undefined): AttachmentInfo[] =>
  Array.isArray(payload?.["attachments"]) ? (payload["attachments"] as AttachmentInfo[]) : NONE;
