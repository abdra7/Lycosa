import { PageHeader } from "../../components/page";
import { SettingsGroup, SettingsRow, SettingsSwitch } from "../../components/settings";
import { Segmented } from "../../components/ui";
import type { BarState } from "../../state/bar";
import { useKept } from "../../state/kept";
import { useTheme } from "../../state/theme";
import { NOTICE } from "../asks/useNotice";
import { useLeftBar } from "../shell/slots";

const BARS: { value: BarState; label: string }[] = [{ value: "open", label: "Names" }, { value: "icons", label: "Icons" }, { value: "hidden", label: "Hidden" }];

export function AppearanceScreen() {
  const theme = useTheme();
  const [bar, setBar] = useLeftBar();
  const [notice, setNotice] = useKept(NOTICE, true);
  return <div className="page-middle">
    <PageHeader title="Appearance" about="How Lycosa looks and when it calls you, on this computer." />
    <SettingsGroup title="Theme">
      <SettingsRow title="Light or dark" help="The account menu at the top right does the same.">
        <Segmented value={theme.mode} onChange={(mode) => mode !== theme.mode && theme.toggle()} options={[{ value: "light", label: "Light", icon: "sun" }, { value: "dark", label: "Dark", icon: "moon" }]} />
      </SettingsRow>
    </SettingsGroup>
    <SettingsGroup title="Layout">
      <SettingsRow title="Left bar" help={<>With names, only icons, or hidden. <kbd>Ctrl</kbd> <kbd>\</kbd> hides it and brings it back on every page.</>}><Segmented value={bar} onChange={setBar} options={BARS} /></SettingsRow>
    </SettingsGroup>
    <SettingsGroup title="Notices">
      <SettingsSwitch title="When an agent waits for you" on={notice} onChange={setNotice} help="The system shows a notice when an agent needs your yes or an answer and Lycosa isn't in front. The orange dot and the card in Lycosa stay either way." />
    </SettingsGroup>
  </div>;
}
