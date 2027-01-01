import { Card, Segmented } from "../../components/ui";
import { useTheme } from "../../state/theme";

export function AppearanceScreen() {
  const theme = useTheme();
  return (
    <div className="page stack-12" style={{ maxWidth: 760 }}>
      <h1>Appearance</h1>
      <Card title="Theme" icon="palette">
        <div className="stack-8">
          <Segmented
            value={theme.mode}
            onChange={(mode) => mode !== theme.mode && theme.toggle()}
            options={[
              { value: "light", label: "Light", icon: "sun" },
              { value: "dark", label: "Dark", icon: "moon" },
            ]}
          />
          <p className="small muted">The account menu at the top right does the same. The app remembers it on this computer.</p>
        </div>
      </Card>
    </div>
  );
}
