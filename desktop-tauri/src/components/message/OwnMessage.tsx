import type { ReactNode } from "react";

import { attachmentText, inBrackets, type AttachmentInfo, type Beside, type Picture } from "../../api/attachments";
import { friendly } from "../../api/errors";
import { useToast } from "../../state/toast";
import { Answer, type Person } from "../Answer";
import { outsideCode } from "../answerText";
import { IconButton, useCopy } from "../ui";
import { PastedFile, type Pasted } from "./PastedFile";
import { SentPictures } from "./Pictures";

/** A pasted text or a picture, before it is sent or after. */
export type Added = Beside | AttachmentInfo;
const NONE: Added[] = [];
const isImage = (p: Added): p is Picture | AttachmentInfo => "data" in p || ("id" in p && !!p.media_type);

/** What the user wrote: formatted like an answer, with his own line breaks. Copy gives it as
 * he wrote it, with the pasted texts in their places. */
export function OwnMessage({ text: sent, pasted: added = NONE, people, className = "", title, before }: {
  text: string; pasted?: readonly Added[]; people?: readonly Person[]; className?: string; title?: string; before?: ReactNode;
}) {
  const copy = useCopy();
  const toast = useToast();
  const pictures = added.filter(isImage);
  const pasted = added.filter((p): p is Pasted => !isImage(p));
  const text = pictures.length && sent === pictures.map((p) => inBrackets(p.name)).join(" ") ? "" : sent; // a message of pictures alone;
  const whole = async () => {
    try {
      const texts = await Promise.all(pasted.map((p) => ("text" in p ? p.text : attachmentText(p.id))));
      await copy(pasted.reduce((all, p, i) => all.split(inBrackets(p.name)).join(texts[i]), text));
    } catch (e) { toast.show(`Could not copy the message: ${friendly(e)}`, "error"); }
  };
  // a name inside code stays text there; its file stands below
  let open = "";
  outsideCode(text, (part) => { open += part; return part; });
  const below = pasted.filter((p) => !open.includes(inBrackets(p.name)));
  return <div className={`own ${className}`} title={title}>
    {before}
    <div className="own-text">{pictures.length > 0 && <SentPictures pictures={pictures} />}<Answer text={text} people={people} pasted={pasted} />{below.map((p) => <PastedFile key={p.name} file={p} />)}</div>
    <IconButton icon="copy" label="Copy your message" onClick={() => void whole()} />
  </div>;
}
