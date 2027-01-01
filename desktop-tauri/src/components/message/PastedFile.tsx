import { useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useQuery } from "@tanstack/react-query";

import { attachmentText, type AttachmentInfo, type PastedText } from "../../api/attachments";
import { friendly } from "../../api/errors";
import { Icon } from "../icons";
import { Button, Dialog, Spinner, useCopy } from "../ui";
import { detailsOf, linesOf, sizeOf } from "./draft";

/** A pasted text, before it is sent or after. */
export type Pasted = PastedText | AttachmentInfo;

const charsOf = (p: Pasted) => ("text" in p ? p.text.length : p.chars);
export const aboutFile = (p: Pasted) => detailsOf(charsOf(p), "text" in p ? linesOf(p.text) : p.lines);

/** A pasted text in a message that was sent: a click shows all of it. */
export function PastedFile({ file }: { file: Pasted }) {
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" className="paste" title={`${file.name}\n${aboutFile(file)}`} aria-label={`Open ${file.name}`} onClick={() => setOpen(true)}>
      <Icon name="file" size={15} /><u>{file.name}</u> <small>{sizeOf(charsOf(file))}</small>
    </button>
    {open && <PastedDialog file={file} onClose={() => setOpen(false)} />}
  </>;
}

/** The whole text, to read and to copy. */
export function PastedDialog({ file, onClose }: { file: Pasted; onClose: () => void }) {
  return "text" in file ? <TextDialog file={file} text={file.text} onClose={onClose} /> : <KeptDialog file={file} onClose={onClose} />;
}

function KeptDialog({ file, onClose }: { file: AttachmentInfo; onClose: () => void }) {
  const text = useQuery({ queryKey: ["attachment", file.id], queryFn: () => attachmentText(file.id), staleTime: Infinity, retry: false });
  return <TextDialog file={file} text={text.data ?? null} onClose={onClose}>
    {text.isError ? <p className="error-text" role="alert">Could not load this text: {friendly(text.error)}</p> : <Spinner />}
  </TextDialog>;
}

function TextDialog({ file, text, children, onClose }: { file: Pasted; text: string | null; children?: ReactNode; onClose: () => void }) {
  const copy = useCopy();
  // over the whole window, and with its look: a chat has its own letters
  return createPortal(<Dialog title={<>{file.name} <span className="small muted">{aboutFile(file)}</span></>} width={820} onClose={onClose}
    actions={<><Button variant="text" icon="copy" disabled={text === null} onClick={() => void copy(text!)}>Copy</Button><Button onClick={onClose} autoFocus>Close</Button></>}>
    {text === null ? children : <pre className="code mono paste-text" dir="auto" tabIndex={0}>{text}</pre>}
  </Dialog>, document.body);
}
