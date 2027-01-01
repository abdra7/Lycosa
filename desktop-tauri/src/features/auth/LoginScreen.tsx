import { useState } from "react";

import { friendly } from "../../api/errors";
import { AuthCard } from "../../components/brand";
import { Icon } from "../../components/icons";
import { MenuButton } from "../../components/menu";
import { Banner, Button, TextField } from "../../components/ui";
import { activeProfile, useSession } from "../../state/session";
import { useStandalone } from "../../state/standalone";
import { AddControllerDialog } from "../setup/ConnectionForm";

/** Sign-in for the active profile (token missing, expired or revoked). */
export function LoginScreen({ fault = null }: { /** Why the app couldn't sign in by itself. */ fault?: string | null }) {
  const session = useSession();
  const { status: local } = useStandalone();
  const profile = activeProfile(session.status);
  const ready = session.status.phase === "ready" ? session.status : null;
  const profiles = ready?.session.profiles ?? [];
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(fault);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(friendly(e));
    } finally {
      setBusy(false);
    }
  };

  const isLocal = profile?.kind === "local";
  const localRunning = local?.phase === "running";
  const about = profile && (profiles.length > 1
    ? <MenuButton label={`Controller: ${profile.name}. Switch controller`} title="Switch controller" groups={[{ title: "Your controllers", items: profiles.map((p) => ({ icon: p.kind === "local" ? "computer" : "hub", label: `${p.name} — ${p.baseUrl}`, chosen: p.id === profile.id, run: () => void session.switchProfile(p.id) })) }]}><span className="ellipsis" title={profile.baseUrl}>{profile.name}</span><Icon name="chevron" size={14} /></MenuButton>
    : <span title={profile.baseUrl}>to {profile.name}</span>);
  return <AuthCard title="Sign in" about={about}>
    {ready?.unreachable && !isLocal && <Banner kind="warning"><div className="row wrap"><span className="grow">Could not reach {profile?.baseUrl}.</span><Button variant="text" onClick={() => void session.restore()}>Retry</Button></div></Banner>}
    {isLocal && localRunning && <><Button icon="computer" busy={busy} onClick={() => void run(session.signInLocal)}>Sign in to this computer</Button><p className="small muted auth-or">or with another account</p></>}
    <form className="stack-12" onSubmit={(e) => { e.preventDefault(); void run(() => session.login(email.trim(), password)); }}>
      <TextField label="Email" value={email} onChange={setEmail} autoComplete="username" />
      <TextField label="Password" type="password" value={password} onChange={setPassword} autoComplete="current-password" />
      {error && <p className="error-text" role="alert">{error}</p>}
      <Button type="submit" variant={isLocal && localRunning ? "outlined" : "filled"} busy={busy}>Sign in</Button>
    </form>
    <Button variant="text" disabled={busy} onClick={() => setAdding(true)}>Use a different controller</Button>
    {adding && <AddControllerDialog onClose={() => setAdding(false)} />}
  </AuthCard>;
}
