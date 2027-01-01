import { useState } from "react";

import { friendly } from "../../api/errors";
import { useControllerVersion } from "../../api/queries";
import { Icon } from "../../components/icons";
import { Button, Card } from "../../components/ui";
import { LYCOSA_PAGES, openLycosaPage } from "../../ipc/links";
import { useStandalone } from "../../state/standalone";
import { useToast } from "../../state/toast";
import { useUpdate } from "../../state/update";

const LINKS: { page: keyof typeof LYCOSA_PAGES; label: string; help: string }[] = [
  { page: "home", label: "Lycosa on GitHub", help: "The code and every release" },
  { page: "guide", label: "Guide", help: "How to set up and use Lycosa" },
  { page: "changes", label: "What is new", help: "The changes of each version" },
  { page: "license", label: "License", help: "MIT" },
  { page: "notices", label: "The work of others", help: "Icons, logos and programs in Lycosa, and their licenses" },
];

export function AboutScreen() {
  const { info } = useStandalone();
  const controller = useControllerVersion();
  const toast = useToast();
  const { status, settings, setSettings, look } = useUpdate();
  const [looking, setLooking] = useState(false);
  const check = async () => {
    setLooking(true);
    try { await look(); } catch (e) { toast.show(friendly(e), "error"); } finally { setLooking(false); }
  };
  const open = async (url: string) => {
    try {
      if (!(await openLycosaPage(url))) toast.show(`Could not open your browser. Visit ${url}`, "error");
    } catch (e) {
      toast.show(friendly(e), "error");
    }
  };
  return (
    <div className="page stack-12" style={{ maxWidth: 760 }}>
      <h1>About</h1>
      <Card>
        <div className="row" style={{ gap: 14 }}>
          <img src="/lycosa_logo.png" alt="" width={56} height={56} />
          <div className="grow">
            <h2 style={{ fontSize: 20 }}>Lycosa</h2>
            <p className="muted">
              Version {info?.version ?? "…"}
              {controller.data && ` · controller ${controller.data}`}
              {status.lookedAt && ` · ${status.version ? `${status.version} is here` : "you have the newest one"} · looked at ${new Date(status.lookedAt).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`}
            </p>
          </div>
          <Button variant="outlined" icon="refresh" busy={looking} onClick={() => void check()}>Check for updates</Button>
        </div>
        <div className="stack-8" style={{ marginTop: 14 }}>
          <label className="row"><input type="checkbox" checked={settings.look} onChange={(e) => setSettings({ ...settings, look: e.target.checked })} />Look for updates by itself</label>
          <label className="row"><input type="checkbox" checked={settings.look && settings.get} disabled={!settings.look} onChange={(e) => setSettings({ ...settings, get: e.target.checked })} />Get them by itself. Installing still asks.</label>
        </div>
      </Card>
      <Card title="Links" icon="link">
        <div className="about-links">
          {LINKS.map((l) => (
            <button key={l.page} type="button" className="settings-row" onClick={() => void open(LYCOSA_PAGES[l.page])}>
              <span className="grow">
                <span className="settings-name">{l.label}</span>
                <span className="settings-help">{l.help}</span>
              </span>
              <Icon name="arrow" size={16} />
            </button>
          ))}
        </div>
      </Card>
    </div>
  );
}
