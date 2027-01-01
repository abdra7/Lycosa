import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import type { AgentEvent } from "../../api/types";
import { PictureView } from "../../components/PictureView";
import { useSeen } from "../../components/useSeen";

// What the agent's model saw of a web page, in the chat (ADR-084). The controller keeps it
// with the chat (ADR-086); of one that made room for newer ones only the line is left.

export interface Mouse { x: number; y: number }
interface Shown { id: string; line: string; mouse?: Mouse }

export const picturesOf = (events: readonly AgentEvent[] | undefined): Shown[] =>
  (events ?? []).filter((e) => e.kind === "tool_result" && e.payload["picture_id"]).map((e) => ({ id: String(e.payload["picture_id"]), line: String(e.payload["picture"]), mouse: e.payload["mouse"] as Mouse | undefined }));

/** Which of them the controller still has: one question for a whole chat, asked again
 * when a new picture came. */
function useKept(session: string, newest: string) {
  return useQuery({ queryKey: ["agent", "pictures", session, newest], queryFn: () => api.agentPictures(session), staleTime: Infinity, retry: false });
}

function usePicture(session: string, id: string, wanted: boolean) {
  const picture = useQuery({ queryKey: ["agent", "picture", session, id], queryFn: () => api.agentPicture(session, id), enabled: wanted, staleTime: Infinity, retry: false });
  return { src: picture.data ? `data:image/png;base64,${picture.data.base64}` : null, base64: picture.data?.base64 ?? null, gone: picture.isError };
}

/** Where the agent clicked, with its name, as in the window of its browser. */
function AgentMouse({ at, name }: { at: Mouse; name: string }) {
  return <span className="agent-mouse" aria-hidden="true" style={{ left: `${(100 * at.x) / 1280}%`, top: `${(100 * at.y) / 720}%` }}>
    <svg width="22" height="24" viewBox="0 0 22 24"><path d="M1 1 L1 18 L6 13.5 L9.5 21 L13 19.5 L9.5 12.5 L16 12 Z" fill="#111" stroke="#fff" strokeWidth="1.5" strokeLinejoin="round" /></svg>
    <span>{name}</span>
  </span>;
}

/** The picture under its line. A click makes it big. */
export function PagePicture({ session, id, line, mouse, name }: { session: string; id: string; line: string; mouse?: Mouse; name: string }) {
  const events = useQueryClient().getQueryData<AgentEvent[]>(["agent", "events", session]);
  const all = useMemo(() => picturesOf(events), [events]);
  const kept = useKept(session, all[all.length - 1]?.id ?? id);
  const place = useRef<HTMLDivElement>(null);
  const seen = useSeen(place);
  const here = !!kept.data?.pictures.includes(id);
  const { src, gone } = usePicture(session, id, here && seen);
  const [open, setOpen] = useState(false);
  if (gone || (kept.isFetched && !here)) return null;
  return <div ref={place} className="page-picture">
    {src ? <button type="button" aria-label={`Open ${line}`} onClick={() => setOpen(true)}><img src={src} alt={line} />{mouse && <AgentMouse at={mouse} name={name} />}</button> : <span className="page-picture-wait" />}
    {open && <PagePictureView session={session} name={name} first={id} pictures={all.filter((p) => kept.data?.pictures.includes(p.id))} onClose={() => setOpen(false)} />}
  </div>;
}

/** The last pictures of some steps, small, and how many more there are. */
export function SmallPictures({ session, events, name }: { session: string; events: readonly AgentEvent[]; name: string }) {
  const all = picturesOf(events);
  const kept = useKept(session, all[all.length - 1]!.id);
  const there = all.filter((p) => kept.data?.pictures.includes(p.id));
  const [open, setOpen] = useState<string | null>(null);
  if (!there.length) return null;
  const more = there.length - 3;
  return <span className="steps-pictures">
    {more > 0 && <button type="button" className="muted" aria-label={`Open the other ${more} pictures`} onClick={() => setOpen(there[0]!.id)}>+{more}</button>}
    {there.slice(-3).map((p) => <SmallPicture key={p.id} session={session} picture={p} onOpen={() => setOpen(p.id)} />)}
    {open && <PagePictureView session={session} name={name} first={open} pictures={there} onClose={() => setOpen(null)} />}
  </span>;
}

function SmallPicture({ session, picture, onOpen }: { session: string; picture: Shown; onOpen: () => void }) {
  const { src } = usePicture(session, picture.id, true);
  return <button type="button" aria-label={`Open ${picture.line}`} title={picture.line} onClick={onOpen}>{src && <img src={src} alt="" />}</button>;
}

/** The big picture, with the ones before and after it. */
function PagePictureView({ session, name, first, pictures, onClose }: { session: string; name: string; first: string; pictures: Shown[]; onClose: () => void }) {
  const [at, setAt] = useState(() => Math.max(0, pictures.findIndex((p) => p.id === first)));
  const now = Math.min(at, pictures.length - 1);
  const shown = pictures[now] ?? { id: first, line: "" };
  const { src, base64 } = usePicture(session, shown.id, true);
  return <PictureView name={shown.line} src={src} base64={base64} at={now} count={pictures.length} onStep={setAt} onClose={onClose}
    over={shown.mouse && <AgentMouse at={shown.mouse} name={name} />} />;
}

export interface Place { picture_id: string; x: number; y: number; width: number; height: number }

/** The part of a page that a question is about, with a ring where the click goes. */
export function PlacePicture({ session, place, onGone }: { session: string; place: Place; onGone: (gone: boolean) => void }) {
  const { src, gone } = usePicture(session, place.picture_id, true);
  useEffect(() => onGone(!src), [src, onGone]);
  if (gone) return <p className="small muted">This picture isn't kept any more.</p>;
  return <div className="place-picture" style={{ maxWidth: place.width, aspectRatio: `${place.width} / ${place.height}` }}>
    {src && <><img src={src} alt="The page around the place of the click" /><span className="place-ring" style={{ left: `${(100 * place.x) / place.width}%`, top: `${(100 * place.y) / place.height}%` }} /></>}
  </div>;
}
