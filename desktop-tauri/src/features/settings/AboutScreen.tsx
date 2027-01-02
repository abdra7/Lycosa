import { useState } from "react";

import { friendly } from "../../api/errors";
import { useControllerVersion } from "../../api/queries";
import { PageHeader } from "../../components/page";
import { SettingsGroup, SettingsLink, SettingsSwitch } from "../../components/settings";
import { Button } from "../../components/ui";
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
  const news = status.version ? `${status.version} is here` : status.lookedAt ? "You have the newest one" : null;
  return <div className="page-middle">
    <PageHeader title="About" about="One place for your models, agents, files and computers." />
    <SettingsGroup title="Lycosa">
      <div className="set-row">
        <img src="/lycosa_logo.png" alt="" width={48} height={48} />
        <div className="set-what">
          <p className="set-name">Version {info?.version ?? "…"}</p>
          <p className="small muted">{[controller.data && `controller ${controller.data}`, news, status.lookedAt && `looked at ${new Date(status.lookedAt).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`].filter(Boolean).join(" · ") || "Open source, under the MIT license"}</p>
        </div>
        <div className="set-choice"><Button variant="outlined" icon="refresh" busy={looking} onClick={() => void check()}>Check for updates</Button></div>
      </div>
      <SettingsSwitch title="Look for updates by itself" on={settings.look} onChange={(look) => setSettings({ ...settings, look })} />
      <SettingsSwitch title="Get them by itself" on={settings.look && settings.get} disabled={!settings.look} onChange={(get) => setSettings({ ...settings, get })} help="Installing still asks." />
    </SettingsGroup>
    <SettingsGroup title="Links">{LINKS.map((l) => <SettingsLink key={l.page} title={l.label} help={l.help} onClick={() => void open(LYCOSA_PAGES[l.page])} />)}</SettingsGroup>
  </div>;
}
