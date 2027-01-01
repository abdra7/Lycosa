import { useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { friendly } from "../api/errors";
import { savePicture } from "../ipc/pictures";
import { useToast } from "../state/toast";
import { asPng } from "./message/picture";
import { Button, IconButton } from "./ui";

/** One picture over the whole window, with the ones before and after it. */
export function PictureView({ name, src, base64, at, count, onStep, over, actions, still, onClose }: {
  name: string;
  src: string | null;
  /** To copy and save it. */
  base64?: string | null;
  at: number;
  count: number;
  onStep: (at: number) => void;
  /** Lies on the picture. */
  over?: ReactNode;
  actions?: ReactNode;
  /** The window was dark already, and it stays so: coming from nothing it would flash. */
  still?: boolean;
  onClose: () => void;
}) {
  const toast = useToast();
  const [real, setReal] = useState(false);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "ArrowLeft" && at > 0) onStep(at - 1);
      if (e.key === "ArrowRight" && at < count - 1) onStep(at + 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, onStep, at, count]);
  const copy = async () => {
    try {
      const bytes = Uint8Array.from(atob(await asPng(base64!)), (c) => c.charCodeAt(0));
      await navigator.clipboard.write([new ClipboardItem({ "image/png": new Blob([bytes], { type: "image/png" }) })]);
      toast.show("Picture copied");
    } catch {
      toast.show("Could not copy the picture; save it instead", "error");
    }
  };
  const save = async () => {
    try {
      if (await savePicture(name, await asPng(base64!))) toast.show("Picture saved");
    } catch (error) {
      toast.show(`Could not save the picture: ${friendly(error)}`, "error");
    }
  };
  // over the whole window: a chat card would cut it off
  return createPortal(<div className={`overlay picture-view${still ? " still" : ""}`} role="dialog" aria-modal="true" aria-label={name} onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
    <div className="picture-view-bar">
      <span className="grow own-direction">{name}{count > 1 && <span className="muted"> · {at + 1} of {count}</span>}</span>
      {actions}
      {base64 !== undefined && <>
        <Button variant="outlined" disabled={!base64} onClick={() => void copy()}>Copy</Button>
        <Button variant="outlined" disabled={!base64} onClick={() => void save()}>Save…</Button>
      </>}
      <IconButton icon="close" label="Close" onClick={onClose} autoFocus />
    </div>
    <div className="picture-view-row">
      {count > 1 && <IconButton icon="back" label="Previous" disabled={at <= 0} onClick={() => onStep(at - 1)} />}
      <div className={`picture-view-page ${real ? "real" : ""}`}>
        {src && <button type="button" aria-label={real ? "Fit to the window" : "Show in real size"} aria-pressed={real} onClick={() => setReal(!real)}><img src={src} alt={name} />{over}</button>}
      </div>
      {count > 1 && <IconButton icon="next" label="Next" disabled={at >= count - 1} onClick={() => onStep(at + 1)} />}
    </div>
  </div>, document.body);
}
