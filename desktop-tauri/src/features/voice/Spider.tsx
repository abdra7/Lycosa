import { useEffect, useState, type CSSProperties } from "react";

import type { TalkState } from "../../api/voice";
import { PRINCE, useVoiceSettings } from "./settings";
import { useVoice } from "./useVoice";
import "../../styles/spider.css";

/** The rows of the picture with all frames, for the dark theme; the light ones follow below. */
const MOTIONS = {
  idle: { row: 0, frames: 40, seconds: 3.2 },
  react: { row: 1, frames: 26, seconds: 2.1 },
  sleep: { row: 2, frames: 20, seconds: 2.4 },
} as const;
const SLEEPS_AFTER = 5 * 60_000;

/** What it does now, and what a click does. */
const STATES: Record<TalkState, { motion: "idle" | "react"; says: string; click: string }> = {
  ended: { motion: "idle", says: "", click: "Click to talk" },
  connecting: { motion: "react", says: "connects", click: "Click to end" },
  listening: { motion: "idle", says: "listens", click: "Click to end the talk" },
  thinking: { motion: "react", says: "thinks", click: "Click to end the talk" },
  speaking: { motion: "react", says: "speaks", click: "Click to interrupt" },
  working: { motion: "react", says: "works", click: "Click to end the talk" },
  asks: { motion: "idle", says: "waits for your yes", click: "Click to end the talk" },
};

/** Prince, the voice assistant: the owner's pixel spider. It listens while its dot is green, and
 * sleeps when nobody has done anything for a while. */
export function Spider({ className = "" }: { className?: string }) {
  const voice = useVoice();
  const [asleep, setAsleep] = useState(false);
  const { motion, says, click } = STATES[voice.state];
  const { row, frames, seconds } = MOTIONS[asleep && !voice.on ? "sleep" : motion];

  useEffect(() => {
    let sleep: ReturnType<typeof setTimeout>;
    const awake = () => {
      clearTimeout(sleep);
      sleep = setTimeout(() => setAsleep(true), SLEEPS_AFTER);
      setAsleep(false);
    };
    awake();
    const signs = ["pointermove", "pointerdown", "keydown"] as const;
    signs.forEach((sign) => window.addEventListener(sign, awake));
    return () => { clearTimeout(sleep); signs.forEach((sign) => window.removeEventListener(sign, awake)); };
  }, []);

  const { wake } = useVoiceSettings();
  const label = `Prince, the voice assistant${says && `, ${says}`}`;
  return (
    <button type="button" className={`spider-button ${className}`} data-talk={voice.state} title={`${label.replace("Prince", PRINCE)}. ${click} (Ctrl + Shift + Space)${wake && !voice.on ? ", or say “Hey Prince”" : ""}`} aria-label={label} aria-pressed={voice.on} onClick={voice.click}>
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
