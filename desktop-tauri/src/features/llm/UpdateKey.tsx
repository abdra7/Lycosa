// Update key (Sprint 17 Phase E): one dialog to replace an account's key in
// place, and the action Chat, the CLI and Providers show when a call fails
// because the provider rejected the key or it can't be read.

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly, type CredentialProblem } from "../../api/errors";
import { useLlmAccounts, useLlmProviders } from "../../api/queries";
import type { LlmAccount, LlmProvider } from "../../api/types";
import { Button, Dialog, TextField } from "../../components/ui";
import { openProviderPage } from "../../ipc/links";
import { probeMessage } from "./ProvidersScreen";

export function UpdateKeyDialog({
  account,
  provider,
  onClose,
}: {
  account: LlmAccount;
  provider?: LlmProvider;
  onClose: (updated: boolean) => void;
}) {
  const queryClient = useQueryClient();
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const save = async () => {
    if (!key.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await api.updateLlmAccount(account.id, { apiKey: key.trim() });
      setKey("");
      setSaved(true);
      // check the new key straight away: one model listing, no tokens
      try {
        setResult(probeMessage(updated, await api.testLlmAccount(account.id)));
      } catch (e) {
        setResult(`Saved. The check could not run: ${friendly(e)}`);
      }
      void queryClient.invalidateQueries({ queryKey: ["llm", "accounts"] });
    } catch (e) {
      setError(friendly(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title={`Update key · ${account.label}`}
      width={480}
      onClose={() => onClose(saved)}
      dismissable={!busy}
      actions={
        saved ? (
          <Button onClick={() => onClose(true)}>Done</Button>
        ) : (
          <>
            <Button variant="text" disabled={busy} onClick={() => onClose(false)}>
              Cancel
            </Button>
            <Button busy={busy} disabled={!key.trim()} onClick={() => void save()}>
              Save key
            </Button>
          </>
        )
      }
    >
      <div className="stack-12">
        <p className="small muted">
          The new key replaces the old one for {account.provider_name}. It is stored encrypted on your controller and is never shown again.
        </p>
        {!saved && (
          <TextField
            label="New API key"
            type="password"
            value={key}
            onChange={setKey}
            onEnter={() => void save()}
            autoFocus
            autoComplete="off"
            spellCheck={false}
          />
        )}
        {provider?.key_url && !saved && (
          <button type="button" className="link-button small" onClick={() => void openProviderPage(provider.key_url!)}>
            Get a key from {provider.display_name}
          </button>
        )}
        {error && (
          <p className="error-text" role="alert">
            {error}
          </p>
        )}
        {result && (
          <p className="pre-wrap" role="status">
            {result}
          </p>
        )}
      </div>
    </Dialog>
  );
}

/** What a failed call shows under its error: Update key, or how to sign in
 * again, or who can fix a shared account. */
export function CredentialAction({ problem }: { problem: CredentialProblem }) {
  const accounts = useLlmAccounts();
  const providers = useLlmProviders();
  const [open, setOpen] = useState(false);
  const account = (accounts.data ?? []).find((a) => a.id === problem.accountId);
  if (!account) return null;
  if (problem.fix === "sign_in_again") {
    return <p className="small">Sign in to {account.provider_name} again under Settings → Providers: disconnect “{account.label}”, then connect it again.</p>;
  }
  if (!account.manageable) {
    return <p className="small">“{account.label}” is shared: ask an admin to update its key under Settings → Providers.</p>;
  }
  const provider = (providers.data ?? []).find((p) => p.id === account.provider);
  return (
    <>
      <Button variant="tonal" onClick={() => setOpen(true)}>
        Update key
      </Button>
      {open && <UpdateKeyDialog account={account} provider={provider} onClose={() => setOpen(false)} />}
    </>
  );
}
