import type { LycosaEvent } from "../../api/types";
import { eventSummary } from "../../api/types";
import { Icon } from "../../components/icons";
import { StatusDot } from "../../components/ui";
import { useNav } from "../../state/nav";
import { activeProfile, useSession } from "../../state/session";
import { useStandalone } from "../../state/standalone";

const PHASE_COLOR: Record<string, string> = { running: "var(--success)", error: "var(--error)" };

/** The cards at the right: where Lycosa works now and what happened last. The open page
 * puts its own above it (slots.tsx). In a narrow window they lie over the page. */
export function RightCards({ connected, last, over, onClose, slot }: { connected: boolean; last: LycosaEvent | null; over: boolean; onClose: () => void; /** Where the page puts its own. */ slot: (place: HTMLElement | null) => void }) {
  const nav = useNav();
  const session = useSession();
  const { status: local, info } = useStandalone();
  const profile = activeProfile(session.status);
  const here = local && local.phase !== "unavailable" && local.phase !== "off" ? local.phase : null;
  return (
    <aside className={`right-cards${over ? " over" : ""}`} aria-label="Details" onKeyDown={(e) => { if (over && e.key === "Escape") onClose(); }}>
      <div className="page-cards" ref={slot} />
      <section className="side-card">
        <h2><Icon name={profile?.kind === "local" ? "computer" : "hub"} size={17} /><span className="ellipsis">{profile?.name ?? "Lycosa"}</span></h2>
        <dl>
          <div><dt>Connection</dt><dd><StatusDot color={connected ? "var(--success)" : "var(--text-2)"} />{connected ? "live" : "connecting…"}</dd></div>
          {here && <div><dt>This computer</dt><dd><StatusDot color={PHASE_COLOR[here] ?? "var(--warning)"} />{here}</dd></div>}
          <div><dt>Version</dt><dd>{info?.version ?? "—"}</dd></div>
        </dl>
        {last && <><h3>Last event</h3><p className="small own-direction">{eventSummary(last)}</p></>}
        {info?.standaloneAvailable && <><h3>Actions</h3><button type="button" className="side-row" onClick={() => nav.go("local")}><Icon name="settings" size={16} />Settings of this computer</button></>}
      </section>
    </aside>
  );
}
