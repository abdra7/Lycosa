import { useEffect, useState } from "react";

import { friendly } from "../../api/errors";
import { Button } from "../../components/ui";
import { WaitingScreen } from "../../components/WaitingScreen";
import { activeProfile, useSession } from "../../state/session";
import { useStandalone } from "../../state/standalone";

/** One page from the first moment until Lycosa is there: it starts the controller of this
 * computer, signs in and opens the app, and nobody presses a button. It stays the same page in
 * between, so the web doesn't begin again. `onFault`: signing in by itself didn't work. */
export function StartScreen({ onElsewhere, onFault }: { onElsewhere: () => void; onFault: (why: string) => void }) {
  const { status: local, tried, wasUp, enable } = useStandalone();
  const session = useSession();
  const { status, restore, signInLocal } = session;
  const ready = status.phase === "ready" ? status : null;
  const profile = activeProfile(status);
  const [fault, setFault] = useState<string | null>(null);
  const phase = ready ? local?.phase : undefined;

  // what goes wrong is in its status too; this is for a start that didn't even begin
  useEffect(() => {
    if (phase === "off" && !tried) enable().catch((e) => setFault(friendly(e)));
  }, [phase, tried, enable]);
  const start = () => {
    setFault(null);
    enable().catch((e) => setFault(friendly(e)));
  };

  // up: the saved sign-in first, and without one the account of this computer
  const saved = !!profile?.signedIn && !!ready?.unreachable;
  const up = phase === "running" && !session.signedOut;
  useEffect(() => {
    if (!up) return;
    let gone = false;
    void (saved ? restore() : signInLocal()).catch((e) => { if (!gone) onFault(friendly(e)); });
    return () => { gone = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once for each time it comes up
  }, [up, saved]);

  const elsewhere = <Button variant="text" onClick={onElsewhere}>Use another computer</Button>;
  const why = fault ?? (phase === "error" ? local?.message ?? "Lycosa didn't start." : null);
  if (why) return <WaitingScreen still>
    <p className="error-text" role="alert">{why}</p>
    <div className="row wrap center"><Button icon="refresh" onClick={start}>Try again</Button>{elsewhere}</div>
  </WaitingScreen>;
  // only after a Stop: the app doesn't undo what the user did
  if (phase === "off" && wasUp && !local?.enabled) return <WaitingScreen still stage="Lycosa is stopped on this computer.">
    <div className="row wrap center"><Button icon="play" onClick={start}>Start</Button>{elsewhere}</div>
  </WaitingScreen>;
  return <WaitingScreen done={!phase ? null : phase === "running" ? 100 : local?.progress ?? 0} stage={!phase ? null : phase === "running" ? "Signing in" : local?.stage ?? "Starting Lycosa"}>
    {ready && elsewhere}
  </WaitingScreen>;
}
