import { useEffect, useRef, useState } from "react";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import {
  providerIsLocal,
  providerSupportsOAuth,
  providerTakesBaseUrl,
  providerUsesSubscriptionSignIn,
  type LlmProvider,
  type OpenRouterSignIn,
  type SignInCallback,
} from "../../api/types";
import { Banner, Button, Dialog, IconButton, LinearProgress, TextField, useCopy } from "../../components/ui";
import { transport } from "../../ipc/transport";

/** Connect a provider account: an API key (or none, for local runtimes),
 * or OpenRouter's official PKCE sign-in. The key is sent once, encrypted
 * by the controller, and never shown again. */
export function ConnectAccountDialog({
  provider: p,
  isAdmin,
  onClose,
}: {
  provider: LlmProvider;
  isAdmin: boolean;
  onClose: (added: boolean) => void;
}) {
  const copy = useCopy();
  const subscription = providerUsesSubscriptionSignIn(p);
  const [label, setLabel] = useState(subscription ? "ChatGPT plan" : "Personal");
  const [baseUrl, setBaseUrl] = useState(p.default_base_url);
  const [key, setKey] = useState("");
  const [code, setCode] = useState("");
  const [scope, setScope] = useState("personal");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [signIn, setSignIn] = useState<OpenRouterSignIn | null>(null);
  // waiting for the browser: the one busy moment that Cancel must end
  const [waiting, setWaiting] = useState(false);
  const [connected, setConnected] = useState(false);
  const listener = useRef<string | null>(null);
  const choices = (p.official_base_urls ?? []).filter((u) => !u.includes("{"));

  // never leave a loopback listener behind
  useEffect(
    () => () => {
      if (listener.current) void transport().invoke("oauth_loopback_cancel", { id: listener.current }).catch(() => {});
    },
    [],
  );

  const connect = async () => {
    const trimmed = key.trim();
    if (p.credential_required && !trimmed) {
      setError(`${p.display_name} needs an API key.`);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await api.connectLlmAccount({
        provider: p.id,
        label: label.trim(),
        scope,
        baseUrl: providerTakesBaseUrl(p) ? baseUrl.trim() : null,
        apiKey: trimmed || null,
      });
      setKey("");
      onClose(true);
    } catch (e) {
      setError(friendly(e));
    } finally {
      setBusy(false);
    }
  };

  const complete = async (flow: string, authCode: string) => {
    setBusy(true);
    try {
      await api.completeOpenRouterSignIn(flow, authCode, label.trim(), scope);
      onClose(true);
    } catch (e) {
      setError(friendly(e));
    } finally {
      setBusy(false);
    }
  };

  /** Open the provider's page, then wait for what it sends back to this
   * computer. Null when that takes too long. */
  const browserAnswer = async (id: string, url: string) => {
    setWaiting(true);
    try {
      const opened = await transport().invoke<boolean>("open_sign_in_page", { url }).catch(() => false);
      if (!opened) setError("Open the sign-in link below in your browser.");
      return await transport().invoke<SignInCallback | null>("oauth_loopback_wait", { id });
    } finally {
      listener.current = null;
      setWaiting(false);
    }
  };

  /** The controller keeps the PKCE verifier; the browser hands the code to a
   * one-shot 127.0.0.1 listener in Rust (or the user pastes it). */
  const startSignIn = async () => {
    setBusy(true);
    setError(null);
    let id: string | null = null;
    try {
      const started = await transport().invoke<{ id: string; callbackUrl: string }>("oauth_loopback_start");
      id = started.id;
      listener.current = id;
      const flow = await api.startOpenRouterSignIn(started.callbackUrl);
      setSignIn(flow);
      const received = await browserAnswer(id, flow.authorization_url);
      if (received?.code) await complete(flow.flow, received.code);
    } catch (e) {
      if (id) void transport().invoke("oauth_loopback_cancel", { id }).catch(() => {});
      listener.current = null;
      setError(friendly(e) || "Sign-in could not start on this device.");
    } finally {
      setBusy(false);
    }
  };

  /** Sign in with ChatGPT: OpenAI redirects to a one-shot 127.0.0.1
   * listener at /auth/callback; the controller verifies everything and keeps
   * the tokens. A sign-in alone doesn't prove that the plan can be used, so
   * the account is asked for its models before it counts as connected. */
  const startSubscriptionSignIn = async () => {
    setBusy(true);
    setError(null);
    let id: string | null = null;
    try {
      const started = await transport().invoke<{ id: string; callbackUrl: string }>("oauth_loopback_start", { path: "/auth/callback" });
      id = started.id;
      listener.current = id;
      const flow = await api.startChatGptSignIn(started.callbackUrl);
      setSignIn(flow);
      const received = await browserAnswer(id, flow.authorization_url);
      if (!received) {
        setError("No answer came back from the browser. Try again.");
      } else if (received.error) {
        setError(received.error === "access_denied" ? "Sign-in was cancelled." : `Sign-in failed: ${received.error}`);
      } else if (received.code && received.state) {
        const account = await api.completeChatGptSignIn({
          flow: flow.flow,
          code: received.code,
          state: received.state,
          clientId: received.clientId ?? null,
          label: label.trim(),
        });
        setConnected(true);
        const check = await api.testLlmAccount(account.id);
        if (check.status === "ready") onClose(true);
        else setError(`You are signed in, but Lycosa can't use the plan yet. ${check.detail ?? ""}`.trim());
      } else {
        setError("The sign-in response was incomplete. Try again.");
      }
    } catch (e) {
      if (id) void transport().invoke("oauth_loopback_cancel", { id }).catch(() => {});
      listener.current = null;
      setError(friendly(e) || "Sign-in could not start on this device.");
    } finally {
      setBusy(false);
    }
  };

  if (subscription) {
    return (
      <Dialog
        title={`Connect ${p.display_name}`}
        onClose={() => onClose(connected)}
        width={560}
        actions={
          <Button variant="text" disabled={busy && !waiting} onClick={() => onClose(connected)}>
            {connected ? "Close" : "Cancel"}
          </Button>
        }
      >
        <div className="stack-12">
          {(p.notes ?? []).map((n) => (
            <p key={n} className="small muted">
              {n}
            </p>
          ))}
          <TextField label="Account label" value={label} onChange={setLabel} disabled={busy} />
          {!connected && (
            <Button icon="link" disabled={busy || !label.trim()} onClick={() => void startSubscriptionSignIn()}>
              Continue with ChatGPT
            </Button>
          )}
          {signIn && waiting && (
            <>
              <p className="small muted">
                Waiting for ChatGPT… Sign in there and allow plan usage for Lycosa. If the browser did not open, copy the link. If the page shows an error, press Cancel.
              </p>
              <div className="row">
                <span className="small muted grow" style={{ wordBreak: "break-all", userSelect: "text" }}>
                  {signIn.authorization_url}
                </span>
                <IconButton icon="copy" label="Copy link" onClick={() => void copy(signIn.authorization_url)} />
              </div>
            </>
          )}
          {busy && <LinearProgress />}
          {error && <p className="error-text">{error}</p>}
        </div>
      </Dialog>
    );
  }

  return (
    <Dialog
      title={`Connect ${p.display_name}`}
      onClose={() => onClose(false)}
      width={580}
      actions={
        <>
          <Button variant="text" disabled={busy && !waiting} onClick={() => onClose(false)}>
            Cancel
          </Button>
          <Button disabled={busy} onClick={() => void connect()}>
            Connect
          </Button>
        </>
      }
    >
      <div className="stack-12">
        {p.subscription_note && <p>{p.subscription_note}</p>}
        {p.data_notice && <Banner kind="warning">{p.data_notice}</Banner>}
        {(p.notes ?? []).map((n) => (
          <p key={n} className="small muted">
            {n}
          </p>
        ))}
        <TextField label="Account label" value={label} onChange={setLabel} placeholder="Personal, Work…" disabled={busy} />
        {isAdmin && !p.personal_only && (
          <label className="field">
            <span className="small muted">Who can use it</span>
            <select className="select" value={scope} disabled={busy} onChange={(e) => setScope(e.target.value)}>
              <option value="personal">Only me (personal)</option>
              <option value="deployment">Every operator (shared deployment account)</option>
            </select>
          </label>
        )}
        {providerTakesBaseUrl(p) &&
          (p.base_url_mode === "official_choice" && choices.length > 0 ? (
            <label className="field">
              <span className="small muted">Official endpoint (region)</span>
              <select className="select" value={choices.includes(baseUrl) ? baseUrl : choices[0]} disabled={busy} onChange={(e) => setBaseUrl(e.target.value)}>
                {choices.map((u) => (
                  <option key={u} value={u}>
                    {u}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <TextField
              label="Endpoint URL"
              value={baseUrl}
              onChange={setBaseUrl}
              disabled={busy}
              help={providerIsLocal(p) ? "The controller connects to this address; it must be on a network your administrator allowed." : undefined}
            />
          ))}
        <TextField
          label={p.credential_required ? "API key" : "API key / token (optional)"}
          type="password"
          value={key}
          onChange={setKey}
          disabled={busy}
          autoComplete="off"
          help="Encrypted by the controller; never shown again."
        />
        {providerSupportsOAuth(p) && (
          <div className="stack-8">
            <Button variant="outlined" icon="link" disabled={busy} onClick={() => void startSignIn()}>
              Sign in with OpenRouter instead
            </Button>
            {signIn && (
              <>
                <p className="small muted">Waiting for OpenRouter… If the browser did not open, copy the link. If no code arrives, paste it below.</p>
                <div className="row">
                  <span className="small muted grow" style={{ wordBreak: "break-all", userSelect: "text" }}>
                    {signIn.authorization_url}
                  </span>
                  <IconButton icon="copy" label="Copy link" onClick={() => void copy(signIn.authorization_url)} />
                </div>
                <div className="row" style={{ alignItems: "flex-end" }}>
                  <div className="grow">
                    <TextField label="Authorization code" value={code} onChange={setCode} />
                  </div>
                  <Button variant="text" disabled={!code.trim()} onClick={() => void complete(signIn.flow, code.trim())}>
                    Use code
                  </Button>
                </div>
              </>
            )}
          </div>
        )}
        {busy && <LinearProgress />}
        {error && <p className="error-text">{error}</p>}
      </div>
    </Dialog>
  );
}
