import { AuthCard } from "../../components/brand";
import { Banner, Button } from "../../components/ui";
import { useStandalone } from "../../state/standalone";
import { ConnectionForm } from "./ConnectionForm";

/** Use the Lycosa of another computer. `onHere`: this one can run it too. */
export function SetupScreen({ onHere }: { onHere?: () => void }) {
  const { status } = useStandalone();
  return <AuthCard title="Connect to a controller" about="Use a Lycosa that already runs on your network, for example on another computer or as the Docker install.">
    {status?.phase === "unavailable" && <Banner>This build has no bundled controller, so it can only connect to one: {status.message}</Banner>}
    <ConnectionForm />
    {onHere && <Button variant="text" icon="computer" onClick={onHere}>Use this computer</Button>}
  </AuthCard>;
}
