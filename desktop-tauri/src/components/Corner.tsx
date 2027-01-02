import { useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { Icon } from "./icons";
import { IconButton } from "./ui";

const EDGE = 18;

/** The cards at the bottom right, on every page. They never lie over a box to write in,
 * or over the bar of a run. */
export function Corner({ children }: { children: ReactNode }) {
  const place = useRef<HTMLDivElement>(null);
  const [bottom, setBottom] = useState(EDGE);
  useLayoutEffect(() => {
    const measure = () => {
      const here = place.current?.getBoundingClientRect();
      if (!here?.width) return;
      const boxes = [...document.querySelectorAll("main :is(.wf-composer, .group-box, .talk-box, .wf-run-bar, .wf-tools)")].map((b) => b.getBoundingClientRect())
        // one that the cards would touch, and that stands at the bottom of the window
        .filter((b) => b.width && b.right > here.left && b.left < here.right && b.bottom > window.innerHeight - 160);
      setBottom(Math.min(window.innerHeight / 2, Math.max(EDGE, ...boxes.map((b) => window.innerHeight - b.top + 10))));
    };
    measure();
    window.addEventListener("resize", measure);
    const again = setInterval(measure, 1_000); // a box grows with its text, and another page has another one
    return () => { window.removeEventListener("resize", measure); clearInterval(again); };
  }, []);
  return <div ref={place} className="corner" style={{ bottom }}>{children}</div>;
}

/** One of them: who it is about, and what it says. The X only hides it. */
export function CornerCard({ icon, who, about, late, news, children, actions, onClose, closeLabel = "Hide this card" }: {
  icon: string; who: ReactNode; /** Below it: where it is from, and how much time is left. */ about?: ReactNode; /** Nothing can be done here any more. */ late?: boolean; /** It tells something, and nobody waits. */ news?: boolean;
  children: ReactNode; actions: ReactNode; onClose: () => void; closeLabel?: string;
}) {
  return <section className={`corner-card${late ? " late" : news ? " news" : ""}`}>
    <header><span className="corner-icon"><Icon name={icon} size={19} /></span><div className="grow"><p className="ellipsis own-direction">{who}</p>{about && <p className="small muted ellipsis own-direction">{about}</p>}</div><IconButton icon="close" label={closeLabel} onClick={onClose} /></header>
    {children}
    <div className="row corner-actions">{actions}</div>
  </section>;
}
