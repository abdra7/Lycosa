import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { useQuery } from "@tanstack/react-query";

import { attachmentPicture, isPicture, MAX_PICTURES, pictureReaders, type AttachmentInfo, type Message, type Picture } from "../../api/attachments";
import { friendly } from "../../api/errors";
import { useToast } from "../../state/toast";
import { Icon } from "../icons";
import { PictureView } from "../PictureView";
import { IconButton } from "../ui";
import { useSeen } from "../useSeen";
import { ready } from "./draft";
import { ACCEPTED, asPicture, freeName, srcOf } from "./picture";
import { PictureEditor } from "./PictureEditor";
import { isCommand } from "./typing";

const picturesOf = (draft: Message) => draft.pasted.filter(isPicture);

/** Put pictures into a draft, from files that were chosen, pasted or dropped. */
function useAttach(value: Message, onChange: (message: Message) => void) {
  const toast = useToast();
  const now = useRef({ value, onChange }); // the user can write while a picture is prepared
  useLayoutEffect(() => { now.current = { value, onChange }; });
  return async (files: File[]) => {
    const loaded = await Promise.allSettled(files.map(asPicture));
    const draft = now.current.value;
    const pasted = [...draft.pasted];
    for (const one of loaded) {
      if (one.status === "rejected") { toast.show(friendly(one.reason), "error"); continue; }
      if (pasted.filter(isPicture).length >= MAX_PICTURES) { toast.show(`A message can have ${MAX_PICTURES} pictures`, "error"); break; }
      pasted.push({ ...one.value, name: freeName(one.value.name, pasted.map((p) => p.name)) });
    }
    if (pasted.length > draft.pasted.length) now.current.onChange({ ...draft, pasted });
  };
}

/** The clip beside a box. Ctrl + V and dropping a file do the same. */
export function AttachButton({ value, onChange, disabled, size = 18 }: { value: Message; onChange: (message: Message) => void; disabled?: boolean; size?: number }) {
  const input = useRef<HTMLInputElement>(null);
  const attach = useAttach(value, onChange);
  return <>
    <button type="button" className="icon-btn attach" aria-label="Add a picture" title="Add a picture" disabled={disabled} onClick={() => input.current?.click()}><Icon name="clip" size={size} /></button>
    <input ref={input} type="file" accept={ACCEPTED} multiple hidden onChange={(e) => { const files = [...(e.target.files ?? [])]; e.target.value = ""; void attach(files); }} />
  </>;
}

/** Pictures that are pasted into the box or dropped on its form. */
export function useDropped(field: RefObject<HTMLTextAreaElement | null>, value: Message, onChange: (message: Message) => void) {
  const attach = useAttach(value, onChange);
  const [over, setOver] = useState(false);
  const off = !!field.current?.disabled;
  const now = useRef({ attach, off });
  useLayoutEffect(() => { now.current = { attach, off: !!field.current?.disabled }; });
  useEffect(() => {
    const place = field.current?.closest("form") ?? field.current;
    if (!place) return;
    const has = (e: Event) => !now.current.off && !!(e as DragEvent).dataTransfer?.types.includes("Files");
    const drag = (e: Event) => { if (has(e)) { e.preventDefault(); setOver(true); } };
    const leave = (e: Event) => { if (!place.contains((e as DragEvent).relatedTarget as Node | null)) setOver(false); };
    const drop = (e: Event) => {
      setOver(false);
      if (!has(e)) return;
      e.preventDefault();
      void now.current.attach([...(e as DragEvent).dataTransfer!.files]);
    };
    place.addEventListener("dragover", drag);
    place.addEventListener("dragleave", leave);
    place.addEventListener("drop", drop);
    return () => { place.removeEventListener("dragover", drag); place.removeEventListener("dragleave", leave); place.removeEventListener("drop", drop); };
  }, [field]);
  return { attach, over };
}

/** The small pictures in a box. A click makes one large, and its pencil draws on it. */
export function DraftPictures({ value, onChange, onClose }: { value: Message; onChange: (message: Message) => void; onClose: () => void }) {
  const [open, setOpen] = useState<number | null>(null);
  const [draw, setDraw] = useState(false);
  const [drew, setDrew] = useState(false); // the large view comes back from drawing
  const pictures = picturesOf(value);
  if (!pictures.length) return null;
  const put = (old: Picture, next: Picture | null) => onChange({ ...value, pasted: value.pasted.flatMap((p) => (p !== old ? [p] : next ? [next] : [])) });
  const close = () => { setOpen(null); setDraw(false); setDrew(false); onClose(); };
  const shown = open === null ? null : pictures[open];
  return <div className="thumbs">
    {pictures.map((p, i) => <span key={p.name} className="thumb">
      <button type="button" className="thumb-open" aria-label={`Open ${p.name}`} title={p.name} onClick={() => setOpen(i)}><img src={srcOf(p.data)} alt="" /></button>
      <button type="button" className="thumb-x" aria-label={`Take ${p.name} out`} title="Take it out" onClick={() => { put(p, null); onClose(); }}><Icon name="close" size={13} /></button>
    </span>)}
    {shown && (draw
      ? <PictureEditor picture={shown} onCancel={() => setDraw(false)} onDone={(next) => { put(shown, next); setDraw(false); }} />
      : <PictureView name={shown.name} src={srcOf(shown.data)} at={open!} count={pictures.length} onStep={setOpen} still={drew} onClose={close} actions={<IconButton icon="pen" label="Draw on it" onClick={() => { setDraw(true); setDrew(true); }} />} />)}
  </div>;
}

/** The pictures of a message that was sent, or is on its way. */
export function SentPictures({ pictures }: { pictures: readonly (Picture | AttachmentInfo)[] }) {
  const [open, setOpen] = useState<number | null>(null);
  return <div className="sent-pictures">
    {pictures.map((p, i) => <SentPicture key={"id" in p ? p.id : p.name} picture={p} onOpen={() => setOpen(i)} />)}
    {open !== null && <SentView pictures={pictures} at={open} onStep={setOpen} onClose={() => setOpen(null)} />}
  </div>;
}

function usePicture(picture: Picture | AttachmentInfo, wanted = true) {
  const id = "id" in picture ? picture.id : null;
  const kept = useQuery({ queryKey: ["attachment", "picture", id], queryFn: () => attachmentPicture(id!), enabled: wanted && id !== null, staleTime: Infinity, gcTime: 60_000, retry: false });
  return { data: "data" in picture ? picture.data : kept.data ?? null, gone: kept.isError };
}

function SentPicture({ picture, onOpen }: { picture: Picture | AttachmentInfo; onOpen: () => void }) {
  const place = useRef<HTMLButtonElement>(null);
  const { data, gone } = usePicture(picture, useSeen(place));
  return <button ref={place} type="button" className="sent-picture" aria-label={`Open ${picture.name}`} title={picture.name} disabled={!data} onClick={onOpen}>
    {data ? <img src={srcOf(data)} alt={picture.name} /> : <span className="small muted">{gone ? "This picture isn’t kept any more" : ""}</span>}
  </button>;
}

function SentView({ pictures, at, onStep, onClose }: { pictures: readonly (Picture | AttachmentInfo)[]; at: number; onStep: (at: number) => void; onClose: () => void }) {
  const { data } = usePicture(pictures[at]!);
  return <PictureView name={pictures[at]!.name} src={data && srcOf(data)} base64={data} at={at} count={pictures.length} onStep={onStep} onClose={onClose} />;
}

/** What is to say about the pictures in a box before they are sent. `place`: the session, the
 * group of bots, the workflow, or the bot of a new chat. `blocked`: nobody there can see them. */
export function usePictureNote(place: string | undefined, draft: Message): { text: string; blocked: boolean } | null {
  const has = picturesOf(draft).length > 0;
  // its model can be changed while the picture is in the box
  const readers = useQuery({ queryKey: ["picture-readers", place], queryFn: () => pictureReaders(place!), enabled: has && !!place, refetchInterval: 5_000, retry: false });
  if (!has || !readers.data?.length) return null;
  const blind = readers.data.filter((r) => r.sees === false);
  const see = readers.data.filter((r) => r.sees !== false);
  if (!see.length) return { blocked: true, text: `${blind.length > 1 ? "None of these models can" : "This model can't"} see pictures. Choose another model, or take the picture out.` };
  const goes = [...new Set(see.flatMap((r) => r.goes_to ?? []))];
  const said = [blind.length && `${inWords(blind.map((r) => r.name))} can't see pictures.`, goes.length && `The picture goes to ${inWords(goes)}.`].filter(Boolean);
  return said.length ? { blocked: false, text: said.join(" ") } : null;
}
const inWords = (names: string[]) => (names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`);

/** What a click on Send would send, or null: nothing is there, it is too long, nobody sees its
 * picture, or it is a command. `commands`: this box has them. */
export function useReady(place: string | undefined, draft: Message, commands = true): Message | null {
  const blocked = usePictureNote(place, draft)?.blocked || (commands && isCommand(draft.text));
  return blocked ? null : ready(draft);
}
