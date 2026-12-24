import { useCallback, useEffect, useState } from "react";

import { friendly } from "../../api/errors";
import { Icon } from "../../components/icons";
import { Banner, Button } from "../../components/ui";
import { transport } from "../../ipc/transport";

/** Windows Firewall can block other computers although Network is on. Shows
 * nothing where there is no such firewall, or while Network is off. */
export function FirewallNote({ port }: { port: number }) {
  const [allowed, setAllowed] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const look = useCallback(
    () => transport().invoke<boolean | null>("firewall_allowed").then(setAllowed).catch(() => setAllowed(null)),
    [],
  );
  useEffect(() => void look(), [look, port]);
  const allow = async () => {
    setBusy(true);
    setError(null);
    try {
      await transport().invoke("firewall_allow");
    } catch (e) {
      setError(friendly(e));
    } finally {
      await look();
      setBusy(false);
    }
  };
  if (allowed === null) return null;
  if (allowed)
    return (
      <p className="small row" style={{ gap: 6 }}>
        <span style={{ color: "var(--success-text)" }}>
          <Icon name="check" size={16} />
        </span>
        Windows Firewall lets computers on your network reach Lycosa.
      </p>
    );
  return (
    <Banner>
      <div className="stack-8">
        <span>
          Windows Firewall may block other computers. Lycosa can add a rule for its own server: only port {port}, only from
          your local network. Windows asks for an administrator's OK.
        </span>
        {error && <span className="error-text">{error}</span>}
        <div>
          <Button variant="outlined" icon="shield" busy={busy} onClick={() => void allow()}>
            Allow in Windows Firewall
          </Button>
        </div>
      </div>
    </Banner>
  );
}
