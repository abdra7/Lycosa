import { BrandHero } from "../../components/brand";
import { Banner, Button, Card } from "../../components/ui";
import { useStandalone } from "../../state/standalone";
import { ConnectionForm } from "./ConnectionForm";

/** Use the Lycosa of another computer. `onHere`: this one can run it too. */
export function SetupScreen({ onHere }: { onHere?: () => void }) {
  const { status } = useStandalone();
  return (
    <div className="auth-page">
      <div className="auth-card" style={{ maxWidth: 520 }}>
        <BrandHero subtitle="AI operations for your local fabric" />
        <div className="stack-12">
          <Card title="Connect to a controller" icon="link">
            <p className="muted small" style={{ marginBottom: 12 }}>
              Use a Lycosa controller that already runs on your network (for example the Docker install).
            </p>
            <ConnectionForm />
          </Card>
          {onHere && <div className="center"><Button variant="text" icon="computer" onClick={onHere}>Use this computer</Button></div>}
          {status?.phase === "unavailable" && (
            <Banner>This build has no bundled controller, so it can only connect to one: {status.message}</Banner>
          )}
        </div>
      </div>
    </div>
  );
}
