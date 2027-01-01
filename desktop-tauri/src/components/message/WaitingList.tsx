import { useState, type ReactNode } from "react";

import type { Message } from "../../api/attachments";
import { friendly } from "../../api/errors";
import { waitingApi, type Place, type Waiting } from "../../api/waiting";
import { useToast } from "../../state/toast";
import { Icon } from "../icons";
import { Button, IconButton } from "../ui";
import { OwnMessage } from "./OwnMessage";

/** What waits in a chat, below what was said. `who` is at work: "the bot", "the agent".
 * `onEdit` gets one back into the box. */
export function WaitingList({ list, who, refresh, onEdit, className }: { list: readonly Waiting[] | undefined; who: string; refresh: () => unknown; onEdit: (message: Message) => void; className?: string }) {
  const toast = useToast();
  const [busy, setBusy] = useState<string | null>(null);
  const act = async (id: string, what: () => Promise<unknown>) => {
    setBusy(id);
    try { await what(); } catch (e) { toast.show(friendly(e), "error"); } finally { await refresh(); setBusy(null); }
  };
  if (!list?.length) return null;
  return <div className="waiting" role="group" aria-label="Messages that wait">
    {list.map((w) => <div key={w.id} className={`wait${w.steer ? "" : " queued"}`}>
      <p className={`wait-line${w.problem ? " error-text" : ""}`}>
        <Icon name={w.problem ? "warning" : w.steer ? "steer" : "clock"} size={15} /><span>{stateOf(w, who)}</span>
        {w.held && <Button variant="text" disabled={busy === w.id} onClick={() => void act(w.id, () => waitingApi.send(w.id))}>Send now</Button>}
        <IconButton icon="pen" label="Change it" disabled={busy === w.id} onClick={() => void act(w.id, async () => onEdit(await waitingApi.take(w.id)))} />
        <IconButton icon="close" label="Take it out" disabled={busy === w.id} onClick={() => void act(w.id, () => waitingApi.take(w.id))} />
      </p>
      <OwnMessage className={className} text={w.text} pasted={w.attachments} />
    </div>)}
  </div>;
}

const stateOf = (w: Waiting, who: string): ReactNode =>
  w.problem ?? (w.held ? `Waits, because you stopped ${who}` : w.steer ? "Waiting to be read" : `Next, when ${who} is done`);

/** Put a message into the queue of a place. It comes back into the box when it is refused. */
export function useWait(place: Place, refresh: () => unknown, back: (message: Message) => void) {
  const toast = useToast();
  return async (message: Message, steer: boolean) => {
    try { await waitingApi.add(place, message, steer); } catch (e) { toast.show(friendly(e), "error"); back(message); } finally { void refresh(); }
  };
}
