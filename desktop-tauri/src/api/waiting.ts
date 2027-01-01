// What the user wrote while something worked (ADR-089). The controller keeps it and sends it
// by itself, also when the app is closed.

import { asBody, type AttachmentInfo, type Message, type PastedText } from "./attachments";
import { send } from "./send";

export interface Waiting {
  id: string;
  text: string;
  attachments?: AttachmentInfo[];
  /** An agent reads it before its next step; else it is sent when the work is done. */
  steer: boolean;
  /** It isn't sent by itself any more: after Stop, or because of `problem`. */
  held: boolean;
  problem: string | null;
  created_at: string;
}

/** A session, or a group of bots. */
export type Place = { session_id: string } | { group_id: string };

const url = (id: string) => `/api/v1/waiting/${encodeURIComponent(id)}`;
export const waitingApi = {
  add: (place: Place, message: Message, steer: boolean) => send<Waiting>({ method: "POST", path: "/api/v1/waiting", body: { ...place, ...asBody("text", message), ...(steer ? { steer } : {}) } }),
  send: (id: string) => send<Waiting>({ method: "POST", path: `${url(id)}/send` }),
  /** Out again, whole. */
  take: async (id: string): Promise<Message> => {
    const { text, attachments } = await send<{ text: string; attachments: PastedText[] }>({ method: "DELETE", path: url(id) });
    return { text, pasted: attachments };
  },
};
