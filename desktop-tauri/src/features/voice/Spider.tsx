import { useEffect, useState, type CSSProperties } from "react";

import "../../styles/spider.css";

/** The rows of the picture with all frames, for the dark theme; the light ones follow below. */
const MOTIONS = {
  idle: { row: 0, frames: 40, seconds: 3.2 },
  react: { row: 1, frames: 26, seconds: 2.1 },
  sleep: { row: 2, frames: 20, seconds: 2.4 },
} as const;
const SLEEPS_AFTER = 5 * 60_000;

/** Prince, the voice assistant: the owner's pixel spider. It looks around, starts at a click and
 * then thinks, and sleeps when nobody has done anything for a while. */
export function Spider({ className = "" }: { className?: string }) {
  const [motion, setMotion] = useState<keyof typeof MOTIONS>("idle");
  const { row, frames, seconds } = MOTIONS[motion];

  useEffect(() => {
    if (motion !== "react") return;
    const calm = setTimeout(() => setMotion("idle"), MOTIONS.react.seconds * 1000);
    return () => clearTimeout(calm);
  }, [motion]);

  useEffect(() => {
    let asleep: ReturnType<typeof setTimeout>;
    const awake = () => {
      clearTimeout(asleep);
      asleep = setTimeout(() => setMotion("sleep"), SLEEPS_AFTER);
      setMotion((now) => (now === "sleep" ? "idle" : now));
    };
    awake();
    const signs = ["pointermove", "pointerdown", "keydown"] as const;
    signs.forEach((sign) => window.addEventListener(sign, awake));
    return () => { clearTimeout(asleep); signs.forEach((sign) => window.removeEventListener(sign, awake)); };
  }, []);

  return (
    <button type="button" className={`spider-button ${className}`} title="Prince, the voice assistant" aria-label="Prince, the voice assistant" onClick={() => setMotion("react")}>
      <span
        className="spider"
        data-motion={motion}
        aria-hidden="true"
        style={{ "--row": row, "--end": `${frames * -46}px`, animationDuration: `${seconds}s`, animationTimingFunction: `steps(${frames})` } as CSSProperties}
      />
      <span className="bar-name" aria-hidden="true">Voice</span>
    </button>
  );
}
