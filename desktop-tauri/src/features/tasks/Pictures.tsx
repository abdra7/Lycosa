import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import type { AgentEvent } from "../../api/types";
import { Button, IconButton } from "../../components/ui";
import { savePicture } from "../../ipc/pictures";
import { useToast } from "../../state/toast";

// What the agent's model saw of a web page, in the chat (ADR-084). The controller keeps it
// with the chat (ADR-086); of one that made room for newer ones only the line is left.

export interface Mouse { x: number; y: number }
interface Shown { id: string; line: string; mouse?: Mouse }

const picturesOf = (events: AgentEvent[] | undefined): Shown[] =>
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

/** A long chat asks for a picture only when it comes into view. */
function useSeen(place: RefObject<HTMLElement | null>) {
  const [seen, setSeen] = useState(typeof IntersectionObserver === "undefined");
  useEffect(() => {
    if (seen || !place.current) return;
    const watch = new IntersectionObserver((entries) => { if (entries.some((e) => e.isIntersecting)) setSeen(true); }, { rootMargin: "300px" });
    watch.observe(place.current);
    return () => watch.disconnect();
  }, [seen, place]);
  return seen;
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
    {open && <PictureView session={session} name={name} first={id} pictures={all.filter((p) => kept.data?.pictures.includes(p.id))} onClose={() => setOpen(false)} />}
  </div>;
}

/** The big picture, with the ones before and after it. */
function PictureView({ session, name, first, pictures, onClose }: { session: string; name: string; first: string; pictures: Shown[]; onClose: () => void }) {
  const toast = useToast();
  const [at, setAt] = useState(() => Math.max(0, pictures.findIndex((p) => p.id === first)));
  const [real, setReal] = useState(false);
  const shown = pictures[Math.min(at, pictures.length - 1)] ?? { id: first, line: "" };
  const { src, base64 } = usePicture(session, shown.id, true);
  const last = pictures.length - 1;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "ArrowLeft") setAt((n) => Math.max(0, n - 1));
      if (e.key === "ArrowRight") setAt((n) => Math.min(last, n + 1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, last]);
  const copy = async () => {
    try {
      const bytes = Uint8Array.from(atob(base64!), (c) => c.charCodeAt(0));
      await navigator.clipboard.write([new ClipboardItem({ "image/png": new Blob([bytes], { type: "image/png" }) })]);
      toast.show("Picture copied");
    } catch {
      toast.show("Could not copy the picture; save it instead", "error");
    }
  };
  const save = async () => {
    try {
      if (await savePicture(shown.line, base64!)) toast.show("Picture saved");
    } catch (error) {
      toast.show(`Could not save the picture: ${friendly(error)}`, "error");
    }
  };
  // over the whole window: a chat card would cut it off
  return createPortal(<div className="overlay picture-view" role="dialog" aria-modal="true" aria-label={shown.line} onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
    <div className="picture-view-bar">
      <span className="grow">{shown.line}</span>
      {pictures.length > 1 && <span className="muted">{at + 1} of {pictures.length}</span>}
      <Button variant="outlined" disabled={!base64} onClick={() => void copy()}>Copy</Button>
      <Button variant="outlined" disabled={!base64} onClick={() => void save()}>Save…</Button>
      <IconButton icon="close" label="Close" onClick={onClose} autoFocus />
    </div>
    <div className={`picture-view-page ${real ? "real" : ""}`}>
      {src && <button type="button" aria-label={real ? "Fit to the window" : "Show in real size"} aria-pressed={real} onClick={() => setReal(!real)}><img src={src} alt={shown.line} />{shown.mouse && <AgentMouse at={shown.mouse} name={name} />}</button>}
    </div>
    {pictures.length > 1 && <div className="picture-view-steps">
      <Button variant="outlined" disabled={at <= 0} onClick={() => setAt(at - 1)}>Previous</Button>
      <Button variant="outlined" disabled={at >= last} onClick={() => setAt(at + 1)}>Next</Button>
    </div>}
  </div>, document.body);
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
